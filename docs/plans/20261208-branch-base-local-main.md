# make-task: branch base and finalizer rebase when the local default branch is ahead of origin

## Overview
- When the local default branch (`main`) holds commits `origin/<default>` lacks, make-task today starts a
  `fresh` worktree from `origin/<default>` (the task misses the local commits it builds on), and its finalizer
  runs `git rebase origin/<default>`, which rewrites every unpushed commit, `review_base` included.
- After this change a new `mt branch-base` command, run in Exec step 1 once the task's branch exists, measures
  the local default against `origin/<default>`, moves a just-created worktree branch from `origin/<default>` to
  the local default when the local one is ahead (or diverged), and records the base the branch starts from as
  the run-state key `base_ref`.
- When `base_ref` is the local default, the finalizer prompt gets a new SKILL.md "local-base addendum": no
  fetch, no rebase onto origin, `git rebase --onto <default> <review_base>` (replays only the task's commits),
  squash only `<default>..HEAD`. `review verify-final` and `artifact changes` use `base_ref` first.
- Nothing changes when the local default equals `origin/<default>` or is behind it, without `origin` (or with an
  `origin` that has no `origin/<default>`), in place on the user's own branch, or on a detached HEAD. The one
  exception is intended: a task branch that starts exactly at the local default's tip (in place from the
  default branch, or from an own branch / detached HEAD sitting at that tip) gets `base_ref` = the local
  default, because its replay onto it is a no-op that rewrites nothing.
- Design: `/Users/me/.local/state/make-task/agterm-experimental-worktree-base-and-finalizer-rebase-when-20261208-1821/design.md`.

## Context (from discovery)
- `skills/make-task/scripts/mt`: `cmd_head` (HEAD_KEYS, WRITE_ONCE_KEYS), `cmd_main_branch`, `cwd_toplevel`,
  `default_branch_refs`, `merge_base`, `rebase_target`, `reviewed_content_changed`, `cmd_review_verify_final`,
  the state-key list near line 448, the usage docstring at the top, the argparse setup near line 6700.
- `skills/make-task/SKILL.md`: Brainstorm step 4 (worktree question, `worktree.baseRef`), Exec step 1 (branch,
  `mt head review_base`, plan commit), Recovery ("Exec step 1 half done"), Subagent prompts step 2 and the
  No-origin addendum section, Finalize step 2, Completion step 6 changes table.
- Tests: `skills/make-task/tests/test_review.py` (`origin_repo` fixture with a bare origin, verify-final tests),
  `skills/make-task/tests/test_skill_md.py` (`exec_step1()`, addendum and worktree-isolation checks),
  `skills/make-task/tests/conftest.py` (`mt`, `run_state`, `init()`, `git_repo`).
