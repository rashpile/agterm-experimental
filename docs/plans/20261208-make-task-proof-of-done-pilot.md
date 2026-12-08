# make-task: proof of done pilot (scenarios + screenshots)

## Overview
- A make-task run describes its result as 2–3 scenarios in the user's words, the user approves them in
  brainstorm (one question), and at the end of the run a fresh prover agent walks them on the final HEAD,
  writes `<state_dir>/proof.md` with statuses and up to two screenshots per scenario, and the run's final
  status and report follow the result.
- Solves: "done" today means tests pass and checkboxes are ticked; nothing runs the product, and the report
  hands manual checks to the user.
- Integration: SKILL.md (Brainstorm, Completion, Recovery, Errors, final report), `scripts/mt` (Proof view,
  `proof_sha`, `mt done`'s clean rule, `mt proof show`), the pages (`dashboard.html`, `viewer.html`,
  `doc.html`), a new prompt `assets/prompts/prover.md`. No profile template edit, no `PROFILE_SCHEMA` bump.
- Design: `<state_dir>/design.md` of this run (copied into the progress context); source design:
  `docs/superpowers/specs/2026-12-07-make-task-proof-of-done-design.md`, its section "Ревью Codex
  (2026-12-08) и версия для пилота" wins over the earlier sections.

## Context (from discovery)
- `skills/make-task/SKILL.md` (1339 lines): Brainstorm steps 1–5, Question rule, Gates, Completion steps 1–6,
  Recovery, Errors.
- `skills/make-task/scripts/mt` (7300 lines): `ARTIFACT_IDS` (line ~501), `VIEWER_TABS` (~505), `SET_KEYS` /
  `HEAD_KEYS` (~472–490), `clean_blockers` / `cmd_done` (~1705–1790), `render_markdown` (~1931),
  `render_artifact` (~2161), `cmd_artifact` (~2380), `SERVE_TYPES` (~5895, `.png` present), `agtermctl()`
  (~904), viewer pages written per tab in `mt init` (~1103).
- `skills/make-task/assets/dashboard.html` (menu `TABS`/`VIEWER` ~line 328), `assets/viewer.html` (`TABS`
  ~line 280, per-tab views ~709), `assets/doc.html`.
- Tests: `skills/make-task/tests/` (`test_artifacts.py`, `test_viewer.py`, `test_agterm.py`, `test_serve.py`,
  `test_state.py`, `test_skill_md.py`, `test_checkpoint.py`, `conftest.py`).
- Rules for editing: `skills/make-task/CLAUDE.md` (pages, payloads, escaping, static checks, old runs keep
  working, text naming `mt` stays in SKILL.md).
- agterm shows an image with `agtermctl session overlay open --image FILE --target <session>`.

## Development Approach
- **testing approach**: Regular (code first, then tests in the same task)
- complete each task fully before moving to the next; small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
- **CRITICAL: all tests must pass before starting next task** - no exceptions
- **CRITICAL: update this plan file when scope changes during implementation**
- test command: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`
- maintain backward compatibility: a run started before this change (no `viewer-proof.html`, no `proof`
  checkpoint in progress) keeps working with `mt`

## Testing Strategy
- **unit tests**: pytest per task; page scripts through the node harnesses in `test_viewer.py` /
  `test_agterm.py` (skip without node)
- **e2e**: none in the project beyond the node page harnesses and the `MtServe` thread tests

## Progress Tracking
- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix
- document issues/blockers with ⚠️ prefix

## Solution Overview
- **Scenario question** (SKILL.md Brainstorm): a class-3 brainstorm question titled `Scenarios`, 2–3 numbered
  examples (starting point, action, what is seen), Approve / Revise with edits by number; placed at the end of
  Brainstorm step 2 (before the preflight and worktree questions); folded into the `design` gate when
  `<gates>` has it; `mt assume` per scenario under `autonomous`; written by the orchestrator from the task text
  when brainstorm is skipped. `design.md` starts with **Scenarios** and **Proof recipe**.
- **Proof step** (SKILL.md Completion, new step 3 after the plan move, before the stash restore): `mt head
  proof_sha`, `mt checkpoint begin proof`, one fresh prover Agent with `assets/prompts/prover.md`, then the
  orchestrator checks `proof.md` (commit = `proof_sha`, every scenario has a status, HEAD unchanged, tree
  clean), `mt checkpoint end proof --result pass|fail|blocked`, `mt artifact proof <state_dir>/proof.md`.
- **Outcome**: `mt done` refuses `clean` unless the `proof` checkpoint ended `pass`; `fail`/`blocked` → `not
  clean`; the final report lists the scenarios with statuses and frame paths; in agterm `mt proof show` opens
  one frame (the other paths are listed); outside agterm the report gives the Proof view's address.
- **Proof view**: `proof` in `ARTIFACT_IDS` and `VIEWER_TABS`; menu `Dashboard | Design | Plan | Progress log
  | Review | Stats | Proof | Changes | Wrapup`; markdown images kept only for relative paths under `proof/`.

## Technical Details
- `proof.md` shape (written by the prover):
  ```
  # Proof
  Commit: <sha> · Checked: <ISO time>

  ## 1. <scenario text>
  Status: pass | fail | blocked | n/a
  Command: `<command>`
  Observed: <what was seen>
  Expected: … / Got: …        (fail only)
  Missing: …                  (blocked only)
  Reason: …                   (n/a only)

  ![1 after](proof/s1-after.png)
  ```
- Frames: `<state_dir>/proof/s<k>.png` or `s<k>-before.png` / `s<k>-after.png`, at most two per scenario.
- Image filter in `render_markdown`, for every artifact (it also stops remote images in design and plan):
  keep `<img>` only when `src` starts with `proof/`, has no scheme, no leading `/`, no `..` segment and none
  of `%`, `?`, `#`, `\` (a `%2e%2e` would resolve as `..`); otherwise render the alt text. The payload (read
  by the viewer in the run dir) keeps `proof/…`; only the static doc page under `artifacts/` gets `../proof/…`
  (a prefix applied when the doc page html is built, the payload html untouched).
