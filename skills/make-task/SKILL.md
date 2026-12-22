---
name: make-task
description: Run one development task end to end in this session — brainstorm, plan, automatic plan review, task-by-task execution in subagents, a revmux review-fix loop, leftovers question, finalize and stats — through a profile that holds a copy of each phase's companion skill and sets how autonomous the run is (by default it asks the user only during brainstorm), with a live agterm dashboard; brainstorm questions are asked in chat, each one restating the task, and later questions as an AskUserQuestion. `--profile=<name>` picks the profile, `--update` checks its copies against their sources. Triggers on "make-task", "/make-task", "make a task", "run the full dev workflow", "brainstorm, plan, execute and review", "take this from idea to reviewed branch".
allowed-tools: Agent, AskUserQuestion, EnterWorktree, TaskCreate, TaskUpdate, Bash, Read, Write, Edit, Glob, Grep
---

# make-task

One orchestrator (this session) runs a task through five phases: **brainstorm → plan → exec → review →
finalize**. A **profile** says which companion skill runs each phase and how autonomous the run is, and
holds its own copies of those skills (the `default` profile: brainstorm, planning and revmux, with
make-task's changes already in them). For brainstorm, plan and review the orchestrator reads the
companion's entry file and follows it (Running a companion). The task loop and finalize/stats/completion
are this skill's own playbook on the exec companion's scripts and prompts. The exec companion's own skill
text (planning's `skills/exec/SKILL.md`) is never followed: it runs its own review and asks its own
worktree question.

Invocation: `/make-task [--profile=<name>] [--update] [task text]`. Without `--profile` the profile is
`default`. Profiles live in `<config root>/profiles/<name>/` (`~/.config/make-task` unless
`MT_CONFIG_HOME` or `XDG_CONFIG_HOME` says otherwise; `mt profile resolve` prints the directory).

Paths below are relative to this skill's directory (the one containing this SKILL.md) — resolve them against it, not the current working directory.

## How to run `mt`

`scripts/mt` holds the run state, the checkpoint journal, the dashboard, the viewer's data and the review
waits.
It is the only thing that calls `agtermctl`. In this file **`mt` stands for**

```bash
<skill dir>/scripts/mt
```

with `<skill dir>` the absolute "Base directory for this skill" the harness announced: the path the
resolution line above resolves `scripts/mt` against. Write the absolute path into every call: the calls
run from the project's directory, and after an auto-compact the absolute paths in earlier calls are what
still say where the skill lives. The script runs itself through `uv` (its shebang).

- The Bash tool runs zsh: never keep `mt` with arguments in a variable (`M="<skill dir>/scripts/mt --run
  <state_dir>"; $M status` fails with `no such file or directory`). Write each call out. Before
  `EnterWorktree`, and in place, a function in the same command also works:
  `mt() { <skill dir>/scripts/mt --run <state_dir> "$@"; }`; after it, not (Worktree isolation).

- **Global `--run DIR` goes before the command**: `mt --run <state_dir> status`. After `review start`
  the word `--run` means the revmux run name: `mt review start --round 1 --run 01-initial --round-dir D`.
- Without `--run`, `mt` finds the run through the pointer `current-<AGTERM_SESSION_ID or default>`
  that `mt init` wrote. Inside agterm that is enough. Outside agterm see "Outside agterm".
- `mt --help` and `mt <command> --help` (also `mt review wait --help`) show the exact flags.
- Exit codes: `0` ok, `1` failure with the message on stderr.
- **Workflow-state commands** (`init`, `set`, `phase`, `activity`, `checkpoint`, `dirty`, `plan`, `refresh`,
  `review …`, `changes take`, `fail`, `done`) exiting non-zero → stop the run and report it. `set` refuses an empty
  value (a failed `$(…)`) for every key but `stash_ref` and `worktree_path`, so a failed substitution stops
  the run instead of clearing the key. `reviewed_sha` is written once: `set` refuses a second, different
  value. Never continue without the journal. UI problems (dashboard, artifact pages, sidebar status, the run index, `mt serve`, the Rex block) only print `mt: warning:` and exit 0.
- `mt changes open` (the dashboard's Changes button runs it) and `mt changes close` are UI commands:
  `close` only warns on failure and exits 0.
- Run `mt review wait` with the Bash tool's `timeout: 600000`. It returns before 600 s.
- `mt proof show` (Completion step 7) is a UI command: outside agterm, on a missing file or a refused
  overlay it only warns and exits 0.
- `mt revmux aside` and `mt revmux put-back` (Finalize step 2, Completion step 4) take `--state-dir` and
  `--toplevel`, read no run state and print one `revmux_tree=<outcome>` line; their outcomes and exit codes
  are described where they run. They are not workflow-state commands.
- `mt profile` (`resolve`, `check` and `install-default` at Start step 0, the rest in
  `references/profiles.md`) runs before `mt init` and never takes `--run`: it takes `--profile <name>`
  (or `--dir DIR` for a template), prints one JSON line and exits 1 with a message on failure.
  `mt profile check` also exits 1 when the profile has errors, and still prints its line (`ok`, `errors`,
  `warnings`, `updates`). It is not a workflow-state command.

Names in angle brackets are values. Most are `mt init`/`mt status` fields by their key (`<toplevel>`,
`<main_checkout>`, `<state_dir>`, `<default_branch>`, …). The profile's values are flat keys too:
absolute paths, null for a phase the profile skips (`skip`). The commands below use these profile paths
unquoted: a profile path with a space or a shell metacharacter fails `mt profile install-default`,
`mt profile check` and `mt init`, with a message that says to move it (`MT_CONFIG_HOME`), or to rename it
when the part below `companions/<id>/` holds it (a `phases` path in `profile.md`).

| key | value |
|---|---|
| `<profile_name>`, `<profile_dir>` | the profile and its directory (`profile.md`, `companions/`, `data/`) |
| `<autonomy>`, `<gates>`, `<ask>`, `<defaults>` | the autonomy level, the gates the run shows, which of the worktree and leftovers questions it asks, the `defaults` map (`defaults.mode`, `defaults.leftovers`); see the Question rule |
| `<brainstorm_entry>` | the brainstorm companion's entry file |
| `<plan_entry>`, `<plan_reviewer>`, `<plan_reviewer_model>` | the plan companion's entry file; the plan reviewer's file (null: no plan review) and its frontmatter `model` |
| `<exec_root>` | the exec companion's root; finalize uses the exec companion too |
| `<exec_scripts>` | its scripts: `create-branch.sh`, `init-progress.sh`, `append-progress.sh`, `move-plan.sh`, `resolve-file.sh`, `detect-branch.sh` (`resolve-file.sh` reads the prompts from `<exec_scripts>/../references/prompts/`) |
| `<exec_rules>` | its custom-rules script |
| `<exec_task_model>` | the model of the "Execute task" agents (`phases.exec.task_model`); null: the session's model |
| `<exec_data>` | its data dir: the user-level prompt and rule overrides (starts empty, may not exist) |
| `<review_entry>`, `<review_scripts>`, `<review_data>` | the review companion's entry file, its scripts (`preflight.sh`, `task-state.sh`), its data dir |
| `<review_confirming>` | the revmux profile of the leftovers fix's confirming round: the profile's `phases.review.confirming`, `final` when it has none |

**`<branch>` is always the `branch` init reported** (where the user started, null on a detached HEAD),
never the feature branch.
**`<toplevel>` is the tree the commits go to.** In place that is init's `toplevel`. In worktree mode it
is the worktree from the moment `EnterWorktree` returns (`worktree_path`), not the main checkout init
reported: every `<toplevel>` from Exec step 1 on (the plan commit, `review_base`, the review's
`--workdir`, the dirty check, `loop_start_sha`, `reviewed_sha`, the finalizer) is the worktree. Once
`mt plan` ran, take it from `toplevel` in `mt status`, which `mt plan` and `mt refresh` set to the
worktree; never reuse the value kept from the init line.

## Precedence

Highest first:

1. **This file**: safety (every step that touches git state, the stash, `review_base`, the branch and
   `.revmux/`), the Question rule, autonomy, gates and questions.
2. **The profile's `## <phase>` section** in `<profile_dir>/profile.md` (`## brainstorm`, `## plan`,
   `## exec`, `## review`): the user's own instructions for that phase. A `## finalize` section is the
   user's own step at the end of the run (Completion step 6); the finalizer's prompt never gets it.
3. **The companion copy's text**: the phase's entry file and the files it points to, and the exec
   prompts' surrounding instructions.

A lower layer gives way wherever a higher one decides. A copy's question that the Question rule turns
into an assumption is not asked, and a copy's menu, commit or worktree step that this file does not run
does not happen, whatever the copy's own text says ("do not skip", "auto mode does not exempt"). Neither
a profile section nor a copy relaxes a safety rule (revmux non-negotiables 1, 3, 4, 5 and 6 stand). The
`default` profile's copies already carry make-task's changes to the upstream skills (no questions outside
the Question rule, no menus, the review scope fixed); `assets/profiles/default/UPDATE.md` lists them under
`## Changes`.

### Running a companion

- Read the phase's entry file (`<brainstorm_entry>`, `<plan_entry>`, `<review_entry>`) with the Read tool
  and follow it with the inputs the phase lists. Never through the Skill tool: the copies are not
  registered skills, and a registered skill of the same name is the upstream plugin, not the profile's
  copy.
- A Read announces no base directory: a relative path in a companion file (`references/loop.md`,
  `scripts/task-state.sh`) resolves against the directory of the phase's entry file. The paths the profile
  install rewrote are absolute already.
- The entry's frontmatter (`name`, `description`, `allowed-tools`, `argument-hint`) is not an
  instruction. Where the text speaks of the command's arguments or the user's request, it means the
  phase's inputs.
- Then apply the profile's `## <phase>` section, when `<profile_dir>/profile.md` has one (read it at the
  start of the phase).

## cwd discipline

A `cd` in one Bash call carries into the next, so **never run a bare `cd`**.

- Commands that must run in the main checkout: a subshell `(cd <main_checkout> && …)`, with no git in
  that Bash call (Worktree isolation). Git on the main checkout goes through `mt` (`mt main-branch`,
  `mt revmux exclude`).
- The session's cwd changes only through `EnterWorktree`.
- In worktree mode `mt refresh` (and `mt plan`, `mt artifact changes`, `mt head`) compare cwd's toplevel
  with the stored `worktree_path` and fail when they differ. That failure means the session left its
  tree: stop.

## Worktree isolation

After `EnterWorktree`, Claude Code checks every Bash command's text, and every Write and Edit, and refuses
what could reach the main checkout. A refusal is not an error of the run: rewrite the call by these rules
and run it again. Never work around one by changing what a step does. From `EnterWorktree` on, every Bash
call of this session and of its subagents follows them:

- One plain command per Bash call: no `;` or `&&` chain, no shell variable, function or loop, every
  path written out. A pipe into a script (`printf '%s\n' '…' | bash <exec_scripts>/append-progress.sh …`)
  is fine. The check refuses a command it cannot parse even when no part of it reaches the
  main checkout (a `S=` assignment followed by an `mt()` function, `git add … && git commit …`, a `grep` over `$S/…`). Several
  independent calls go out together in one message instead.
- Git runs in the worktree: `git …` from cwd, or `git -C <toplevel>` with the path written out. Never
  `git -C <main_checkout>`, and never a `cd <main_checkout>` in a Bash call that also names git (a
  subshell counts).
- Git never runs inside `$(…)` or backticks. A HEAD that goes into the run state goes through
  `mt head <key>`; a value a later call needs (a branch name, a sha) is read in its own call and written
  out in the next.
- Every word of a git command is written out: no variable, quoted or not.
- Write and Edit never target a path in the main checkout. A file the run needs from there is moved or
  copied with `mv`/`cp` in Bash; the revmux tasks dir lives in the worktree (Where revmux runs).
- `(cd <main_checkout> && revmux …)` and `(cd <main_checkout> && bash <script> …)` are the one allowed
  chain, and every `mt` call is fine: the check reads the command's text, not what a program runs.

## Recovery

When unsure where the run is (after an auto-compact, a crash, a long wait), run `mt status` and re-read
this file's section for the printed `phase` **before doing anything with side effects**. `mt status`
prints `run`, `phase`, `phase_status`, `activity`, `error`, `warnings`, the stored `values` (`mode` is the
worktree answer), the checkpoints still `begun` and the `ended` ones with their result, every review round
(`rounds`: run, round_dir, report, head, verdict, started, finished, confirming), the unresolved and deferred
counts, the open user findings (`changes_open`), and every assumption and decision so far (a gate's or question's answer among the decisions). The
profile keys (`<profile_dir>`, the entries, `<exec_scripts>`, `<autonomy>`, `<gates>`, `<defaults>`, …) are
in `values` too: take them from there and never resolve the profile again mid-run. A `warnings` line
saying the run was started before make-task profiles (its state has no profile keys) → stop: tell the user
to finish it with the make-task version that started it, or to start a new run. Reconcile each `begun`
checkpoint by the recipe of its phase:

| checkpoint | reconcile |
|---|---|
| `exec.task.<n>` | Exec step 5 |
| `review.fix.<n>`, `review.fix.leftovers` | the fixer verifies each finding before it fixes it, so run it again with `mt checkpoint begin <key> --resume`, end the checkpoint, then go on (round `<n+1>`, or the confirming round) |
| `finalize` | "Finalize" in The end of the run |
| `proof` | `proof_sha` and the first snapshot stay: HEAD is no longer `proof_sha`, or `<state_dir>/proof-status.before` exists and the snapshot's status command, written to `<state_dir>/proof-status.after`, differs from it (`cmp`) → something moved while the prover ran: `mt checkpoint end proof --result blocked`, no rerun, and the report names what moved (and `<state_dir>/proof/pids`, the processes it may have left); otherwise `<state_dir>/proof.md` holds a full result for the current HEAD (its `Commit:` is `proof_sha`, every scenario has a `Status:`) → Completion step 3's checks and result on it, `mt checkpoint end proof --result <r>`, no rerun; otherwise `mt checkpoint begin proof --resume` and run Completion step 3 again from its prompt (item 2) on, with no `mt head` and the first snapshot (item 3 writes one only when none exists): the prover first stops what the earlier attempt left |

`changes_open` lists the user findings taken and not yet given to a fixer: rebuild each from
`<state_dir>/changes/reviews/<file>` (its `message`) as The user's Changes reviews says, and add them to
the next `FINDINGS_LIST`, a rerun fixer's too.

A round in `rounds` with `started` and no `finished` (and no later round) → "Reconciling a round" in Review.
A `finished` round with a `<k> gating` verdict, no `review.fix.<n>` checkpoint and no `stop_reason` →
Each round step 8 of that round (its `review-round` gate again, unless it passed: Gates). Ended
checkpoints say how far the review got:

| ended, and nothing after it | go to |
|---|---|
| `review.fix.<n>`, no round `<n+1>` in `rounds` | round `<n+1>` (Each round, step 1) |
| `review.fix.leftovers`, no `confirming` round after it | the confirming round (Leftovers question); never Finalize first: `mt done` refuses `clean` when `reviewed_sha` is not the `head` of the last finished round |
| `finalize`, `verified_sha` unset or not `reviewed_sha` | Finalize step 3 |
| `finalize`, `verified_sha` equal to `reviewed_sha` | Finalize step 4, then Stats, then Completion through the proof step (step 3) when no `proof` checkpoint exists |
| `proof`, `final_status` unset | `mt artifact proof <state_dir>/proof.md` when `proof.md` exists (the session may have stopped before it), then Completion step 4 (the stash restore) and on; never a second proof |

Other phases: brainstorm running with no `<state_dir>/design.md` → resume at Brainstorm step 2, building
on the assumptions and decisions recorded so far (under `interactive` also on `<state_dir>/design-draft.md`,
the design sections written so far); a question whose answer is recorded (`mode` set, the preflight
question's answer in `decisions`, a `Scenarios` decision starting `Approve: `) is not asked again, and step 5
writes the last `Approve: ` decision's examples (or the `scenario <k>:` assumptions) as the Scenarios, never
new ones; `Scenarios` decisions with no `Approve: ` among them → the question again. Brainstorm `skipped` with no
`<state_dir>/design.md` → the questions whose answer is not recorded yet, then Brainstorm step 5. Brainstorm
with `<state_dir>/design.md` present → finish Brainstorm step 5 (`mt artifact design`, then the `design` gate
when `<gates>` has it and it has not passed), then go to Plan. Plan with a plan file in `docs/plans/`
and `plan_rel` unset → finish the plan review and the `plan` gate (unless it passed), then Exec step 1.
Exec step 1 half done → read
`git branch --show-current`, `git stash list`, `worktree_path` and `stash_ref` and do only the missing
part (in place, a current branch other than the `branch` init reported → the branch step ran: keep that
branch, never pick a second name; the `.revmux/` step is idempotent, run it again; `base_ref` set →
`mt branch-base` ran (a rerun only prints the stored `base_ref` and counts, with `moved: false`
whatever the first run did, so running it again is harmless);
`review_base` set → skip `mt branch-base` (with `base_ref` unset it refuses); `review_base` unset
and the plan committed → it is the commit before the plan commit; not committed yet → it is set at that step, after the branch exists; `stash_ref` unset and the `stash_paths` clean → look for this run's stash, never another
run's: `<run_id>` is the last path component of `run`):

```bash
r=refs/make-task/$(printf '%s' "<run_id>" | tr -c 'A-Za-z0-9_-' -)
s=$(git -C <toplevel> rev-parse -q --verify "$r") ||
  { s=$(git -C <toplevel> stash list --format='%H %gs' | M=': make-task <run_id>' awk '{ m = ENVIRON["M"] } length($0) > length(m) && substr($0, length($0) - length(m) + 1) == m {print $1; exit}')
    [ -z "$s" ] || git -C <toplevel> update-ref "$r" "$s"; }
echo "$s"
```

It reads the private ref the push recipe wrote, then this run's entry by its message (writing the
private ref when only the entry has it). It prints a sha → the push ran: `mt set stash_ref=<that sha>`.
It prints nothing → nothing was stashed. The entry stays in `git stash list` after the restore, so a
sha found here after `stash_restored` is set names a stash already back in the tree; the restore
recipe's `stash-applied` marker then keeps it from being applied twice.
`<state_dir>/revmux-tree/list` non-empty (the directory not yet renamed `revmux-tree.restored/`) → the
`.revmux/` edits are set aside (Finalize step 2) and only the copies under `<state_dir>/revmux-tree/files/`
hold them: never `git checkout -- .revmux` outside `mt revmux aside`, never delete or edit that directory;
Completion step 4 or a stop puts them back (`mt revmux put-back`).
`final_status` set → the run is over; only Completion steps 6 and 7 are left (the profile's `## finalize`
section, then the final report; when the section's page is already registered, `mt artifact wrapup` again
and go on). A stop that left the session
without `mt done` (a failing workflow-state command) still owes the stash: see "Every stop gives the
stash back" in Errors.

Checkpoint rules: `begin` on a key that is `begun` fails unless `--resume`; `begin` on an `ended` key
starts a new attempt; `end` on an `ended` key is harmless (it only re-reads the plan's tasks). Keys match `[A-Za-z0-9][A-Za-z0-9._-]*`.

## Start

0. **Profile.** No run exists yet, so this step's questions are plain `AskUserQuestion`s with no `mt`
   call before or after them (no dashboard, nothing recorded). Parse the invocation
   `/make-task [--profile=<name>] [--update] [task text]`: `<name>` is `default` when `--profile` is
   absent; what follows the flags is the task text.
   1. `mt profile resolve --profile <name>` prints `{"name", "dir", "status"}`; `dir` is `<profile_dir>`.
   2. `status` is `missing` and `<name>` is `default` → first use. Tell the user make-task is configuring
      itself for first use, run `mt profile install-default`, and ask one `AskUserQuestion`, the autonomy:
      `default` (recommended: during brainstorm it asks only what needs the user's knowledge or taste),
      `autonomous` (asks nothing, records every choice as an assumption, answers the worktree and
      leftovers questions from the profile's `defaults`) or `interactive` (asks more during brainstorm,
      validates the design section by section, and adds the `design`, `plan` and `review-round` gates).
      Write the answer into the `autonomy:` line of the frontmatter of `<profile_dir>/profile.md` with
      Edit, and tell the user that `/make-task --update` changes the profile later (the interview in
      `references/profiles.md`). When `~/.claude/plugins/data/planning-umputun-cc-thingz/` holds `prompts/`
      or `planning-rules.md`, or `~/.claude/plugins/data/brainstorm-umputun-cc-thingz/` holds
      `brainstorm-rules.md` (`ls` them), add one line: make-task no longer reads them, and
      `/make-task --update` offers to carry them into the profile.
   3. `status` is `missing` for another name, or `--update` is given → follow `references/profiles.md`:
      its new-profile setup and interview, or its update flow. `--update` without task text → stop after it,
      with no run.
   4. `mt profile check --profile <name>`. `ok` false (exit 1) → stop with its `errors` and how to fix
      them: `/make-task --update` (it takes the copies' updates and raises an older `schema`; its interview
      fixes the rest), or edit `<profile_dir>/profile.md` and the copies by hand, never the `schema:` line.
      No `mt init`, no run. `warnings` → tell the user, one line each.
      `updates` non-empty (it lists only the sources it can check without the network) → one line:
      "updates are available for <ids>; run `/make-task --update` to review them". Then go on.
1. `git rev-parse --is-inside-work-tree` — not a git repo → stop and tell the user make-task needs git.
2. `mt init --title "<short task title>" --profile-dir <profile_dir>`. Read its one JSON line and keep:
   `state_dir`, `main_checkout`, `toplevel` (the worktree replaces it in worktree mode, see the names
   above), `branch`, `default_branch`, `has_origin`, `linked_worktree`, `dirty_paths`, `agterm`,
   `serve`, `dashboard_urls`, the profile keys (the table above), `plannotator`, `warnings`. Init runs step 0's check again
   (without the update lookups) and fails (exit 1) on a profile with errors or a template profile,
   creating no run: stop as the Errors row "profile check fails" says. Its `warnings` carry the check's
   warnings, each prefixed `profile <name>: ` (a review `requires` command missing on PATH among them),
   and one for a review phase the profile skips (step 3 handles both). Inside agterm it opens the
   dashboard over the other pane, replacing an earlier run's dashboard left there; when that fails it
   reports `agterm: false` and the run goes on without it. Questions do not depend on agterm: they are
   asked in the terminal, in chat during brainstorm and as an `AskUserQuestion` after it (Questions).
   Init also makes sure `mt serve` answers (Outside agterm): `serve` is `running`, `started`, `off` or
   `failed`, and `dashboard_urls` lists the browser addresses of this run's dashboard (empty unless
   `running` or `started`). Non-empty → tell the user in one line, the `127.0.0.1` address first and the
   others after it. Outside agterm, in Rex, init opens `mt watch` in a floating panel along the top of
   the window (a block split beside the agent when the panel fails); say so in the same line. A server or Rex problem is one of the `warnings` and never stops the run.
3. **Review check.**
   - `review_entry` is null (the profile's `phases.review` is `skip`): the profile chose to run without
     review, so there is nothing to check and nothing to ask.
     `mt assume "no revmux review" --why "profile <profile_name> skips review"`, then go on: no preflight
     and no preflight question, at every autonomy level. The review phase is skipped (Review).
   - Otherwise the revmux preflight: `(cd <main_checkout> && bash <review_scripts>/preflight.sh)`.
     It fails, or init's `warnings` name a review `requires` command missing on PATH (that counts as a
     failed preflight: preflight.sh does not read `requires`) →
     `mt assume "no revmux review" --why "<what preflight or the warning said>"` and the preflight question
     during brainstorm (Errors row "revmux preflight fails at Start").
4. When the session has the `TaskCreate` tool: `TaskCreate` one entry per phase (Brainstorm, Plan,
   Execute, Review, Finalize) and move them with `TaskUpdate` as the phases change. Without it, skip
   this: the dashboard and `mt` carry the phases.

Phase changes go through `mt phase <id> [--activity A] [--note N] [--skipped]` (ids: `brainstorm`, `plan`,
`exec`, `review`, `finalize`). It finishes the running phase, clears an error, re-asserts the sidebar
status `active`, re-reads the plan's tasks (as `checkpoint end` does) and sets the line under the sidebar row to `phase: <id>`, with the current task `2/7` in exec and the round `r2` in review (`mt done` clears it). Smaller steps: `mt activity "<what is happening now>"`. Timeline lines: `mt event "<text>"`.

## Question rule

`<autonomy>` decides which questions reach the user. During brainstorm, sort every question:

1. **Trivial** → decide it and `mt assume "<what>" --why "<reason>"`.
2. **A recommendation a reasonable engineer would accept** → take it and `mt assume`.
3. **Needs the user's knowledge or taste** → ask it (Questions). One question at a time.

Each autonomy level is a preset. The classes it asks go to the user (Questions); every other class is
`mt assume`:

| `<autonomy>` | brainstorm questions asked | the design | gates (preset) | worktree question, leftovers question (preset) |
|---|---|---|---|---|
| `autonomous` | none: class 3 too becomes `mt assume` with the reason | written once | none | not asked: answered from `defaults` |
| `default` | class 3 | written once | none | asked |
| `interactive` | classes 2 and 3 (class 2 with the recommendation marked) | validated section by section (Brainstorm step 2) | `design`, `plan`, `review-round` | asked |

`<gates>` is the list this run shows: the profile's `gates` when its `profile.md` sets them, else the
preset's. `<ask>` is the list of those two questions this run asks, `mode` for the worktree question and
`leftovers` for the leftovers question: the profile's `ask` when its `profile.md` sets it, else the
preset's (none under `autonomous`, both otherwise; null in a run started before this key: the preset's).
A question `<ask>` leaves out is not asked at any autonomy level: it is answered from `<defaults>` and the
answer is recorded with `mt assume`: the worktree question from `defaults.mode` (`worktree` or `inplace`;
it never overrides the linked-worktree rule, which always runs in place), the leftovers question from
`defaults.leftovers` (`fix` or `leave`). `ask` changes nothing else: the brainstorm questions, the gates
and the error questions stay as `<autonomy>` and `<gates>` set them.

The `Scenarios` question (Brainstorm step 2) is a class-3 brainstorm question with a fixed title: asked
where the preset asks class 3, folded into the `design` gate when `<gates>` has it, and one `mt assume` per
scenario under `autonomous` without that gate.

After brainstorm every question becomes `mt assume` with the reason, at every level. The only later
questions are the error questions (Errors), which are asked at every level, the gates in `<gates>` and the
leftovers question.

### Questions

The run asks one question at a time, with the options listed where it is asked. The phase decides the
form:

- **During Brainstorm, a chat question** (Chat questions): a brainstorm question, the `Scenarios`
  question, a design-section question, the preflight question, the worktree question and the `design` gate.
  Never an `AskUserQuestion` here.
- **After Brainstorm, one `AskUserQuestion`** (Menu questions): the `plan` and `review-round` gates, an
  error question and the leftovers question.

For both forms:

- **Long material** is named by its artifact, registered before the question so the dashboard opens it:
  `mt artifact design <state_dir>/design.md` before the `design` gate (and, under `interactive`,
  `mt artifact design <state_dir>/design-draft.md` with the design written so far before each
  design-section question), `mt artifact plan <absolute plan path>` before the `plan` gate, and the Review
  view, which `mt review start` registers, for the `review-round` gate and the leftovers question.
- **Options.** 2–4 options, each with its pro and con. The recommended option comes first and is marked
  as recommended. There is no delegate option: the user picks an option or answers in their own words.
- **Before and after.** Before it, `mt activity "Waiting for your answer · <topic>" --wait`, except before
  an error question (`mt fail` already shows the error). After the answer, `mt decide "<question>" "<answer>"`,
  then a normal `mt activity` (after an error question, the Errors row's next step).
- **Gates.** A gate's question is its exact title, and `mt decide` records `Approve`, `Revise` or the
  user's text, so "a gate has passed" (Gates) reads the decisions as it always did.
- **Own words.** The user's own text answers a brainstorm question, the `Scenarios` question (edits by
  example number), a design-section question, a gate (the change wanted) and the leftovers question. For
  every other question, text that maps to no option asks the same question again.
- **One option.** An error question with one option (`stop`, `keep`) is not asked: the run takes that
  option and says why in its report.

#### Chat questions

The user moves between sessions and projects and comes back to this one without its context. A chat
question stands on its own, in this order:

1. First line: the project, the task title and the phase, `<project> · <task title> · brainstorm`.
2. The task in one or two sentences, as the user would describe it.
3. What this question decides, in the user's words. A term from the code, a concept doc or an earlier
   answer is explained where it first appears, or replaced by what it means. Nothing points back to an
   earlier message ("as above", "the option we discussed"): restate it.
4. A concrete case: the starting state, the action, and what each option makes happen. A design-section
   question gives the section's text here; the `Scenarios` question and the `design` gate give the
   scenarios, each a paragraph that starts with a bold label in the user's language (`**Example 1.** …`);
   the worktree question lists the dirty paths.
5. The options, numbered from 1. They are the only numbered list in the message: everything above them uses
   paragraphs, bold labels or `-` bullets, never lines that start with `1.`.
6. Last line: the question itself and how to answer (an option number, or own words).

Write it in the language the user writes in. The question ends the message and the turn: nothing after it,
no second question. The user's next message is the answer. A reply that settles it → `mt decide`
(Before and after). A reply that asks back or settles nothing → answer it, then ask the question again in
full, in the same form; nothing is recorded until it is settled.

#### Menu questions

An `AskUserQuestion` carries a short context in its question text: what is at stake and the
recommendation. An option's pro and con become its description, the recommended option's label ends in
"(Recommended)", and "Other" takes the user's own words.

### Gates

A gate is a question the run asks at a fixed point when `<gates>` names it, at any autonomy level. Its
title is fixed: `Gate: design`, `Gate: plan`, `Gate: review-round <n>` (round `<n>`). Its options are
"Approve (Recommended)" and "Revise"; the user's own text is the change they want. "Revise" without text → ask
the same gate again, now asking for the change in the user's words. "Approve" → go on.
Each answer is recorded with `mt decide "<the gate's title>" "<Approve, Revise or the text>"`. A gate
**has passed** when the last entry in `decisions` with its title is `Approve`, or `assumptions` hold
`<its title> → Approve` (a delegated answer, which older make-task versions recorded); Recovery shows a
gate that has not passed again.

| gate | when | the question names | a revision |
|---|---|---|---|
| `design` | Brainstorm step 5: after `design.md` is written and `mt artifact design` registered it | the scenarios first (Brainstorm step 2), then the Design view | change `design.md` per the text, `mt artifact design <state_dir>/design.md` again, then ask the gate again |
| `plan` | Plan step 4: after the plan reviewer's findings are applied and `mt artifact plan` registered the plan, before Exec | the plan's path and goal, the Plan view | change the plan per the text (still before Exec, so still the orchestrator's only plan-editing window), one `mt assume "<change made>" --why "plan gate: <text>"` per change, `mt artifact plan <absolute plan path>` again, then ask the gate again |
| `review-round` | Each round step 8: after the round's one-line report, before its fixer | how many gating findings the fixer would get, the Review view | the text narrows or changes which findings the fixer gets (`FINDINGS_LIST`); a gating finding it takes away is recorded for the round, and one it rules out is excluded from every later round (Each round step 8); then the fixer runs, with no second gate |

## Subagent prompts

Every subagent is an Agent call with `subagent_type: "general-purpose"` and `mode: "bypassPermissions"`,
except the plan reviewer (Plan step 3: `Plan`, without `bypassPermissions`). One subagent at a time.
An "Execute task" agent (Exec step 4, a retry too) also gets `model: <exec_task_model>` when it is set and
is a model the Agent tool takes; the fixers, the finalizer and every other subagent run on the session's
model.

### Resolving and substituting

1. Resolve the template from the main checkout (project and user overrides apply):
   `(cd <main_checkout> && bash <exec_scripts>/resolve-file.sh prompts/<name>.md <exec_data>)`
   for `task`, `fixer` and `finalizer`. Custom rules:
   `(cd <main_checkout> && bash <exec_rules> planning-rules.md <exec_data>)`.
   `resolve-file.sh` takes the project's `.claude/exec-plan/prompts/<name>.md`, else
   `<exec_data>/prompts/<name>.md`, else the exec companion's own prompt; `<exec_data>` starts empty, so
   a run uses the profile copy's prompts unless the project overrides them.
   The resolved file is a wrapper (a heading and a "Use this … replace …" line) around the prompt in a
   fence. Keep only the prompt: the lines between the first line that is exactly ```` ``` ```` and the
   last line that is exactly ```` ``` ```` (a prompt with fences inside keeps them: the outer pair is the
   first and the last). The wrapper names `USER_RULES` and `FINDINGS_LIST` itself and must not be passed on.
2. Append the addenda: task → the profile's `## exec` section (when `<profile_dir>/profile.md` has one),
   then harness; fixer → harness + fixer; finalizer → harness, plus no-origin when `has_origin` is false,
   plus local-base when `base_ref` is the local `default_branch` (`mt status`). The harness comes after the profile section, so its rules win.
3. Substitute every structural placeholder:

   | token | value |
   |---|---|
   | `PLAN_FILE_PATH` | the plan's absolute path in the current toplevel (`plan_path` from `mt status` once `mt plan` ran) |
   | `PROGRESS_FILE_PATH` | the progress file (`progress_path`) |
   | `DEFAULT_BRANCH` | `default_branch` |
   | `${CLAUDE_PLUGIN_ROOT}` | `exec_root` (the profile's copies have it rewritten already; a project override in `.claude/exec-plan/prompts/` may still carry it) |
   | `RESOLVE_SCRIPT` | `<exec_scripts>/resolve-file.sh` |
   | `PLUGIN_DATA_DIR` | `exec_data` |

4. Write the result to `<state_dir>/prompts/<name>.md` and check it:
   `grep -nE 'PLAN_FILE_PATH|PROGRESS_FILE_PATH|DEFAULT_BRANCH|RESOLVE_SCRIPT|PLUGIN_DATA_DIR|REVIEW_PHASE|DIFF_COMMAND|\$\{CLAUDE_PLUGIN_(ROOT|DATA)\}|<exec_scripts>|<review_base>|<pre-existing paths>' <state_dir>/prompts/<name>.md`
   must print nothing (the last three are the harness addendum's fill-ins: an unfilled `<exec_scripts>`
   would make every `[decision]` line a failed redirection). A hit →
   `mt fail "unsubstituted placeholder in <name>.md"` and stop (Errors).
5. Only then insert the free-text values, so a finding or a rule that quotes a token cannot trip the
   check: `USER_RULES` = `ADDITIONAL CUSTOM RULES:` + newline + the rules output (empty string when there are
   none); `FINDINGS_LIST` = the findings (fixer only). Pass that final text as the prompt.

### Harness addendum (task, fixer, finalizer)

Append verbatim, then fill `<review_base>` with the stored `review_base`, `<exec_scripts>` with the
profile's `exec_scripts`, and `<pre-existing paths>` with `stash_paths` in place (the user's edits stashed
at Exec step 1), or `none` in worktree mode (those edits stay in the main checkout and are not in the
worktree) and when nothing was stashed:

```text
MAKE-TASK HARNESS RULES (they override anything above that conflicts):
- Never move, rename or delete the plan file PLAN_FILE_PATH. If a checkbox says to move it to a
  completed/ directory, mark it [x] and move nothing: the orchestrator moves the plan at the very end.
- No human is available. Never ask the user a question (no AskUserQuestion, no pausing for input).
  Decide judgment calls the plan does not settle from the project's CLAUDE.md, lint rules and code
  conventions.
- Log every judgment call as one line in the progress file that starts with [decision] or [deviation]
  followed by the reason, using only the append script:
  printf '%s\n' '[decision] <what> - <why>' | bash <exec_scripts>/append-progress.sh PROGRESS_FILE_PATH
- Stage and commit only the paths you changed for this work, named with an explicit pathspec on both
  commands, as file names (--literal-pathspecs: no globs), each command in its own Bash call:
  git --literal-pathspecs add -- <path> ...
  git --literal-pathspecs commit -m "<message>" -- <path> ...
  Do not use stage-and-commit.sh: it ends in a bare git commit, which commits everything staged, not
  only your paths. Never git add -A, git add ., git commit -a, git stash or git checkout -- on
  paths you did not change. Never stage anything under .revmux/.
- Write every word of a git command out: each path in full, no shell variable holding paths, no git
  inside $(...) or backticks. Change files with the Edit and Write tools, not with shell heredocs or
  scripts that write files. In a worktree, one plain command per Bash call: no ; or && chain, no
  shell variable, function or loop (a pipe into a script is fine). When a command is refused because
  the session is isolated in a worktree, rewrite it by these rules and run it again.
- The user's own uncommitted edits to these paths are stashed and come back at the end: <pre-existing paths>.
  Never git stash, git stash pop/apply/drop or git checkout them; edit and commit one only when the plan
  needs that file changed.
- This task's commits are the ones after <review_base>. Never squash, reword, reorder or drop
  <review_base> or any commit before it.
- Never push.
- Tests: add or change a test only for a failure you can name that a user would see and nothing
  cheaper shows (lost or corrupted data, a race, a migration, an action on the wrong target, a broken
  contract another component relies on). A bug fix starts with a test that reproduces the bug. Of a
  table of similar cases keep one or two. Never test labels, texts, menu contents or order, constants,
  version numbers, that a mock was called, or the same check once per field, flag or command. A test
  that a deliberate change breaks: update it, or delete it when it only restated the old value. A task
  with no new test is fine; its progress entry says why. The project's own test rules win over these.
```

### Fixer addendum

```text
MAKE-TASK FIXER RULES - size each fix to its finding's severity first:
- critical and major: fix the mechanism in full.
- minor: make the smallest change that removes the mechanism the finding names. Add no state field,
  CLI flag or subcommand, file format, script or module, and touch no file the finding does not name
  unless the fix cannot work without it. When the finding's `fix` offers options, take the cheapest
  one that removes the mechanism. When only a larger change would, write the limit down where the
  finding points (a comment, or the doc that states the behavior) and log it as a [decision] line.
- A finding with source "user (plannotator)" is the user's own request, not a defect to verify: carry
  it out, never discard it as a false positive, and read the places it names from its body (it has no
  file or line).
Then, before committing each fix, do these three checks in this order (for a minor, within the
files the fix touches):
1. Sweep for the shape, not the site. Name the defect the finding demonstrates as a construct (for
   example "a switch over a three-value enum that only tests one end"), grep the repo for that construct
   - the pattern, not the literal string - and fix every occurrence in the same commit.
2. Enumerate what the fix touched: every value of an enum or set of string constants you branched on and
   every transition between them where direction matters; every field of a struct you folded, copied or
   serialized; every platform, filesystem or executor the code branches on; every error class (absent,
   unreadable, malformed, present-but-empty); both sides of a ratio drawn from one population. A test
   must tell the cases apart, not only pin the case that prompted the fix.
3. Re-read the finding, then read your fix against it: fix the mechanism the finding names, not the
   example it uses.
Then run the tests and the linter. A fix that breaks the build is not committed. Never edit code to
settle an open question; only the findings listed are in scope.
```

### No-origin addendum (finalizer, only when `has_origin` is false)

```text
THIS REPOSITORY HAS NO origin REMOTE: skip every git fetch and every rebase step above. Wherever the
instructions say origin/DEFAULT_BRANCH, use DEFAULT_BRANCH instead, in every command. A rebase skipped
for this reason is not a failure; report it as "rebase skipped (no origin)".
```

### Local-base addendum (finalizer, only when `base_ref` is `default_branch` and `has_origin` is true)

Exec step 1's `mt branch-base` stores `base_ref` = `default_branch` only with `origin` and a local default
ahead of `origin/<default>`, so the condition implies both. Append verbatim, then fill `<review_base>` with
the stored `review_base`, as in the harness addendum (the Resolving step 4 grep catches an unfilled one):

```text
THE TASK'S BRANCH STARTS FROM THE LOCAL DEFAULT_BRANCH, WHICH HOLDS COMMITS origin/DEFAULT_BRANCH LACKS.
A rebase onto origin/DEFAULT_BRANCH would rewrite them: skip every git fetch, and in place of the rebase
above run: git rebase --onto DEFAULT_BRANCH <review_base>
It replays only this task's commits and does nothing when DEFAULT_BRANCH has not moved. Wherever the
instructions say origin/DEFAULT_BRANCH, use DEFAULT_BRANCH instead: where the commits are listed for
squashing, the task's commits are DEFAULT_BRANCH..HEAD, and an interactive rebase for the squash starts at
DEFAULT_BRANCH. Report the rebase as "onto local DEFAULT_BRANCH".
```

## Brainstorm

Inputs: the user's task text (the invocation without `--profile` and `--update`) and the repository at
`<toplevel>`. Output: the design, which step 5 writes to `<state_dir>/design.md`.

1. `mt phase brainstorm --activity "Brainstorm · understanding the task"`.
2. Read `<brainstorm_entry>` and follow it (Running a companion) with the task text as its input, then the
   profile's `## brainstorm` section. Every question goes through the Question rule for `<autonomy>`:
   asked as Questions says, one at a time, and only for the classes the preset asks. Under `interactive`
   the design is validated section by section before step 5, whatever the copy says: sections of 200–300
   words, each one a question shaped like a gate (Gates: "Approve" / "Revise", own words), its question
   "Design section <k> of <m>: <name>". Before it, write the sections validated so far and this one to
   `<state_dir>/design-draft.md` and run `mt artifact design <state_dir>/design-draft.md`, so the Design
   view shows the section. A revision changes the section and asks its question again.

   Step 2 ends with **the scenarios**: 2–3 numbered examples of the result, in the words of whoever uses
   it (a reader of a page, a developer at a command line, another agent), each with a starting point, an
   action and what is seen after it. Concrete data from the task; for a refactor, "nothing changes for you"
   and how that shows; no example without an action and an observation; an open point is written into the
   example as the proposed behavior. An example in this file stays generic: it names no device or project.
   - `<gates>` has `design` → no separate question: the scenarios come first in the `design` gate's
     question text (Brainstorm step 5). Under `interactive` they are not one of the design sections
     validated above, so they are asked once, in the gate.
   - otherwise, under an autonomy that asks class 3 (`default`, `interactive`) → the `Scenarios` question
     (Questions), before the preflight question (step 3) and the worktree question (step 4): question
     `Scenarios`, its case the examples, labelled as Chat questions says ("this is how the result will
     look for you"); options
     "Approve (Recommended)" and "Revise"; the user's own text is edits by example number (`2: …`).
     "Revise" without edits → ask again, now asking for the edits by example number. A revision
     rewrites the examples; the question is asked again only when a revision changed the behavior (a
     wording-only edit is recorded and not asked again). Record each answer with
     `mt decide "Scenarios" "<Approve, Revise or the text>"`; the answer that settles them ("Approve", or
     a wording-only edit) is recorded with the examples as approved, `"Approve: 1. … 2. …"`, so a resumed
     run has their text.
   - `autonomous` without the `design` gate → no question:
     `mt assume "scenario <k>: <text>" --why "autonomous: not asked"` per example.
3. The preflight question, only when Start step 3's preflight failed (Errors row "revmux preflight fails at
   Start"). A review the profile skips has no question.
4. **Last question — worktree or in place**, only when `linked_worktree` is false. When `<ask>` lacks
   `mode` (the `autonomous` preset, or the profile's `ask`) there is no question: `mt set mode=<defaults.mode>` and
   `mt assume "mode <defaults.mode>" --why "profile <profile_name>: defaults.mode, not asked"` (on a dirty tree name in
   `--why` which paths stay behind in worktree mode, or are stashed in place; in worktree mode with
   `branch` set and not `default_branch`, say in `--why` that the worktree starts where
   `worktree.baseRef` puts it, moved onto the local `<default_branch>` when that start is
   `origin/<default_branch>` and the local one holds commits origin lacks, so `<branch>`'s own commits may
   be absent from it). Otherwise the question:
   - question "Run the task in a worktree or in place?"; options "Worktree (Recommended)" and "In place";
   - clean tree: worktree = a new branch under `.claude/worktrees/`, this checkout stays as it is;
     in place = the feature branch is created in this checkout;
   - `branch` is not `default_branch` (the user started on a branch of their own): say so in the question.
     In place make-task keeps a non-default branch, so the task's commits land on `<branch>` itself.
     A worktree starts where `EnterWorktree` puts it: the `worktree.baseRef` setting decides
     (`fresh`, the default, branches from `origin/<default_branch>`; `head` from this checkout's HEAD).
     A start at `origin/<default_branch>`, whichever setting put it there, is moved onto the local
     `<default_branch>` at Exec step 1 when the local one holds commits origin lacks. `<branch>`'s
     own commits may still be absent from it. Either way the review covers only the
     commits after the plan commit's parent (`review_base`, set at Exec step 1);
   - dirty tree (`dirty_paths` without `.revmux/` and the paths under it is non-empty): list those paths
     in the question and explain both options in their descriptions: **worktree** — those edits stay in
     this checkout and are absent from the worktree; **in place** — make-task stashes those paths before
     execution and restores them at the end;
   - `.revmux/` is never stashed: the review needs the project profile in place. In place, its staged
     changes are saved and unstaged for the run (so no commit takes them) and staged again at the end;
     its edits to tracked files are set aside while the finalizer rebases (`git rebase` refuses a tree with
     unstaged changes) and put back at the end;
   - record the answer: `mt set mode=worktree` or `mt set mode=inplace`.

   In a linked worktree there is no question, at any autonomy level: the run stays in place (on a dirty
   linked worktree, with the stash): `mt set mode=inplace`.
5. Write `<state_dir>/design.md`. It starts with two sections: **Scenarios** (numbered, as approved in
   step 2) and **Proof recipe** (internal, never part of a question's text): per scenario how to check it
   (a project command, a script, a browser, an API call), the safety it needs (disposable data, a local
   server, a dry run), an `n/a` decided in advance with its reason, or "recipe: find during proof" when no
   way is known; never an invented command. Then goal, chosen approach and why, the design (components,
   data flow, error handling, testing), decisions and assumptions so far, out of scope. Then
   `mt artifact design <state_dir>/design.md`, then the `design` gate when `<gates>` has it (Gates).

**Brainstorm skipped** (`<brainstorm_entry>` null: the profile's `phases.brainstorm` is `skip`):
`mt phase brainstorm --skipped --note "skipped by profile"`, then the scenarios: 1–3 written from the task
text under step 2's rules, and asked, folded into the `design` gate or assumed by the same rule; then steps 3
and 4 as written (the preflight question when the preflight failed, and the worktree question, are still
asked), then step 5 with a minimal `design.md`: the Scenarios and the Proof recipe first, the task text as
the goal and the design, "brainstorm skipped by profile `<profile_name>`" as the approach, the assumptions so
far.

## Plan

Inputs: the absolute path of `<state_dir>/design.md`, the assumptions and decisions recorded so far (from
`mt status` or your notes), and the plan directory `<toplevel>/docs/plans/`. Output: one plan file there.

1. `mt phase plan --activity "Plan · writing the plan"`.
2. Read `<plan_entry>` and follow it (Running a companion) with those inputs, then the profile's
   `## plan` section. Record the testing approach it settles:
   `mt assume "testing approach: <x>" --why "<reason>"`. No commit, whatever the companion's last step
   says: the plan stays uncommitted until Exec step 1 has its branch. Three changes to the companion's
   plan template, whatever it says:
   - no separate "Verify acceptance criteria" task: its checks (every requirement implemented, the edge
     cases, the full test suite, the e2e tests when the project has them) go as the last checkboxes of
     the last task that changes code;
   - no checkbox that moves the plan to `completed/`: the orchestrator moves it (Completion);
   - tests by the Tests rule of the Harness addendum: a test checkbox names the failure it guards, and a
     task with no test checkbox says `no new test: <why>`.
3. Plan review, when `<plan_reviewer>` is set: Read `<plan_reviewer>`, drop its frontmatter, and run the
   body as one Agent call with `subagent_type: "Plan"` (Claude Code's built-in read-only type: no Edit,
   Write or NotebookEdit tool) and `model: <plan_reviewer_model>` (left out when null or not a model the
   Agent tool takes), without `bypassPermissions`, description "Review plan", prompt: the body, then
   "Review the implementation plan at `<absolute plan path>` against the design at
   `<state_dir>/design.md`. Report findings only; change no files. No human is available: ask no
   questions. Judge the plan's tests by these rules, not by the plan template's: " followed by the Tests
   rule of the Harness addendum (from "add or change"). Its Bash tool can still write, so guard the plan:
   before the call `cp <plan> <state_dir>/plan.before-review.md`; after it, the plan differs from the saved copy (`cmp`) →
   copy the saved one back and
   `mt assume "reverted the plan reviewer's edit to the plan" --why "the reviewer changes no files"`.
   Compare nothing else (no HEAD or `git status` check): during Plan `<toplevel>` is still the user's
   checkout, and the user may edit or commit there while the reviewer runs. Apply its findings to the plan
   yourself without asking: one
   `mt assume "<change made>" --why "plan-review: <finding>"` per applied change, and one
   `mt assume "kept <x>" --why "<reason>"` per finding you reject. The Agent tool refuses the `Plan` type
   (this Claude Code has none) → no plan review:
   `mt assume "no plan review" --why "the Agent tool has no Plan agent type"`, then step 4.
   `<plan_reviewer>` null → `mt assume "no plan review" --why "profile <profile_name> names no plan reviewer"`.
4. The `plan` gate when `<gates>` has it: first `mt artifact plan <absolute plan path>`, so the Plan view
   shows the plan, then the gate (Gates). Steps 3 and 4 are the only time the orchestrator edits the plan;
   from Exec on only subagents do.

## Exec

Inputs: the reviewed plan file, the exec companion's scripts `<exec_scripts>` and its prompts (Subagent
prompts), the profile's `## exec` section (it goes into the task prompt). The exec companion has no entry
file: this section is the playbook.

`mt phase exec --activity "Exec · branch and plan commit"`.

1. **Branch and plan commit**. `review_base` is recorded last, right before the plan commit (below): in
   worktree mode the branch HEAD is only known after `EnterWorktree` (`worktree.baseRef` decides it) and,
   when the local `<default_branch>` holds commits `origin/<default_branch>` lacks, after `mt branch-base`
   moved it onto the local one.
   - **Branch name**, for every branch this step creates: worktree mode, and in place when `branch` is
     null (detached HEAD) or `default_branch`. In place on any other branch there is no new branch: the
     commits land on `<branch>`; skip this recipe. Pick a name no branch and no worktree has yet. The
     plan's name without its date can repeat an earlier task's (same topic); an old branch of that name
     may be stale, merged or checked out in a worktree, and `git branch -m` refuses an existing branch:

     ```bash
     base=$(bash <exec_scripts>/create-branch.sh --print-name <plan>) || exit 1
     name=$base; i=2
     while git -C <main_checkout> show-ref --verify --quiet "refs/heads/$name" ||
       git -C <main_checkout> show-ref --verify --quiet "refs/heads/worktree-$name" ||
       [ -e <main_checkout>/.claude/worktrees/"$name" ]; do
       name=$base-$i; i=$((i + 1))
     done
     echo "base=$base name=$name"
     ```

     `name` differs from `base` → `mt assume "branch <name>" --why "<base> is taken by an earlier branch or
     worktree"`. Never run `create-branch.sh <plan>` itself: it checks out an existing branch of that name.
   - worktree chosen → the `EnterWorktree` tool with `name` (the session moves into
     `.claude/worktrees/<name>/` on branch `worktree-<name>`; Worktree isolation applies from here on);
     `git branch -m <name>` (never `-M`: it would overwrite a branch of the user's; failing → Errors row
     "worktree branch"); verify with `mt main-branch --expect '<branch>'` (`''` when `branch` is null)
     that the main checkout is still on the `branch` init reported (exit 1 → `mt fail` and stop: isolation
     breach); `mt set worktree_path=<wt>`; then `mkdir -p` the plan's directory in the worktree and, in its own
     call, `mv` the untracked plan file there from the main checkout;
   - in place (or dirty linked worktree), in this order, so that nothing that can fail runs while the
     user's edits sit only in the stash:
     1. **Branch first.** When the name recipe ran: `git -C <toplevel> checkout -b <name>`. It starts at the
        current HEAD and keeps the index and the working tree as they are. Failing → Errors row "in-place
        branch"; nothing is stashed yet.
     2. **Staged `.revmux/` changes.** The review needs `.revmux/` in the tree, so it is never stashed, but
        what the user staged there must not ride along in a task commit, nor in the stash's index commit
        (`stash apply --index` would then fail at the end). Save it and unstage it, one Bash call
        (idempotent: a rerun keeps the first save):

        ```bash
        p=<state_dir>/revmux-index.patch
        mt_git() { git -C <toplevel> -c diff.noprefix=false -c diff.mnemonicPrefix=false -c diff.relative=false "$@"; }
        mt_diff() { mt_git diff --no-textconv --no-ext-diff --no-color --binary -U3 --src-prefix=a/ --dst-prefix=b/ "$@"; }
        new=0
        [ -e "$p" ] || { mt_diff --cached -- .revmux > "$p.tmp" && mv "$p.tmp" "$p" && new=1; } || exit 1
        [ -s "$p" ] || { echo "revmux_saved=no"; exit 0; }
        if ! mt_diff --cached --quiet -- .revmux; then
          t=$(mktemp -d) || exit 1; ok=0
          GIT_INDEX_FILE="$t/i" mt_git read-tree HEAD &&
            GIT_INDEX_FILE="$t/i" mt_git apply --cached --whitespace=nowarn --no-ignore-whitespace "$p" &&
            GIT_INDEX_FILE="$t/i" mt_git ls-files -s -z -- .revmux > "$t/want" &&
            mt_git ls-files -s -z -- .revmux > "$t/have" && cmp -s "$t/want" "$t/have" && ok=1
          rm -rf "$t"
          if [ "$ok" != 1 ]; then [ "$new" = 1 ] && mv "$p" "$p.unsafe"; echo "revmux_saved=unsafe"; exit 1; fi
          mt_git reset -q -- .revmux || exit 1
        fi
        echo "revmux_saved=yes"
        ```

        The working copies under `.revmux/` stay as they are; Completion step 4 stages the patch again.
        The diff ignores the user's git config (textconv drivers, external diff, color, prefixes, context
        size), and the unstage runs only after the patch round-trips: HEAD plus the patch, in a scratch
        index, must give exactly the staged `.revmux/` entries (same blob ids, so the same bytes). A patch
        is safe here, unlike for the working copies: `diff --cached` compares blobs and `apply --cached`
        writes blobs, so no clean or smudge filter, `core.autocrlf` or `eol` attribute runs on either side. `revmux_saved=unsafe` (it does not, so the
        reset would lose staged content) leaves the index as it was and renames a patch made by this call
        to `revmux-index.patch.unsafe`, so no later recipe applies it.
        A non-zero exit → `mt fail "saving staged .revmux changes failed"` and stop (Errors).
     3. **Stash.** Re-read the dirty paths now, not the init snapshot (paths
        deleted since init would fail the push, paths dirtied since would be missed):
        `mt dirty --exclude <plan>`. It drops `.revmux/` and the plan, lists every untracked file on its own
        (so a stash of an untracked directory cannot take the plan with it), stores the list as `stash_paths`
        and prints `{"paths": [...], "quoted": "...", "unstage": [...], "unstage_quoted": "..."}`. `<paths>` =
        `quoted`, `<unstage>` = `unstage_quoted` (may be empty). When `paths` is non-empty, run this in one
        Bash call, with `<run_id>` the last path component of `state_dir` (the stash message names the run, so
        recovery finds this run's stash and no other). `mt init` builds that name from `[A-Za-z0-9_-]` only
        (other characters of the checkout's directory name become `-`), so `<run_id>` goes into the recipes
        as it is, never quoted:

        ```bash
        unstage=(<unstage>)
        if [ ${#unstage[@]} -gt 0 ]; then
          for f in "${unstage[@]}"; do
            if [ -e <toplevel>/"$f" ] || [ -L <toplevel>/"$f" ]; then printf '%s\0' "$f"; fi
          done >> <state_dir>/stash-rm-cached || { echo "push=unsaved"; exit 1; }
          printf '%s\0' "${unstage[@]}" >> <state_dir>/stash-unstaged || { echo "push=unsaved"; exit 1; }
          git -C <toplevel> --literal-pathspecs reset -q -- "${unstage[@]}"
        fi
        r=refs/make-task/$(printf '%s' "<run_id>" | tr -c 'A-Za-z0-9_-' -)
        ours() { git -C <toplevel> stash list --format='%H %gs' | M=': make-task <run_id>' awk '{ m = ENVIRON["M"] } length($0) > length(m) && substr($0, length($0) - length(m) + 1) == m {print $1; exit}'; }
        before=$(ours)
        git -C <toplevel> --literal-pathspecs stash push -u -m "make-task <run_id>" -- <paths>; echo "push=$?"
        after=$(ours)
        if [ -n "$after" ] && [ "$after" != "$before" ]; then git -C <toplevel> update-ref "$r" "$after" || echo "ref=failed"; fi
        left=$(git -C <toplevel> --literal-pathspecs status --porcelain --untracked-files=all -- <paths> | wc -l | tr -d ' ')
        echo "before=$before after=$after left=$left"
        ```

        `before` and `after` are this run's entry, found by its message, never the tip of `refs/stash`:
        another terminal can store a stash between the push and the lookup, and the tip is then its stash.
        `ours` hands the message to awk through `ENVIRON` and compares whole strings: `awk -v` would read
        backslash escapes in it, and a lookup that misses this run's entry reads as "nothing stashed".
        The recipe copies the sha to the private ref `refs/make-task/<run_id>` (characters a ref name cannot
        hold become `-`), so the stash commit survives `git gc` even when the entry leaves `git stash list`;
        the restore applies that sha and never touches the stash list. `ref=failed` is not a stop: the
        stash entry still holds the edits and the restore takes the sha from `stash_ref`.

        `--literal-pathspecs` makes git read every path as a file name, never a pattern: an untracked file
        named `*.md` must not pull the excluded plan into the stash. `unstage` holds only the paths in HEAD
        that the index no longer has (staged deletions, rename sources): `stash push -- <paths>` cannot match
        them and exits 128 half done. Resetting them puts HEAD's version back in the index, where there was
        nothing, so no staged content is lost; the recipe first appends them to `<state_dir>/stash-unstaged`
        (a rerun adds nothing: they are no longer staged), and the ones whose file is still in the tree (a
        `git rm --cached`: the deletion is in the index only) also to `<state_dir>/stash-rm-cached`. Such a path
        can come out of the reset clean, so no stash holds it; the restore stages every recorded deletion
        again whether or not a stash was made (a staged rename comes back a rename). Every other path
        stays staged: the stash's index commit keeps staged content the tree no longer has (a staged hunk
        overwritten or reverted since), and the restore puts it back. Never reset the other paths.
        - `after` non-empty, different from `before`, and `left=0` → `mt set stash_ref=<after>`. `push` may
          be non-zero here: when every listed path's working copy equals HEAD (a file staged, then deleted or
          reverted in the tree), git saves the stash, finds nothing to clean and exits 128. The stash holds
          the staged content and the paths are clean.
        - `push=0` and `after` empty → nothing was stashed; set nothing.
        - anything else → Errors row "stash push fails".
   - then, in both modes and in the tree the commits go to (`<toplevel>` is the worktree in worktree
     mode), settle the branch's base, record where the task's work starts and commit the plan (only that
     path), each command in its own Bash call (Worktree isolation): first `mt branch-base`. It compares the
     local `<default_branch>` with `origin/<default_branch>` and prints one JSON line
     `{"base_ref": …, "ahead": …, "behind": …, "moved": …}`. `moved` true → this was a worktree whose branch
     sat at `origin/<default_branch>` while the local one is ahead: `mt` reset it onto the local
     `<default_branch>` (`git reset --keep`, so the untracked plan file stays). `base_ref` is the base the
     branch starts from: `<default_branch>` when it starts at the local tip that holds commits origin lacks
     (the finalizer then rebases onto the local branch, Finalize step 2), `origin/<default_branch>`
     otherwise, null when there is no `origin/<default_branch>` to compare with (every later step then
     keeps its no-`base_ref` behavior). A non-zero exit is a failing
     workflow-state `mt` command (Errors). Then `mt head review_base` (the review, the Changes view and the
     finalizer's squash limit all start there; the next `mt plan` turns the Changes button on, so the
     user can follow the task's work while it runs), then
     `git -C <toplevel> --literal-pathspecs add -- <plan>`, then in its own call
     `git -C <toplevel> --literal-pathspecs commit -m "docs: add <topic> plan" -- <plan>`.
2. **Progress**: `bash <exec_scripts>/init-progress.sh /tmp/progress-<plan-stem>.txt <plan> <feature branch>`
   (the branch the commits go to, not `<branch>`: `<name>`, or `<branch>` in place on a branch of the
   user's; `git branch --show-current` in its own call prints it), then
   `mt plan <absolute plan path in the current toplevel> --progress /tmp/progress-<plan-stem>.txt`.
3. **Prompt**: build the task prompt from `prompts/task.md` per Subagent prompts (task → the profile's
   `## exec` section, then the harness addendum).
4. **Loop**: re-read the plan; first Task section (`### Task N:` or `### Iteration N:`) with `[ ]` →
   `mt checkpoint begin exec.task.<n>` (add `--resume` when `mt status` lists it `begun`), `mt refresh`,
   `mt activity "Task <n> · <title>"`, show the task's
   open checkboxes to the user, then one Agent (`general-purpose`, `bypassPermissions`, `model:
   <exec_task_model>` when set, description "Execute task <n>") with the prompt; wait for it. Re-read the plan: the section's boxes checked →
   `mt checkpoint end exec.task.<n> --result done`, `mt refresh`; not checked → one retry with a fresh agent
   and the error details appended to the prompt (the checkpoint stays `begun`), then `mt fail "Task <n> failed
   after one retry"` and the error question (its `retry` reruns the task with
   `mt checkpoint begin exec.task.<n> --resume`). Stop when no `[ ]` remains in any Task section (max 50 iterations).
   One task agent at a time. Never fix or debug code yourself, and never stop the loop on an agent's
   return text — only the plan's checkboxes count.
5. **Reconciliation**: `exec.task.<n>` begun but not ended → re-read the plan; its boxes checked → end it;
   else rerun that task from step 4 with `mt checkpoint begin exec.task.<n> --resume` (the task prompt is
   idempotent on a partially done section).

## Review

Inputs: the range `<review_base>..HEAD` (`review_base` is the commit where the task's work starts: hand it
over as the review's base), the tree under review `<toplevel>`, the main checkout `<main_checkout>` and
the tasks dir `<D>`.

The review phase is skipped in two cases, and then no round runs and no leftovers question is asked; go to The
end of the run (Finalize), and the run ends `review skipped`:

- `review_entry` is null (the profile skips review; Start step 3 recorded the assumption and asked
  nothing): `mt phase review --skipped --note "skipped by profile"`. No question, at every autonomy level.
- the preflight failed and the user chose `noreview` on the preflight question:
  `mt phase review --skipped --note "revmux unavailable"`.

revmux runs as one loop: Before round 1 below reads `<review_entry>` and follows it (Running a companion),
then the profile's `## review` section; this file's rules below win over both. `<D>` is
`revmux_tasks_dir`; the review companion's scripts are in `<review_scripts>`. `<profile>` in this section
is the revmux review profile (`comprehensive`, `final`, …) the copy's Step 3 picks, not the make-task
profile.

### Where revmux runs

- **Every revmux command** (config, `task-state.sh`, `revmux new`, the launch, re-runs) runs as
  `(cd <main_checkout> && revmux … --tasks-dir <D> …)`, so the project profile and the normal config
  layers are the main checkout's. The launch adds `--workdir <toplevel>`. No git in those Bash calls
  (Worktree isolation).
- **The tasks dir `<D>`** is `<main_checkout>/.revmux/tasks` in place, and `<worktree_path>/.revmux/tasks`
  in worktree mode, where the round files can be written; Completion step 2 copies the task's rounds
  into the main checkout's archive.
- Fill the flags slot of revmux's round-preparation brief (Step 2) with `--tasks-dir <D>`, and add this
  line to the brief: "`<D>` is an allowed write location; run every revmux command as
  `(cd <main_checkout> && revmux … --tasks-dir <D>)`". Expand every path in the brief (no `${CLAUDE_SKILL_DIR}`).
- Once per run: `(cd <main_checkout> && revmux config --tasks-dir <D>)` reports the expected profile and
  lenses.

### revmux step overrides

These steps and rules stay here, whatever the review companion's copy says. The `default` profile's
copy already carries make-task's other changes to revmux (`assets/profiles/default/UPDATE.md`
`## Changes`); the two that touch the user's data are repeated here, so a replaced or merged copy cannot
drop them:

- **References**: from the review copy read `<review_entry>`, `references/loop.md` and
  `references/round.md` only; never `references/invocation.md`. The overrides here and the copy's make-task
  paragraphs settle what the other references would.
- **Step 0**: before round 1 run preflight again with the profile round 1 will use:
  `(cd <main_checkout> && bash <review_scripts>/preflight.sh <profile>)`, and, when `<review_confirming>`
  is another profile, with `<review_confirming>` too (it reports a profile `revmux config` does not
  know); failure → Errors row for revmux exit 2. The linked-worktree notice becomes `mt event "<notice>"`.
  The rules check (`references/invocation.md`, "A branch that edits its own review rules") never runs:
  the task's commits never stage `.revmux/` (Harness addendum) and every revmux command runs from the
  main checkout (Where revmux runs), whose `.revmux/` is the user's own; no base checkout is made.
- **Step 0.5**: never create or offer the project profile (`.revmux/profile.md`) and never write a
  round-local `input/profile.md`: either would set the review standard of the user's repository unasked.
  If `revmux config` shows no `paths.profile_fallback`,
  `mt assume "no project profile; generic calibration" --why "no .revmux/profile.md in the main checkout"`;
  otherwise record nothing.
- **Archive housekeeping** never runs: no `revmux stats` check and no cleanup question, whatever the
  copy says about running it after the loop (removing archive tasks deletes the user's review history).
  The final report says it was skipped.
- **Step 2** task id: round 1 hands none (the subagent matches or derives one); store the returned
  `task` with `mt set revmux_task=<task>`. Later rounds hand `revmux_task` verbatim.
- **Step 4**: the launch and the wait are this file's (Each round, steps 2–4).
- **Step 7**: the fixes run in a fixer subagent, never in this session.
- Non-negotiable 2 holds through `mt review wait`: it blocks in one foreground call, it does not poll from
  this session. No Monitor, so the session does not yield during a round.

### Before round 1

1. `mt phase review --activity "Review · preparing round 1"`.
2. `mt revmux exclude --toplevel <toplevel>`: when git does not ignore `.revmux/tasks/` yet, it appends
   that line to the repository's `info/exclude` (local, never committed, shared by worktrees) and prints
   `revmux_exclude=added` (mention it in the final report), else `revmux_exclude=already`.
3. `git -C <toplevel> status --porcelain -- . ':(exclude).revmux'` must print nothing, else
   `mt fail "working dir dirty before review"` and the error question. `.revmux/` stays out of the check: the
   project profile lives there, untracked or edited, and is never committed.
4. `mt head loop_start_sha`, then `mt set revmux_tasks_dir=<D>` with `<D>` as Where revmux runs says
   (`review_base` was set at Exec step 1), then `mt artifact changes`.
5. Read `<review_entry>` and follow it (Running a companion) for a review loop over `<review_base>..HEAD`
   in `<toplevel>`, then the profile's `## review` section, with the overrides above: the `revmux config`
   check, the Step 0.5 check, the preflight with round 1's profile.

### Each round `<n>`

1. Prepare the round with revmux's Step 2 subagent (brief as overridden above; its "Exclusions the user
   has stated" lists every finding an earlier `review-round` gate ruled out, step 8). It returns `task`,
   `run` (`NN-label`) and `round_dir`; a missing `round_dir`, an empty `wrote` or a refusal in `notes`
   blocks the launch (revmux's own check).
2. `mt review start --round <n> --run <run> --round-dir <round_dir>` (prints the report path). The round
   entry is the journal: it holds run, round_dir, report and `head` (the HEAD this round reviews) before
   the launch, and `mt status` lists it.
3. Launch in the background (Bash `run_in_background: true`), these two flags first and in this order so
   `mt review wait` can match the process:
   `(cd <main_checkout> && revmux --task <revmux_task> --run <run> --tasks-dir <D> --workdir <toplevel> --profile <profile> --no-tui > <state_dir>/revmux/round-<n>.json 2> <state_dir>/revmux/round-<n>.log)`.
   Never `2>&1` into the report.
4. Foreground `mt review wait --round <n>` with `timeout: 600000`, repeated while it prints `running`.
   Each call keeps the Review tab live: as the round's `events.jsonl` grows, it folds it into the
   `review` artifact and the round's `live` summary, which the viewer and the dashboard show.
   `done` → go on. `failed` (process gone, report does not parse) → Errors row for exit 2.
5. Read the report: gating is `critical`/`major` in `findings` (loop.md "What gates"); note whether
   `sources.degraded` is non-empty.
6. `mt review result <state_dir>/revmux/round-<n>.json --round <n> [--not-gating <id>=<reason> ...] [--deferred <id>=<reason> ...]`:
   the loop's own gating decision; `mt` computes the verdict (`degraded`, `<k> gating` or `clean`). Scope-ruled findings (the round's `scope.md`/`goal.md` puts them outside
   the change) are `--not-gating`; prose-only majors, which loop.md says do not drive another round but are
   still worth fixing, are `--deferred` and reach the leftovers question. Ids must be ids of `critical` or
   `major` findings in the report and appear in one list only. Deferred findings stay open across later
   rounds (even when a later round does not report them again) until the leftovers fix's confirming round.
   This also rebuilds the `review` artifact, registered at `mt review start`. Record a degraded round too
   (its computed verdict is `degraded`), then go to the Errors row for a degraded round.
7. Append a one-line round summary:
   `printf '%s\n' 'review round <n>: <counts> <verdict>' | bash <exec_scripts>/append-progress.sh <progress_path>`.
8. Stop per loop.md "Stopping", recording the reason: zero gating → `mt set stop_reason=clean`; the code
   gating count not strictly lower and a gating finding repeats → `not-converging`; five rounds →
   `round-cap`. A degraded round or exit 2 is not a verdict: it goes to the Errors row (its `skip` sets
   `stop_reason=skipped`). Otherwise: the `review-round` gate when `<gates>` has it (Gates). When its text
   takes gating findings away from the fixer, record that before the fixer runs, or the next round gates
   on them again: run step 6's call for round `<n>` again (a second call replaces the round's result) with
   the same lists plus, per finding taken away, `--not-gating <id>="gate: <text>"` when the user rules it
   out of the change or `--deferred <id>="gate: <text>"` when the user wants it fixed at the end (the
   leftovers question):
   `mt review result <state_dir>/revmux/round-<n>.json --round <n> --not-gating <id>="gate: <text>" ...`.
   Every later round's Step 2 brief lists each ruled-out one under "Exclusions the user has stated", so it
   is written into that round's `scope.md`; a later round that reports any of them again records it with
   the same flag and reason (after a restart, `<state_dir>/review.md` marks them `not gating: gate: …` and
   `deferred: gate: …`). Its verdict now `clean` (the text took every gating finding away) →
   `mt set stop_reason=clean` and no fixer. With gating findings left: `mt changes take` (The user's
   Changes reviews), `mt checkpoint begin review.fix.<n>`,
   one fixer subagent (description "Fix review round <n>") with the resolved `prompts/fixer.md`
   (placeholders substituted, `FINDINGS_LIST` = the full JSON of the gating findings, as the gate left
   them, plus every open user finding, harness and fixer addenda appended); it verifies, fixes, commits with a pathspec and logs to the
   progress file. `mt checkpoint end review.fix.<n>`, then round `<n+1>`.

**Re-running a round** (degraded, exit 2, crashed): a round name cannot be reused, so open a new round
`<n+1>`: `(cd <main_checkout> && revmux new --task <revmux_task> --run <NN-label> --tasks-dir <D>)` with the
next `NN-label`, then copy the failed round's `input/` files into the round dir it prints, and continue at
step 2 with round `<n+1>`, that run name and round dir (`mt review start` refuses a second name for a
started round). A failed or degraded round does not count toward the five-round cap.

### Reconciling a round

A round started but without a result → `mt review wait --round <n> --deadline 0` (it checks the process
with its own anchored pattern and the report at the round's `report` path, and returns at once):
`done` → step 5; `running` → continue with `mt review wait --round <n>` (step 4); `failed` → re-run the
round as above. Never `pgrep` from this session: the Bash call's own shell carries the pattern.

### The user's Changes reviews

The dashboard's Changes button opens a plannotator review of `<review_base>` against the tree; each
decision the user sends lands in `<state_dir>/changes/reviews/`. `mt changes take` hands over the ones
not taken yet, oldest first, as `{"reviews": [{"file", "decision", "message", "reason", "finished"}]}`, and
records them as taken. Run it before every fixer (Each round step 8, the leftovers fix), before the
leftovers question, and at Completion step 5.

- Each `annotated` review with a non-empty `message` is one user finding:
  `{"id": "user-<file without .json>", "source": "user (plannotator)", "severity": "major", "title": "user annotations (plannotator)", "body": "<message>"}`.
  `approved`, `dismissed` and `ended` reviews are no finding.
- A user finding is open until a fixer gets it in its `FINDINGS_LIST`. `mt` keeps each open one's `file`
  in state `changes_open` (`mt status` prints it; ending a `review.fix.*` checkpoint empties it); its
  text stays in `<state_dir>/changes/reviews/<file>`.
- A clean stop (zero gating findings, or the gate took them all) runs no fixer: open user findings go to
  the leftovers question.
- User findings taken after the leftovers fix, or in a run whose review was skipped, reach no fixer: the
  final report lists them.

## The end of the run

### Leftovers question

After the loop, `mt changes take` (The user's Changes reviews), then, if anything is open, ask one
question (Questions). Its text: the stop reason and what is open — unresolved gating findings, deferred
(prose-only) majors, open user findings, minors, open questions — with their counts and short titles; each
review finding with file:line and its mechanism is in the Review view.

- Gating, deferred or user findings open → options `fix` "Fix the remaining majors (Recommended)" (one fixer
  round and one confirming round) and `leave` "Leave them and finalize" (the run ends `not clean`); typed
  text allowed.
- Only minors or open questions → options `fix` "Fix the listed minors" / `leave` "Leave them"; typed text
  answers open questions or narrows the list.

When `<ask>` lacks `leftovers` (the `autonomous` preset, or the profile's `ask`) there is no question,
whatever is open, gating or deferred findings as well as minors: the answer is `defaults.leftovers` (`fix`
or `leave`), recorded with
`mt assume "leftovers: <defaults.leftovers>" --why "profile <profile_name>: defaults.leftovers, not asked"`.
`fix` then takes the whole list the question would have offered; open questions stay unanswered and go to
the final report. Open user findings always go to the leftovers fix, also with `defaults.leftovers`
`leave`: the fix then gets only them (`mt assume "leftovers: fix the user findings" --why "the user annotated them in Changes"`).

The fix answer runs `mt changes take`, then one fixer subagent between
`mt checkpoint begin review.fix.leftovers` and `mt checkpoint end review.fix.leftovers` (`FINDINGS_LIST` =
the open gating, deferred and user findings, or the listed minors plus the open user findings, narrowed by
the free text) and one confirming round with revmux profile
`<review_confirming>` (its `goal.md` is the merge gate; neither the profile's `## review` section nor the
review companion's copy picks another), recorded with
`mt review result <state_dir>/revmux/round-<n>.json --round <n> --confirming`: that settles the deferred
findings carried from earlier rounds.
Whatever that round reports is final: no further loop; new gating findings or a degraded round make the run
`not clean` (a degraded confirming round: `mt set stop_reason=degraded`).

### Finalize

1. `mt phase finalize --activity "Finalize · rebase and clean up"`. Then, only while `reviewed_sha` is unset
   in `mt status` (a rerun after a compact skips this; `set` refuses a second value):
   `mt head reviewed_sha`. It names the tree the review vouches for,
   so it must be the `head` of the last finished round in `rounds` (the HEAD `mt review start` recorded
   for it). When HEAD is not that `head`, a commit landed after the last round: a leftovers fix whose
   confirming round has not run → run that round first (Recovery), then set it. Any other cause → set it
   anyway; `mt done` then refuses `clean` and names why.
2. **In place only, set the `.revmux/` edits aside first.** The finalizer rebases onto `origin/<default>`
   (onto the local `<default>` with the local-base addendum) and squashes with `git rebase -i`, and `git rebase` refuses to start while a tracked file has unstaged
   changes. In place, `.revmux/` is the only dirt left in the tree, and an edited tracked profile (or a
   staged edit, unstaged at Exec step 1) would fail every rebase. The review is over, so save those edits
   as raw copies and put HEAD's version back for the finalizer, in one Bash call (idempotent: a rerun keeps
   the first save; worktree mode skips this, its tree has no `.revmux/` edits):

   ```bash
   mt revmux aside --state-dir <state_dir> --toplevel <toplevel>
   ```

   The save is a copy of the files, not a git diff, so no user git config reaches it: clean and smudge
   filters, `core.autocrlf`, `text`/`eol` attributes, textconv drivers and diff settings all shape what git
   shows or writes, never the bytes kept. `git checkout-index` writes, into a scratch directory, exactly what
   the checkout would write (same filters, same line endings); every tracked `.revmux/` path whose working
   copy differs from that in bytes, type or executable bit is recorded in `<state_dir>/revmux-tree/list`
   (its whole `git ls-files -s -z` record, NUL-terminated) and copied to `<state_dir>/revmux-tree/files/<path>`
   with its mode, a symlink as a symlink with the same target bytes (a path missing from the tree is
   recorded with no copy). `mt` handles paths, records and symlink targets as raw bytes and never hands
   one to a shell, so a name with a newline or a leading `-`, or a target such as `-f` or one ending in a
   newline, is kept as it is. Each copy is compared byte for byte before the save counts: the copies are
   made in `revmux-tree.new/`, renamed `revmux-tree/` only once all match, and only then are the recorded
   paths removed and checked out again from the index, so each holds HEAD's version whatever git thinks of
   the old one. Untracked files under `.revmux/` stay (they do not block a rebase), and so does the index.
   A rerun keeps the first save: each path edited now must be in its list with the same record and the
   same bytes (or be missing from the tree; the copy holds it), and every path in the list, edited now or
   not, must still have its recorded index record and hold that index version, the saved copy or nothing;
   all are checked before any path is removed, so a listed path dropped from or restaged in the index
   since the save stops as `differs` with its working copy untouched. It prints `revmux_tree=aside` or
   `revmux_tree=none` (nothing to set aside) with exit 0. A non-zero exit → Errors row
   "setting `.revmux/` aside fails": `revmux_tree=differs` (the tree holds `.revmux/` edits other than the
   saved ones), `revmux_tree=unsafe` (an unmerged `.revmux/` entry, or a symlink or non-directory in a
   parent component of a `.revmux/` path in the tree or under `revmux-tree/`: nothing is touched; or a copy
   that does not match its file: the tree is left as it was, and the partial copies move to
   `revmux-tree.unsafe/`, so no later `mt revmux put-back` restores them) or `revmux_tree=failed` (a git or file operation failed; before the
   save is complete the tree is untouched, after it the copies hold the edits).
   Completion step 4, and every stop, puts the edits back.

   Then `mt checkpoint begin finalize`; resolve `prompts/finalizer.md`, append the harness addendum (plus the
   no-origin addendum when `has_origin` is false, plus the local-base addendum when `base_ref` is the local
   `default_branch`), substitute every placeholder; one subagent (description
   "Finalize"); `mt checkpoint end finalize --result <ok|rebase failed|tests failed>` (`ok` also for a
   rebase skipped for lack of `origin`; `mt done` accepts `clean` only after `ok`). With the local-base
   addendum a rebase onto `origin/<default>` never runs: the finalizer replays only the task's commits onto
   the local `<default>` (`git rebase --onto <default> <review_base>`), so no commit before `review_base`
   is rewritten.
3. `mt review verify-final` → prints `unchanged` or `changed` (`changed` sets `review_stale`). It also
   stamps the checked `reviewed_sha`; `clean` needs that stamp. HEAD must hold exactly the reviewed
   content replayed onto its new base (whitespace, binary files and line positions count; a replay that
   conflicts is `changed`). It compares against `base_ref` first when Exec step 1 stored one; a missing
   `origin/<default>` falls back to the local `<default>`; with neither it compares the trees as they are. Neither is an error. Uncommitted changes are `changed`
   too (the finalizer tested a tree HEAD does not hold): anything `git status` lists outside `.revmux/`,
   whose untracked files and set-aside edits are the user's. The user's own paths are still in the stash
   here (or, when nothing was stashed, clean in the tree) until Completion step 4 sets `stash_restored`,
   so a change to one is the task's.
4. A failed rebase or a test failure reported by the finalizer → the final status cannot be `clean`. A
   rebase skipped for lack of `origin` is not a failure.

Reconciliation: `finalize` begun → a rebase in progress (`git status`) → `git rebase --abort`, rerun
finalize from step 2 (`mt revmux aside` first; the rerun keeps the first save) with
`mt checkpoint begin finalize --resume`; a finalize entry already in the progress file → end the
checkpoint with the result it reports; neither → rerun finalize the same way.

### Stats (best-effort)

`mt stats`: it writes `<state_dir>/stats.md` from the run's session logs, its state and git (wall-clock and
the time spent waiting for the user, tokens by phase and by agent, branch changes, review rounds), registers
it as the Stats view and prints one JSON line. No agent runs for it. Tell the user that line in one sentence
(wall-clock, waiting, tokens, agents) and point at the Stats view; do not paste the report. A failure here
is reported and does not block completion.

### Completion

1. Decisions report: `grep -E '^\[(decision|deviation)\]' <progress_path>` → a section "Decisions made
   autonomously / Deviations from the plan", one bullet each (or "none were logged").
2. `bash <exec_scripts>/append-progress.sh <progress_path> "completed"`, then
   `bash <exec_scripts>/move-plan.sh <plan_path>` (best-effort), then `mt refresh`. In worktree mode, when a
   review round ran: `mt revmux archive --task <revmux_task> --from <worktree_path>/.revmux/tasks --to
   <main_checkout>/.revmux/tasks` copies the task's rounds into the main checkout's archive and prints
   `revmux_archive=<dir>` (`<task>.<time>` when an earlier archive holds that name) or `none`
   (best-effort: a failure goes into the final report).
3. **Proof.** A fresh prover walks the approved scenarios on the final HEAD, as their user would. It runs
   for every run that did not stop (`review skipped` and `review stale` runs too); a `fail` is reported,
   not fixed (no fixer loop).
   1. `mt activity "Proof · checking the scenarios"`, then `mt head proof_sha` (HEAD after the plan move).
      When step 2's `move-plan.sh` made a commit, `git -C <toplevel> show --name-only --format= HEAD` must
      list only the plan's old and new paths; any other path makes the result `blocked` at best, and the
      report names it. Then `mt checkpoint begin proof`. `proof_sha` is written once: when `mt head`
      refuses it (set by an earlier attempt, and HEAD moved since), still `mt checkpoint begin proof`, then
      no prover: the result is `blocked` and the report names both commits.
   2. The prompt, from this skill's own `assets/prompts/prover.md` (Resolving step 1's resolve-file and
      fence stripping do not apply, and it gets no addendum: the prompt carries the Worktree isolation shell
      rules itself). Substitute:

      | token | value |
      |---|---|
      | `DESIGN_FILE_PATH` | `<state_dir>/design.md` |
      | `TOPLEVEL` | `<toplevel>` (from `mt status`) |
      | `PROOF_SHA` | `proof_sha` (from `mt status`) |
      | `PROOF_FILE_PATH` | `<state_dir>/proof.md` |
      | `PROOF_DIR` | `<state_dir>/proof` |

      Write the result to `<state_dir>/prompts/prover.md` and check it:
      `grep -nE 'DESIGN_FILE_PATH|TOPLEVEL|PROOF_SHA|PROOF_FILE_PATH|PROOF_DIR' <state_dir>/prompts/prover.md`
      must print nothing. A hit → `mt fail "unsubstituted placeholder in prover.md"` and stop (Errors).
      A `design.md` with no Scenarios section (a run started before this step) → no prover: the result is
      `blocked` ("no scenarios").
   3. Right before the Agent call, the tree's snapshot, only when `<state_dir>/proof-status.before` does
      not exist yet (a rerun compares with the first one):
      `git -C <toplevel> status --porcelain -- . ':(exclude).revmux' > <state_dir>/proof-status.before`.
      Then one Agent: `subagent_type: "general-purpose"`, `mode: "bypassPermissions"`, description
      "Prove scenarios", the prompt file's text as its prompt, nothing else (no plan, no agent reports).
   4. The checks, after it. Read `<state_dir>/proof.md`: its `Commit:` must be `proof_sha`, and every
      scenario of `design.md` must have its `## <k>.` section with a `Status:` of `pass`, `fail`,
      `blocked` or `n/a`; a scenario without one counts `blocked`, and a missing `proof.md` or another
      commit makes the result `blocked` ("no proof"). `git -C <toplevel> rev-parse HEAD` must still print
      `proof_sha`, and the same status command, written to `<state_dir>/proof-status.after`, must equal
      the snapshot (`cmp <state_dir>/proof-status.before <state_dir>/proof-status.after`); otherwise the
      result is `blocked` and the report names what moved.
   5. The result: `fail` when any scenario failed, else `blocked` when any scenario or check above is
      blocked, else `pass` (`n/a` allowed). `mt checkpoint end proof --result <pass|fail|blocked>`, then,
      when `proof.md` exists, `mt artifact proof <state_dir>/proof.md` (the Proof view).
4. In place, once Exec step 1 ran the push recipe, restore in one Bash call, with `<stash_ref>` the
   `stash_ref` sha, or `''` when it is unset (nothing was stashed, but staged deletions may still need
   staging again), and `<run_id>` as in Exec step 1. The recipe applies the sha and never drops a stash
   entry: `git stash drop` takes only a `stash@{n}` position, and another terminal's `git stash push` can
   shift that position between any check and the drop, which would delete that terminal's stash. Nothing
   in git drops an entry by sha.

   ```bash
   s=<stash_ref>
   a=<state_dir>/stash-applied
   h=<state_dir>/stash-partial
   r=refs/make-task/$(printf '%s' "<run_id>" | tr -c 'A-Za-z0-9_-' -)
   snap() { { git -C <toplevel> diff --no-ext-diff --no-textconv --no-color --binary HEAD --
     git -C <toplevel> ls-files -s -z; git -C <toplevel> ls-files -o -z --exclude-standard; } | git hash-object --stdin; }
   if [ -z "$s" ]; then echo "restore=none"
   elif [ "$(cat "$a" 2>/dev/null)" = "$s" ]; then echo "restore=ok"
   elif [ "$(cat "$h" 2>/dev/null)" = "$s" ]; then echo "restore=partial"; exit 0
   elif ! git -C <toplevel> cat-file -e "$s^{commit}" 2>/dev/null; then echo "restore=gone"
   else
     clash=0
     if git -C <toplevel> rev-parse -q --verify "$s^3" > /dev/null; then
       while IFS= read -r -d '' f; do
         d=$f; [ -e <toplevel>/"$f" ] || [ -L <toplevel>/"$f" ] && { printf 'exists: %s\n' "$f"; clash=1; continue; }
         while [ "$d" != "${d%/*}" ]; do d=${d%/*}
           if [ -L <toplevel>/"$d" ] || { [ -e <toplevel>/"$d" ] && [ ! -d <toplevel>/"$d" ]; }; then
             printf 'exists: %s\n' "$d"; clash=1; break; fi
         done
       done < <(git -C <toplevel> ls-tree -r -z --name-only "$s^3")
     fi
     m=$(git -C <toplevel> merge-tree --write-tree --no-messages --name-only --merge-base="$s^1" HEAD "$s" 2>/dev/null)
     [ $? != 1 ] || { printf '%s\n' "$m" | sed '1d; s/^/conflicts: /'; clash=1; }
     if [ "$clash" = 1 ]; then echo "restore=conflict"; exit 0; fi
     staged_only=$(comm -12 <(git -C <toplevel> diff --name-only "$s^1" "$s^2" | sort) \
       <(git -C <toplevel> diff --name-only "$s^2" "$s" | sort))
     pre=$(snap); res=no
     if git -C <toplevel> stash apply -q --index "$s"; then res=ok
     elif [ -z "$staged_only" ] && [ "$(snap)" = "$pre" ] && git -C <toplevel> stash apply -q "$s"; then res=ok; fi
     if [ "$res" = ok ]; then printf '%s\n' "$s" > "$a"; echo "restore=ok"
     elif [ "$(snap)" != "$pre" ]; then printf '%s\n' "$s" > "$h"; echo "restore=partial"; exit 0
     else echo "restore=conflict"; exit 0; fi
   fi
   if [ -n "$s" ]; then
     [ "$(git -C <toplevel> rev-parse -q --verify "$r")" != "$s" ] || git -C <toplevel> update-ref -d "$r" "$s"
     n=$(git -C <toplevel> stash list --format='%gd %H' | S="$s" awk '$2 == ENVIRON["S"] {print $1; exit}')
     echo "entry=${n:-none}"
   fi
   u=<state_dir>/stash-unstaged
   k=<state_dir>/stash-rm-cached
   [ ! -s "$k" ] || while IFS= read -r -d '' f; do
     git -C <toplevel> rm -q --cached --ignore-unmatch -- ":(literal)$f" || echo "restage=failed"
   done < "$k"
   [ ! -s "$u" ] || while IFS= read -r -d '' f; do
     [ -e <toplevel>/"$f" ] || [ -L <toplevel>/"$f" ] ||
       git -C <toplevel> rm -q --cached --ignore-unmatch -- ":(literal)$f" || echo "restage=failed"
   done < "$u"
   ```

   `git stash apply` is not all or nothing: a merge conflict leaves conflict markers and the rest of the
   stash in the tree, and an untracked file that already exists stops it after the tracked changes are in.
   So the recipe checks before it applies anything: every untracked file of the stash (`$s^3`) must be
   missing from the tree, its parent directories real directories or missing (`exists: <path>` names one
   that is not), and a trial merge of the stash onto HEAD (`git merge-tree --write-tree`, base `$s^1`)
   must be clean (`conflicts: <path>` names the paths it conflicts on). Either check failing →
   `restore=conflict` with the tree untouched. A git without `merge-tree --merge-base` skips the trial.
   `--index` puts the staged content back too. When it cannot (the branch changed a file the user had
   staged), a plain `apply` follows only when it loses nothing: `staged_only` (paths whose staged content
   is in neither HEAD nor the working copy) is empty, and the failed `--index` left the tree as it was.
   Otherwise nothing more is applied. The recipe hashes the tree before applying (`snap`: the diff against
   HEAD, the index entries, the untracked files); a failed apply that changed it prints `restore=partial`
   and writes the sha to `<state_dir>/stash-partial`, so a rerun prints `partial` again and never applies
   on top of a half-restored tree. A failed apply that changed nothing prints `restore=conflict`. A
   successful apply writes the sha to `<state_dir>/stash-applied`, so a rerun never applies the same stash
   twice. The sha
   comes from `stash_ref` and the private ref keeps its commit, so the restore does not depend on the
   stash list: an entry another terminal dropped or shifted changes nothing. `restore=gone` means the
   commit itself is missing (its entry and the private ref were deleted outside make-task and git pruned
   it). After `ok` or `gone` the recipe deletes the private ref and prints `entry=`: the position
   `git stash list` showed this run's entry at (`none` once someone dropped it). The loops stage the
   deletions Exec step 1 unstaged again (`restore=none` and `restore=gone` run them too, so a run that
   stashed nothing loses nothing, and a rerun stages what is still unstaged). Each path in
   `stash-rm-cached` leaves the index whatever the tree holds: its file was in the tree when it was
   unstaged, and stays there, untracked. Each other path in `stash-unstaged` leaves it only while it is
   still missing from the working copy (a path the tree has again, because the user put it back, is
   left alone). `restage=failed` is not a stop: the path is tracked again, unstaged, and the final report
   says so.

   Each outcome but `conflict` and `partial` is recorded in `stash_restored`, in the same call that clears `stash_ref`
   so a compact cannot split the two; from then on `mt review verify-final` leaves the restored
   `stash_paths` to the user.
   `restore=none` → `mt set stash_restored=none`. `restore=ok` → `mt set stash_ref= stash_restored=ok`
   (a rerun after a compact then prints `restore=none`). `restore=gone` → the edits cannot come back from
   the stash: `mt event`, `mt set stash_ref= stash_restored=gone`, and the final report says which
   `stash_paths` were not restored. `entry=stash@{n}` → the final report names the entry (message
   `make-task <run_id>`, the sha) and says the edits are already back in the tree, so it is a spare copy
   the user drops by hand once checked (`git stash list`, then `git stash drop` at the position it shows
   then). `restore=conflict` → Errors row "stash restore conflicts"; nothing was applied, the tree is as
   it was, the entry and the private ref stay, and so do the recorded deletions: the final report names
   the sha, the `exists:`/`conflicts:` paths the recipe printed, `stash-unstaged` and `stash-rm-cached`,
   and the command to run once those paths are dealt with (an existing file moved away; a conflicting
   path is left to the merge, which then marks it for the user to resolve):
   `git -C <toplevel> stash apply --index <sha>`. `restore=partial` → the same Errors row, but the tree
   holds part of the stash and may hold conflict markers: the final report says so, names the sha (it
   holds all of the stashed edits: `git -C <toplevel> stash show --include-untracked -p <sha>`), the
   paths `git -C <toplevel> status --porcelain` lists and the unmerged ones `git -C <toplevel> ls-files -u`
   lists, `stash-unstaged` and `stash-rm-cached`, and says not to run `git stash apply` on that tree. The
   user either finishes the restore in place (resolve the unmerged paths, take what is missing from
   `git show <sha>:<path>`, or `git show <sha>^3:<path>` for an untracked file), or puts the listed paths
   back to HEAD (`git -C <toplevel> checkout -f HEAD -- <tracked paths>`, the restored untracked files
   removed) and then runs `git -C <toplevel> stash apply --index <sha>`.

   Then, whatever the stash outcome, put the user's `.revmux/` changes back, in two Bash calls: first the
   working copies Finalize step 2 set aside, then the staged changes Exec step 1 saved. In worktree mode
   there is nothing saved and both print `none`. The working copies:

   ```bash
   mt revmux put-back --state-dir <state_dir> --toplevel <toplevel>
   ```

   It copies the saved files back as they are, with their mode (a symlink with its exact target bytes),
   and compares each byte for byte; a path saved as missing is removed again. It always exits 0. It changes
   all or nothing: first every recorded path must still have the index entry it had at the aside (its whole
   `git ls-files -s -z` record, compared as bytes; the rebase did not bring a new `.revmux/` version),
   and its working copy must be HEAD's version as `git checkout-index` writes it, the saved copy already
   (a rerun after a compact mid-copy), or missing; and no parent component of the path, in the tree or
   under `revmux-tree/files/`, may be a symlink or non-directory. Then the directory is renamed `revmux-tree.restored/`,
   so a rerun prints `none`. `revmux_tree=conflict` (a path fails that check) is not a stop: nothing was
   copied, and the final report names `<state_dir>/revmux-tree/files/` (the user's edits, byte for byte)
   and `<state_dir>/revmux-tree/list` for the user to copy back by hand. `revmux_tree=failed` (a copy
   failed or does not match) is reported the same way and is not a stop either: the saved copies stay.
   Then the staged changes:

   ```bash
   p=<state_dir>/revmux-index.patch
   if [ ! -s "$p" ]; then echo "revmux_index=none"
   elif git -C <toplevel> apply --cached --whitespace=nowarn --no-ignore-whitespace "$p"; then
     mv "$p" "$p.restored" && echo "revmux_index=ok"
   else echo "revmux_index=conflict"; fi
   ```

   `git apply` changes all or nothing. `revmux_index=conflict` (HEAD's `.revmux/` changed under it, for
   example by the rebase) is not a stop: the working copies were never touched, and the final report names
   `<p>` and the command that stages it again, `git -C <toplevel> apply --cached <p>`.
5. `mt changes take`, `mt changes close`, `mt changes take` (closing a live session writes one more
   review). Then `mt done --status "<S>" [--note "<one line>"]` with S:
   - `stopped` — the run stopped on an error question;
   - `review skipped` — the review phase was skipped or the user chose to skip it (`stop_reason=skipped`);
   - `review stale` — `verify-final` printed `changed`;
   - `not clean` — unresolved or deferred findings left, the last round degraded, commits after the last
     round, the finalizer reported a failed rebase or failing tests, or the proof (step 3) ended `fail` or
     `blocked`;
   - `clean` — none of the above.
   `mt done` refuses `clean` (exit 1, message names why) while findings are unresolved or deferred, the
   review is stale, skipped or never ran, no round has a result, the latest round has no result or was
   degraded, `reviewed_sha` is not the `head` of the latest finished round (commits after it were never
   reviewed), `stop_reason` is `skipped`, `verify-final` has not checked `reviewed_sha`, the `finalize`
   checkpoint did not end `ok`, the `proof` checkpoint is missing or did not end `pass`, or an error is
   set; then pick the status the message names. A second `mt done` is harmless.
6. **The profile's `## finalize` section**, only when `<profile_dir>/profile.md` has one and the final
   status is not `stopped`: read it and follow it now. Its inputs are the run's results: the task text,
   `<state_dir>/design.md`, the plan (`plan_path`), the assumptions, decisions and review rounds in
   `mt status`, the final status of step 5, `<state_dir>/stats.md`, `<state_dir>/proof.md` and the
   decisions report of step 1.
   A skill the section names is a companion copy in the profile, `<profile_dir>/companions/<id>/`: read
   its file and follow it as Running a companion says, never through the Skill tool.
   It changes no git state (Precedence: no commit, no push, no edit under `<toplevel>`) and asks the user
   nothing. It is best-effort, like Stats: a failure goes into the final report and changes neither the
   final status nor anything before it. When it leaves an HTML page about the task, register that page:
   `mt artifact wrapup <absolute path of the page>`. The dashboard's Wrapup button, disabled until then,
   opens that file as it is, with its directory as the working directory.
   Without the section no page is written here: when the final status is not `stopped` and the profile
   has `companions/wrapup/SKILL.md`, `mt done` turns the Wrapup button into "Write wrapup", which runs
   `mt --run <state_dir> wrapup` (a background `claude -p` with Sonnet at low effort writes the page from
   the run's files and registers it). A later `/wrapup` in this session runs the same command.
7. Final report: final status, the branch and (worktree mode) `worktree_path`, the base the branch started
   from (`base_ref` from `mt status`, "not recorded" when it is null or unset, and whether Exec step 1's
   `mt branch-base` moved it: the run's "Worktree branch moved" event (in the `events` of
   `<run>/state.json`, `run` from `mt status`; the dashboard shows it); a rerun of `mt branch-base` always prints `moved: false`, so
   never read it from one), which tree was reviewed
   (`reviewed_sha`) and the final HEAD, the dashboard addresses (`dashboard_urls` in `mt status`, when
   non-empty), the `info/exclude` edit if one was made, the archive copy of
   step 2 (worktree mode), the proof below, the stash outcome of
   step 4 (the spare `make-task <run_id>` entry when `entry=` named one), skipped archive housekeeping,
   the changes table below, the stats, the decisions report, the outcome of step 6 (the page's path,
   or what failed), the user findings no fixer got (their messages) and whether step 5's
   `mt changes close` closed a session (`closed`).

   **Proof.** The result of step 3 and each scenario from `proof.md` with its status (with `Expected:` /
   `Got:` for a `fail`, `Missing:` for a `blocked`, `Reason:` for an `n/a`), what moved when a step 3
   check failed, and every frame's path (`<state_dir>/proof/…`). The proof's time comes from the `proof`
   checkpoint (its `at` and `ended` in the `checkpoints` of `<run>/state.json`): Stats ran before it, so
   its table lacks the proof. In agterm (init's `agterm`), show one frame:
   `mt proof show <state_dir>/proof/<frame>.png` with a failed scenario's first frame, else the main
   scenario's; the report lists the other paths. Outside agterm, give the Proof view's address: each
   `dashboard_urls` entry with `viewer-proof.html` in place of `dashboard.html`, or
   `<state_dir>/viewer-proof.html` to open by hand when that list is empty.

   **Changes table: where the lines went.** Run `git -C <toplevel> diff --numstat <base> HEAD`, with
   `<base>` the stored `review_base` while it is still an ancestor of HEAD
   (`git -C <toplevel> merge-base --is-ancestor <review_base> HEAD`), else HEAD's merge-base with
   `base_ref` when it is set, else with `origin/<default_branch>`, else with `<default_branch>`; say which
   base was used when it is not `review_base`. Group the files by purpose, not by directory: the plan, tests, docs, one group for each
   part of the change (a new component, a manager, a hook, a refactor that moved code), and code removed.
   One row per group: the group, its added and removed lines, its main files with their counts. Under the
   table: the totals, and the net lines of code outside tests, docs and the plan. Then one line on the
   largest group and why it is that large (for example a project rule that asks for a manager and a proxy).

## Errors

| condition | mt call | question options | next |
|---|---|---|---|
| not a git repo | none (stop before `mt init`) | — | tell the user make-task needs git |
| profile check fails: Start step 0's `mt profile check` prints `ok: false`, or `mt init` exits 1 on the profile (errors, or a template) | none (no run) | — | stop with the errors and how to fix them: `/make-task --update` (the only fix for an older `schema`), or edit `<profile_dir>/profile.md` and the copies; a profile path that is not one plain shell word: set `MT_CONFIG_HOME` to a path without spaces or shell metacharacters (a `phases` path: rename the file or dir and the path); no `mt init` |
| another `mt profile` command fails at Start step 0 or in `references/profiles.md` | none (no run) | — | stop and report its message; no `mt init`. Except `another make-task command is changing …` (another session held the profile's lock longer than mt waits; nothing changed): run the same command once more first |
| revmux preflight fails at Start, or init's `warnings` name a review `requires` command missing on PATH | `mt assume "no revmux review" --why …` | asked during brainstorm: `noreview` run without review (recommended) / `stop` | review phase `--skipped`, or `mt done --status stopped` |
| plannotator missing (init's `plannotator` is null) | none | — | Changes button disabled |
| task fails after one retry | `mt fail` | `retry` retry the task / `stop` stop and keep the branch | retry → `mt activity` resumes; stop → `mt done --status stopped` |
| working dir dirty before round 1 | `mt fail` | `commit` commit the listed changes and continue / `stop` | commit them with a literal pathspec (`git --literal-pathspecs add -- <path> ...` and the same `commit`; never a path under `.revmux/`), `mt activity`; or stop as above |
| revmux exit 2, `mt review wait` prints `failed`, or degraded round | `mt fail` | `rerun` re-run the round / `skip` skip review and finalize (`review skipped`) / `stop` | rerun → `mt activity`, re-run the round; skip → `mt set stop_reason=skipped`, Finalize; stop as above |
| loop not converging or 5 rounds | `mt set stop_reason=<not-converging or round-cap>` | none here; the leftovers question names it | leftovers question |
| worktree branch: `EnterWorktree` or `git -C <wt> branch -m <name>` fails | `mt fail` | `stop` | `mt done --status stopped`; the report names the worktree and its `worktree-<name>` branch; never `branch -M` |
| in-place branch: `git -C <toplevel> checkout -b <name>` fails | `mt fail` | `stop` | `mt done --status stopped`; it runs before the `.revmux/` save and the stash push, so there is nothing to give back; never fall back to `create-branch.sh <plan>` or `git checkout <name>` |
| stash push fails (`push` and `left` not as in Exec step 1) | `mt fail` | `stop` | `mt done --status stopped`; when `after` is non-empty, the final report names that stash and `refs/make-task/<run_id>` (the edits are in it and may still be in the tree) |
| stash restore conflicts (`restore=conflict` or `restore=partial`) | `mt fail` | `keep` keep the stash and stop (user resolves) | `mt done --status stopped`; the stash entry and the private ref stay; `conflict` left the tree untouched, `partial` left part of the stash in it (Completion step 4 says what the report names) |
| setting `.revmux/` aside fails (Finalize step 2 `mt revmux aside` exits non-zero: `revmux_tree=differs`, `revmux_tree=unsafe` or `revmux_tree=failed`) | `mt fail` | `stop` | `mt done --status stopped`; never `git stash`, `--autostash` or `git checkout -- .revmux` by hand; the stop runs both Completion step 4 `.revmux/` steps (`mt revmux put-back`, then the index recipe), and the final report names `<state_dir>/revmux-tree/`, `<state_dir>/revmux-tree.new/` and `<state_dir>/revmux-tree.unsafe/` when they exist (each holds raw copies of the user's `.revmux/` files under `files/`) |
| unsubstituted placeholder in a prompt | `mt fail` | `stop` | `mt done --status stopped` |
| `agtermctl` fails in `mt init` | init sets `agterm: false` | — | run continues without dashboard |
| a workflow-state `mt` command fails | none | — | give the stash back (below), then stop and report; never continue without the journal |
| a UI-only `mt` failure | none | — | continue |

Error questions are the exception to the Question rule: they show at every autonomy level, during
brainstorm (the preflight question) and after it. A review the profile skips (`review_entry` null) is not
an error and asks no question: Start step 3 records the assumption and the review phase is skipped.
`mt fail "<msg>"` sets the error state and the sidebar status `blocked`; the run stays open, and the next
`mt phase` or `mt activity` clears the error. A row with one option (`stop`, `keep`) asks nothing: the run takes that
option and says why in its report (Questions).

**Every stop gives the stash back**, the error-question stops before `mt done --status stopped` and the
stops on a failing workflow-state `mt` command alike. `stash_restored` already set → the stash is back:
run the recipe with `''`. Otherwise take the sha from `stash_ref` in `mt status`; when `mt status` fails
too, or `stash_ref` is unset after a push ran, take it from the Recovery lookup of this run's stash (the
`stash-applied` marker keeps a stash already applied from being applied again). Run the Completion step 4
restore recipe with it (with `''` when no sha is found, so the staged deletions come back) and report the
outcome as Completion step 4 does (`entry=` included); when it is not `restore=ok` or `restore=none`, the
stop report names the stash sha and the paths in it
(`git -C <toplevel> stash show --include-untracked --name-only <sha>`). The exceptions are
the rows "stash push fails" (the push did not finish: run the recipe with `''`, which only stages the
recorded deletions again; the final report names that stash) and "stash
restore conflicts" (the stash stays for the user). Every stop, these two included, then runs both
Completion step 4 `.revmux/` steps in order (`mt revmux put-back` for the working copies, then the index
recipe), so the `.revmux/` edits set
aside at Finalize step 2 are back in the tree and the user's staged `.revmux/` changes are staged again.
Both print `none` when there is nothing to put back. Every stop also runs `mt changes take`,
`mt changes close`, `mt changes take` (before `mt done --status stopped` when it runs one), and the stop
report lists the open user findings, those takes included.

## Outside agterm

The flow is the same. `mt init` reports `agterm: false`: no dashboard overlay and no sidebar status.
Questions are asked the same way (Questions). Artifacts are still rendered under
`<state_dir>/artifacts/` for opening by hand.

Two other ways to watch a run, inside agterm or not; only the browser's Changes button writes into the
run:
- **Browser.** `mt serve` is one HTTP server per machine over the state root, read only except
  `POST /<run>/changes`. `mt init` starts it
  detached when nothing answers on its port (output in `<state root>/serve.log`) and prints the
  dashboard addresses as `dashboard_urls`; `/` lists every run. It listens on `127.0.0.1` and on the IPv4
  addresses in `<config root>/serve.json`, for example `{"listen": ["10.0.0.2"], "port": 8733}` (all keys
  optional; `"autostart": false` turns the start off). An address that is not up yet (WireGuard off) is
  retried every 30 s. In a browser the dashboard's file buttons open the viewer pages in the same window
  (Wrapup opens in a new one) and each viewer page links back to the dashboard and to all runs. Changes
  starts the run's plannotator session, or reuses the live one, and opens it in a new window (it writes
  `<state_dir>/changes/`; under `file://` there is no Changes button); in agterm it opens the session as a
  page companion of the run's session. The session listens on `127.0.0.1` only, unless `serve.json` lists
  another `listen` address: then plannotator runs in remote mode, on every interface (`0.0.0.0`) with no
  authentication, so anyone who reaches the Mac on its port can read the diff and send annotations that
  become user findings. A Changes request from a listen address to a `127.0.0.1`-only session answers 409. Close, Expand and Agent are agterm-only. The dashboard's "All runs" opens the page of all runs, in a
  browser and in agterm. In a browser the dashboard, viewer and index pages show a theme toggle (auto,
  light, dark) that every open page follows; agterm keeps its own colors and shows no toggle.
- **Terminal.** `mt --run <state_dir> watch` draws the run as text in a terminal pane and redraws it when
  it changes (Ctrl+C stops it); `mt --run <state_dir> watch --once` prints one frame, and `--progress`
  adds the progress log's last lines. In Rex (outside
  agterm) `mt init` opens it in a floating panel along the top of the window (a block split beside the
  agent when the panel fails) and closes the block an earlier run opened from the same block.

Outside agterm the run pointer is `current-default`, which two concurrent make-task runs share (accepted).
Pass `--run <state_dir>` before the command on every `mt` call after init (`mt --run <state_dir> refresh`)
so a second run cannot redirect this one; `mt status` prints `run` for recovery. `mt profile` takes no
`--run`: it reads the profile, never a run.