- Run tests: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`.
- The template's `finalizer.md` copy is NOT edited (no `UPDATE.md` line, no `TEMPLATE_EDITS` row, no
  `PROFILE_SCHEMA` bump).

## Development Approach
- **testing approach**: Regular (code first, then tests)
- complete each task fully before moving to the next
- make small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
- **CRITICAL: all tests must pass before starting next task** - no exceptions
- **CRITICAL: update this plan file when scope changes during implementation**
- run tests after each change
- maintain backward compatibility: a run started before this change has no `base_ref`; every reader treats a
  missing `base_ref` as today's behavior

## Testing Strategy
- **unit tests**: pytest with real git repos in `tmp_path` (a bare `origin`, a clone, `git worktree add` for
  worktree mode), through the `mt` fixture, as `test_review.py` does for verify-final.
- **SKILL.md text tests**: `test_skill_md.py` checks ordering and wording of the new steps and the addendum.
- no e2e tests in this project.

## Progress Tracking
- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix
- document issues/blockers with ⚠️ prefix
- update plan if implementation deviates from original scope

## Solution Overview
- `mt branch-base` decides once, at the only moment both facts exist (the branch was created; the plan
  commit has not happened), and makes the move atomic with its guard (HEAD still at `origin/<default>`).
- `base_ref` is the one stored fact every later step reads: the finalizer addendum, verify-final's rebase
  target, the merge-base fallback of `artifact changes`, and the final report's changes table.
- The finalizer rule lives in SKILL.md as an addendum, like the no-origin addendum, so every installed
  profile gets it without an `--update`.

## Technical Details
- `mt [--run DIR] branch-base` (no arguments; tree = `cwd_toplevel(state)`):
  1. `base_ref` already set → print the stored values (`moved` false) and change nothing (idempotent: a
     rerun after local `D` moved must not flip the decision). Else refuse (MtError) when `review_base` is
     already set: "branch-base runs before review_base is recorded".
  2. `D` = `default_branch`. When `has_origin` is false, or `origin/D` or `D` does not resolve: `base_ref`,
     `ahead` and `behind` stay null (every reader then keeps today's behavior), no move; the JSON line
     carries nulls.
  3. `ahead` = `git rev-list --count origin/D..D`, `behind` = `git rev-list --count D..origin/D` (refs are
     shared by worktrees; run in the toplevel).
  4. move: only when `state["mode"] == "worktree"` (NOT `worktree_path`: `mt init` sets that for an in-place
     run inside a linked worktree too), `ahead > 0`, and HEAD == `origin/D`'s commit:
     `git reset -q --keep <D's sha>` in the toplevel. A failing reset → MtError naming the reset; HEAD stays.
  5. `base_ref` = `D` when `ahead > 0` and HEAD (after the move) == `D`'s commit; else `origin/D`.
  6. store `base_ref`, `base_ahead`, `base_behind`; add an event: moved ("Worktree branch moved from
     origin/D to D: D is N ahead of origin/D[, M behind]"), or "Branch starts from D (N ahead of origin/D)",
     or "Branch base origin/D" (nothing to do).
  7. print one JSON line `{"base_ref": ..., "ahead": ..., "behind": ..., "moved": true|false}`.
- `base_ref`, `base_ahead`, `base_behind` join the state keys `mt status` prints in `values` (not settable
  through `mt set`; only `branch-base` writes them).
- `default_branch_refs(state)`: when `state.get("base_ref")` is set, it goes first and the duplicate is dropped.
- Local-base addendum (SKILL.md, finalizer only, when `base_ref` equals `default_branch`; `base_ref` is set
  only with `origin` and `ahead > 0`, so the condition implies both; `<review_base>` filled like the harness
  addendum's). No step numbers, so a project override of `finalizer.md` with other numbering still fits:

  ```text
  THE TASK'S BRANCH STARTS FROM THE LOCAL DEFAULT_BRANCH, WHICH HOLDS COMMITS origin/DEFAULT_BRANCH LACKS.
  A rebase onto origin/DEFAULT_BRANCH would rewrite them: skip every git fetch, and in place of the rebase
  above run: git rebase --onto DEFAULT_BRANCH <review_base>
  It replays only this task's commits and does nothing when DEFAULT_BRANCH has not moved. Wherever the
  instructions say origin/DEFAULT_BRANCH, use DEFAULT_BRANCH instead: where the commits are listed for
  squashing, the task's commits are DEFAULT_BRANCH..HEAD, and an interactive rebase for the squash starts at
  DEFAULT_BRANCH. Report the rebase as "onto local DEFAULT_BRANCH".
  ```

## What Goes Where
- **Implementation Steps**: `scripts/mt`, `SKILL.md`, tests.
- **Post-Completion**: the user's next make-task run in this repo checks the move and the finalizer by hand.

## Implementation Steps

### Task 1: `mt branch-base` command

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Create: `skills/make-task/tests/test_branch_base.py`

- [x] add `cmd_branch_base` to `skills/make-task/scripts/mt` per Technical Details (refuse after `review_base`,
      no-origin/unresolved refs fallback, ahead/behind counts, guarded `git reset -q --keep` in worktree mode,
      `base_ref` decision, state keys, event, JSON line)
- [x] register the `branch-base` subparser and the usage line in the module docstring at the same position
      (right after `main-branch` in both: `test_state.py::test_help_lists_commands_in_docstring_usage_order`),
      and a docstring paragraph
      that says what it decides and when it moves; add `base_ref`, `base_ahead`, `base_behind` to the state
      keys `mt status` prints
- [x] write tests (worktree mode via `git worktree add` + `mt set worktree_path=`): equal → no move,
      `origin/main`; behind → no move, `origin/main`; ahead at `origin/main` → moved to `main`, untracked plan
      file kept; diverged → moved, `base_ref` `main`; worktree at `main` (baseRef=head) → no move, `main`;
      worktree on the user's own branch → no move, `origin/main`
- [x] write tests: in place, new branch from `main` ahead → `main`, HEAD never moved; in place on the user's
      own branch behind `main`'s tip → `origin/main`; own branch / detached HEAD exactly at `main`'s tip, ahead →
      `main`, no move; detached at `origin/main` in place → `origin/main`, no move; in place inside a linked
      worktree (`mt init` from a `git worktree add` tree, `mt set mode=inplace`) on its own branch at
      `origin/main` with `main` ahead → no move, HEAD unchanged; no origin → `base_ref` null, null counts;
      `origin` remote without `origin/main` → `base_ref` null
- [x] write tests: refused once `review_base` is set (and `base_ref` unset); with `base_ref` set it prints the
      stored values and changes nothing, also after local `main` moved between the two calls; a reset that would
      lose a working-tree change fails (exit 1) and leaves HEAD where it was; worktree mode with cwd outside
      `worktree_path` fails
- [x] run tests - must pass before next task

### Task 2: verify-final and changes use `base_ref`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_review.py`

- [ ] change `default_branch_refs` so a stored `base_ref` comes first (no duplicate); update the docstrings of
      `default_branch_refs`, `merge_base`, `rebase_target` and the verify-final paragraph of the module
      docstring
- [ ] write tests: `base_ref` = `main` with `main` ahead of origin: `git rebase --onto main <review_base>` after
      `main` moved → `unchanged`; the same with an extra content commit → `changed`; squash only → `unchanged`;
      without `base_ref` the existing behavior holds (existing tests stay green)
- [ ] write a test that `default_branch_refs` orders `base_ref` first for `main`, `origin/main`, and keeps
      today's list without it
- [ ] run tests - must pass before next task

### Task 3: SKILL.md — Exec step 1, Brainstorm step 4, Recovery

**Files:**
- Modify: `skills/make-task/SKILL.md`
- Modify: `skills/make-task/tests/test_skill_md.py`

- [ ] Exec step 1 "then, in both modes": run `mt branch-base` first, then `mt head review_base`; say what its
      JSON line means (`moved`, `base_ref`) and that a non-zero exit is a workflow-state failure; keep every
      command one plain call (Worktree isolation)
- [ ] Exec step 1 intro line about `worktree.baseRef`: the branch HEAD is known after `EnterWorktree` and, when
      the local default is ahead, after `mt branch-base` moved it
- [ ] Finalize step 3 sentence "A missing `origin/<default>` falls back to the local `<default>`": verify-final
      compares against `base_ref` first when it is set
- [ ] Brainstorm step 4: the worktree bullet and the unasked-`mode` `--why` say that a worktree whose
      `EnterWorktree` start is `origin/<default_branch>` is moved onto the local default when the local one
      holds commits origin lacks; `<branch>`'s own commits may still be absent. Do not promise that
      `baseRef=head` always keeps the checkout's HEAD (a checkout HEAD equal to `origin/<default>` is moved too)
- [ ] Recovery "Exec step 1 half done": `base_ref` set → `branch-base` ran (a rerun only prints the stored
      values); `review_base` set → skip it
- [ ] write tests in `test_skill_md.py`: `mt branch-base` appears once in Exec step 1, after the branch steps of
      both modes and before `mt head review_base`; Recovery names `base_ref`; Brainstorm step 4 mentions the move
- [ ] run tests - must pass before next task

### Task 4: SKILL.md — local-base addendum, Finalize, changes table

**Files:**
- Modify: `skills/make-task/SKILL.md`
- Modify: `skills/make-task/tests/test_skill_md.py`

- [ ] add a section "### Local-base addendum (finalizer, only when `base_ref` is `default_branch` and
      `has_origin` is true)" after the No-origin addendum, with the text from Technical Details
- [ ] Subagent prompts step 2 and Harness-addendum fill rules: finalizer gets harness, plus no-origin when
      `has_origin` is false, plus local-base when `base_ref` is the local default; `<review_base>` in it is
      filled the same way and the placeholder check catches an unfilled one
- [ ] Finalize step 2: append the local-base addendum when it applies; state that in that case a rebase onto
      `origin/<default>` never runs
- [ ] Completion step 6 changes table: the fallback merge-base is with `base_ref` when set, else
      `origin/<default_branch>`, else `<default_branch>`; the final report says which base the branch started
      from (`base_ref`, and whether `branch-base` moved it)
- [ ] write tests in `test_skill_md.py`: the addendum section exists, holds `git rebase --onto DEFAULT_BRANCH
      <review_base>` and `DEFAULT_BRANCH..HEAD`, names no `mt` command; Finalize step 2 and Subagent prompts
      step 2 name it with its condition; the fixer-addendum slice test still finds its bounds
- [ ] verify all requirements from Overview are implemented; edge cases (equal, behind, diverged, no origin,
      in place own branch, detached, baseRef=head) covered by tests
- [ ] run the full test suite: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`
- [ ] run `uvx ruff check skills/make-task/scripts/mt skills/make-task/tests` (default config); fix what the
      change introduced

### Task 5: [Final] Update documentation
- [ ] update `skills/make-task/CLAUDE.md` only if a new rule for editing the skill came up (for example "the
      finalizer's base rules live in SKILL.md addenda, not in the template copy")

## Post-Completion
*Items requiring manual intervention or external systems - no checkboxes, informational only*

**Manual verification**:
- the next make-task run in this repo (local `main` ahead of `origin/main`): `mt branch-base` prints
  `moved: true` after `EnterWorktree`, the worktree branch contains local `main`, and the finalizer reports
  "onto local main" without rewriting commits before `review_base`.