- `proof_sha`: a new `HEAD_KEYS`/`SET_KEYS` entry (not write-once: a recovery rerun after a new HEAD may set
  it again).
- `clean_blockers`: add "the proof checkpoint did not end pass (<state>, result <r>)" when the `proof`
  checkpoint is missing or did not end `pass`.
- `mt proof show <png>`: UI command, one frame (a session has one overlay slot): in agterm runs `agtermctl
  session overlay open --image <abs png> --target <session>`; outside agterm, on a refusal (an overlay
  already open) or a missing file prints a `mt: warning:` and exits 0; never fails the run. The report names
  every other frame's path.
- `mt artifact proof` writes a missing `viewer-proof.html` (a run started before this change), as
  `render_artifact` already writes missing theme files.

## What Goes Where
- **Implementation Steps**: `scripts/mt`, the pages, `assets/prompts/prover.md`, SKILL.md, README, tests.
- **Post-Completion**: the first real pilot runs (3–5 tasks) and their measurement.

## Implementation Steps

### Task 1: Proof view in mt and the pages

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/assets/viewer.html`
- Modify: `skills/make-task/assets/doc.html`
- Modify: `skills/make-task/tests/test_artifacts.py`, `skills/make-task/tests/test_viewer.py`,
  `skills/make-task/tests/test_agterm.py`, `skills/make-task/tests/test_serve.py` (as needed)

- [x] add `proof` to `ARTIFACT_IDS`, `DOCUMENT_IDS` (else no `artifacts/proof.js` is written),
      `ARTIFACT_LABELS` and `VIEWER_TABS` (after `stats`) and to the module docstring's payload shapes; `mt init`
      writes `viewer-proof.html`; `mt artifact proof <md>` registers and renders it like the other doc
      artifacts and writes a missing `viewer-proof.html` for an older run
- [x] add the Proof button to the dashboard menu (`FILES` and `VIEWER` lists in `dashboard.html`, between
      Stats and Changes) and to the viewer's `TABS` and `RENDER` (`proof: docView`); disabled until
      registered, as the others
- [x] filter images in `render_markdown` for every artifact as Technical Details says (kept: `proof/…` with no
      scheme, `/` start, `..`, `%`, `?`, `#`, `\`; else the alt text); the doc page under `artifacts/` gets
      `../proof/…` while the payload keeps `proof/…`; add `height: auto` next to the existing
      `.doc img { max-width: 100% }` in `viewer.html` and `doc.html`
- [x] make sure `mt serve` serves `<run>/proof/*.png` (it serves run-dir files; add a test)
- [x] write tests (`test_artifacts.py`, `test_viewer.py` incl. its `VIEWER_TABS` tuple assertion,
      `test_agterm.py`, `test_serve.py`): artifact id accepted, payload html keeps `proof/s1.png` and drops
      `../x.png`, `proof/%2e%2e/x.png`, `https://…` and `/etc/x.png`; the doc page has `../proof/s1.png`;
      viewer renders the Proof tab with the `<img>`; dashboard shows Proof in agterm and in a browser,
      disabled before registration; `mt artifact proof` on a run without `viewer-proof.html` writes it; `mt
      serve` returns the png with `image/png`; the static page checks still pass
- [x] run tests - must pass before next task

### Task 2: proof_sha, the clean rule and `mt proof show`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_scenarios.py` (its `finalize_ok` helper), `skills/make-task/tests/test_agterm.py`
  (its `mt done --status clean` calls), `skills/make-task/tests/test_state.py` (as needed)

- [x] add `proof_sha` to `HEAD_KEYS` and `SET_KEYS` (not write-once) and to `mt status`'s values
- [x] `clean_blockers`: refuse `clean` when the `proof` checkpoint is missing or did not end `pass`, naming its
      state and result; `mt done --status "not clean"` stays allowed
- [x] add `mt proof show <png>` (argparse help, docstring), one frame: in agterm one `agtermctl session
      overlay open --image <abs png> --target <session>`; outside agterm, on an agtermctl refusal (an overlay
      already open) or a missing file only `mt: warning:` and exit 0
- [x] update every existing test that builds a `clean` run to end a `proof` checkpoint with `pass` (extend
      `finalize_ok` in `test_scenarios.py`; the `mt done --status clean` calls in `test_agterm.py`)
- [x] write tests: `mt done --status clean` refused without the checkpoint, with `fail`, with `blocked`, with a
      begun checkpoint, accepted with `pass`; `mt head proof_sha` sets it and a second call replaces it;
      `mt proof show` calls the fake agtermctl with `--image` in agterm, warns outside it, when the fake
      refuses the overlay, and on a missing file
- [x] run tests - must pass before next task

### Task 3: The prover prompt

**Files:**
- Create: `skills/make-task/assets/prompts/prover.md`
- Create or modify: a test in `skills/make-task/tests/` (e.g. `test_skill_md.py` or a new `test_prover.py`)

- [x] write `assets/prompts/prover.md` as a plain prompt (no wrapper fence) with placeholders
      `DESIGN_FILE_PATH`, `TOPLEVEL`, `PROOF_SHA`, `PROOF_FILE_PATH`, `PROOF_DIR`: it walks each scenario of the
      design's Scenarios section as its user would, following the Proof recipe; project check mechanisms
      first, then a real run of the built version at `PROOF_SHA` (CLI, local server + headless browser,
      agtermctl for agterm)
- [x] status definitions: `pass`; `fail` only for an observed mismatch with Expected / Got and a reproduction;
      `blocked` when it could not check (no safe way, missing environment, screen or permission needed) with
      the missing condition; `n/a` only for a surface outside the task, with the reason and what covers it; no
      result = `blocked`
- [x] safety and environment: nothing irreversible or sent outside, no real user data (disposable copies under
      `PROOF_DIR/tmp`), own free ports and a check that the answering server is the one it started, a timeout
      on every command, no git state change (no commit, stash, checkout, reset, push), no edit in `TOPLEVEL`,
      no questions; every started PID appended to `PROOF_DIR/pids`, earlier attempt's PIDs stopped first, all
      stopped and `PROOF_DIR/tmp` removed at the end
- [x] screenshots: only where a scenario has a visible UI, at most two per scenario named `s<k>.png` or
      `s<k>-before.png`/`s<k>-after.png` in `PROOF_DIR`, cropped to the relevant part, at the width checked,
      demo data only; CLI/API scenarios get an output excerpt; `proof.md` in the shape of Technical Details,
      images linked as `proof/<file>`, plus the conditions under which a fix takes effect when they matter;
      the examples in the prompt are generic (no device or project named)
- [x] write a test: the file exists, every placeholder above appears, every token matching
      `\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|\bTOPLEVEL\b` is one of the five, and it names no `mt` command (the
      orchestrator owns those)
- [x] run tests - must pass before next task

### Task 4: SKILL.md — scenario question, proof step, outcome

**Files:**
- Modify: `skills/make-task/SKILL.md`
- Modify: `skills/make-task/references/profiles.md` (its "SKILL.md Completion step 5" references → step 6)
- Modify: `skills/make-task/scripts/mt` (the comment naming "the Completion step 3 restore outcome", ~line 494)
- Modify: `skills/make-task/tests/test_skill_md.py`, `skills/make-task/tests/test_scenarios.py` (docstring)

- [x] Question rule / Questions: the `Scenarios` question listed among the questions the run asks; Brainstorm
      step 2 ends with it (2–3 numbered examples in the user's words: starting point, action, what is seen;
      concrete data; "nothing changes for you" for a refactor; no example without action and observation; an
      open point written as the proposed behavior; any example in SKILL.md generic, naming no device or
      project); options "Approve (Recommended)" / "Revise", typed text = edits by number; re-asked only when a
      revision changed the behavior; recorded with `mt decide "Scenarios" "<answer>"`; folded first into the
      `design` gate when `<gates>` has it (under `interactive` the scenarios are not one of the validated
      design sections, so they are asked once, in the gate); `mt assume "scenario <k>: <text>" --why
      "autonomous: not asked"` per scenario under `autonomous` without the design gate; the skipped-brainstorm
      path writes 1–3 scenarios from the task text into the minimal `design.md` under the same rule
- [x] Brainstorm step 5: `design.md` starts with **Scenarios** (as approved) and **Proof recipe** (internal:
      per scenario how to check, safety, an `n/a` decided in advance with reason, or "recipe: find during
      proof"; never an invented command)
- [x] Completion: new step 3 "Proof" between the plan move and the stash restore (later steps renumbered;
      every "Completion step N" reference updated in SKILL.md, `references/profiles.md`, the `scripts/mt`
      comment and the `test_scenarios.py` docstring): `mt activity`, `mt head proof_sha` (check a
      `move-plan.sh` commit touched only the plan), `mt checkpoint begin proof`, a snapshot of `git status
      --porcelain -- . ':(exclude).revmux'` taken right before the Agent call, the prover prompt built from
      `assets/prompts/prover.md` (its own substitution table for `DESIGN_FILE_PATH`, `TOPLEVEL`, `PROOF_SHA`,
      `PROOF_FILE_PATH`, `PROOF_DIR`, written to `<state_dir>/prompts/prover.md`; Resolving step 1's
      resolve-file and fence stripping do not apply; a grep over those five tokens, a hit → `mt fail
      "unsubstituted placeholder in prover.md"` and stop), one Agent (`general-purpose`, `bypassPermissions`,
      description "Prove scenarios", no addendum), then the checks (commit = `proof_sha`, every scenario has a
      status, HEAD still `proof_sha`, the status output equal to the snapshot; otherwise `blocked` naming what
      moved), result `fail` > `blocked` > `pass`, `mt checkpoint end proof --result <r>`, `mt artifact proof
      <state_dir>/proof.md`; runs for every run not stopped; no fixer loop
- [x] Recovery: `proof` begun → reuse a full `proof.md` for `proof_sha` = HEAD (end the checkpoint with its
      result), else rerun with `--resume`; the "ended, and nothing after it" table: `finalize` ended with
      `verified_sha` = `reviewed_sha` → Finalize step 4, Stats, then Completion through the proof step when no
      `proof` checkpoint exists; `proof` ended and `final_status` unset → the stash restore step (new step 4),
      never a second proof; the `revmux-tree` line's step number follows the renumbering
- [x] outcome and report: the old Completion step 4 status list gets `fail`/`blocked` proof → `not clean`;
      `mt done`'s refusal list names the proof rule; final report: the scenarios with statuses and frame
      paths, the proof's time from the `proof` checkpoint (Stats ran before it), `mt proof show` with one frame
      in agterm (a failed scenario's first, else the main one), the Proof view's address (`viewer-proof.html`
      in place of `dashboard.html` in `dashboard_urls`) outside agterm
- [x] update `test_skill_md.py`: the scenario question's place (before the preflight and worktree questions),
      its options and autonomy rules, the Completion order (finalizer → verify-final → Stats → plan move →
      proof → stash restore → `mt done`), the proof step's snapshot comparison, the prover grep naming all
      five tokens, the Recovery rows, `prover.md` named; the numbered anchors that move (`"3. In place, once
      Exec step 1"`, "both Completion step 3 `.revmux/` steps", `"4. \`mt changes take\`"`, `"5. **The
      profile's"`, `"6. Final report:"`, "Completion steps 5 and 6", and the profiles.md assertion on
      "SKILL.md Completion step 5" → step 6)
- [x] run tests - must pass before next task

### Task 5: Docs and acceptance

**Files:**
- Modify: `skills/make-task/README.md`
- Modify: `docs/superpowers/specs/2026-12-07-make-task-proof-of-done-design.md` (status line only)

- [x] README: the scenario question, the proof step, `proof.md` and the Proof view in the menu
- [x] design doc status line: the pilot is implemented on this branch (one line)
- [x] verify every item of the Overview and the design's scenarios 1–3 is implemented (SKILL.md text for 1,
      Proof view for 2, outcome and report for 3)
- [x] ➕ `assets/prompts/prover.md`: blank lines between the `proof.md` field lines (the Proof view ran
      `Status:`/`Command:`/`Observed:` together into one paragraph, seen in the headless screenshot), with a
      `test_prover.py` test that renders the shape
- [x] build a temp run with the tests' helpers or a small script, register a `proof.md` with a `proof/s1.png`,
      and open `viewer-proof.html` under `file://` and through `mt serve` on a free port to see the frame
      render (headless browser screenshot); stop the server afterwards; with no headless browser available,
      log it as a `[deviation]` and check the served html and png instead
- [x] run the full test suite: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`

## Post-Completion
*Items requiring manual intervention or external systems - no checkboxes, informational only*

- Pilot on 3–5 real tasks: how many scenarios the user changed at the question, how many `fail` the prover
  found, the proof's time and setup cost, how many `blocked`, defects beyond review.
