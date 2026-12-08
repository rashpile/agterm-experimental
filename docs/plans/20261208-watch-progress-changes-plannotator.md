# mt watch without the progress tail, Changes through plannotator

## Overview
- `mt watch` frames show only the course of the run (phases, exec task count with the current task, review
  rounds); the progress-log tail moves behind a `--progress` flag (finding 4).
- The dashboard's Changes button starts or reuses a `plannotator review` session of the run's diff
  (`review_base` against the run's tree) and opens it: in a browser over `mt serve` in a new window (works
  from the iPad on the LAN address), in agterm as a page companion. revdiff is no longer used (finding 5).
- The user's plannotator decision is written into the run dir; the orchestrator takes it at fixed points and
  hands annotations to the fixer as user findings. The run closes a live session before `mt done`, and a
  session whose tree disappears is ended and recorded, so a removed worktree never leaves a broken session.
- Design: `<state_dir>/design.md` of run `agterm-experimental-mt-watch-changes-plannotator-20261208-1616`.

## Context (from discovery)
- `skills/make-task/scripts/mt` (single-file Python CLI, ~6100 lines): `watch_frame`/`watch_render`/`cmd_watch`
  (~5540-5690), `set_changes`/`changes_early` (~2091), `ServeHandler`/`MtServe` (~5130-5470, GET/HEAD only,
  `__getattr__` refusal for other methods, `cross_site`, Host check 421), `ensure_server`/`serve_launch`
  (detached spawn with `start_new_session=True`), `VIEWER_TABS` comment (~415), argparse setup near the end,
  module docstring (Dashboard, Serve, Watch paragraphs).
- `skills/make-task/assets/dashboard.html`: `FILES`, `openable`, `openArgs`, `fileButton`, `render()` (Changes
  left out without `window.agterm`, comment at ~421 "revdiff runs in a terminal"), click handler opening
  `session.overlay.open` with the artifact's command.
- `skills/make-task/SKILL.md`: Start step 2 (init output list names `revdiff`), Review "Each round" step 8,
  Leftovers question, Completion, Errors table (`revdiff` row), "Outside agterm" ("neither writes anything into
  the run").
- `skills/make-task/README.md`, `skills/make-task/CLAUDE.md` (page rules: no `fetch(`, static checks).
- Tests: `tests/test_watch.py`, `tests/test_serve.py` (`test_refuses_methods_other_than_get_and_head` sends
  `POST /<run>/state.js` without Origin and expects 405), `tests/test_agterm.py` (dashboard in node),
  `tests/test_artifacts.py`, `tests/test_state.py`, `tests/test_viewer.py`, `tests/test_skill_md.py`,
  `tests/conftest.py` (autouse isolation: fake agtermctl and stub revmux first on PATH, the user's PATH kept
  after them, no AGTERM_*/REX_*, `MT_SERVE_AUTOSTART=0`).
- plannotator 0.29.6 at `~/.local/bin/plannotator`: `plannotator review DIR --base REF --no-git-remote-check
  --json --title T`; env `PLANNOTATOR_REMOTE=1` (listen on all addresses), `PLANNOTATOR_BROWSER=none`,
  `PLANNOTATOR_PORT=<port>` (honoured in remote mode, verified 2026-12-08: `*:19555`); on Approve/Close/
  annotations prints one JSON record `{"decision": "approved"|"annotated"|"dismissed", "message": str}` on
  stdout and exits.
- agterm command overlays run with the app's GUI PATH (no `~/.local/bin`, no `/opt/homebrew/bin`) and close
  when the command exits; `AGTERM_SESSION_ID` names the session the overlay runs in.
- A session whose cwd (the worktree) is removed fails every request (`posix_spawn 'git' ENOENT`) and later
  closes without annotations (author, 2026-12-08).

## Development Approach
- **testing approach**: Regular (code first, then tests in the same task)
- complete each task fully before moving to the next; small focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
- **CRITICAL: all tests must pass before starting next task**
- **CRITICAL: update this plan file when scope changes during implementation**
- test command: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`
- follow `skills/make-task/CLAUDE.md`: tests never reach the live terminal, never start a long-lived process
  (a test that spawns the supervisor kills its whole process group, `os.killpg(pid, SIGKILL)`, in a
  finalizer), pages keep no `fetch(` and no `src=` other than the local theme.js
- a run started before this change keeps its copied dashboard: `mt` must keep working for it (an old
  dashboard runs the Changes artifact's `command` in an overlay; the new command must work there too); a state
  without the new keys (`changes_taken`, `plannotator`) must work

## Testing Strategy
- unit tests with pytest; dashboard behaviour through `run_page` in node (`test_agterm.py`)
- the autouse fixture puts a stub `plannotator` first on PATH that exits 1 with "real plannotator reached
  from a test" on stderr, so no test can start the user's real plannotator
- a `fake_plannotator` fixture overrides it with a Python script that listens on
  `127.0.0.1:$PLANNOTATOR_PORT`, records its argv/env/cwd, prints a decision JSON taken from a control file
  when that file appears (exit 0), or exits silently on SIGTERM
- supervisor timing cases (tree poll, kill wait, close wait) run `supervise` in a thread with the constants
  monkeypatched small, or pass the timings as hidden arguments; no test waits on the production timings
- no e2e suite in this project

## Solution Overview
- One function `changes_ensure(run)` starts or reuses the run's session; callers: `mt serve`'s new
  `POST /<run>/changes` (browser: form POST, answered `303` to `http://<request host>:<port>/`) and
  `mt changes open --agterm` (agterm: run as the Changes artifact's command overlay; opens the URL as a page
  companion via agtermctl, then exits).
- A detached `mt changes supervise` owns plannotator: writes `session.json`, waits, writes the decision to
  `reviews/<time>.json`, ends plannotator when the tree disappears, removes `session.json`.
- `mt changes take` hands new decisions to the orchestrator (recorded in state `changes_taken`);
  `mt changes close` ends a live session before `mt done`.
- `mt serve` and the supervisor never write `state.json`.

## Technical Details
- Files under `<run>/changes/`: `session.json` `{"pid", "port", "started", "base", "toplevel"}` (pid =
  plannotator's); `lock` (flock held by `changes_ensure`); `closing` (the plannotator pid `close` is ending);
  `reviews/<YYYYMMDDTHHMMSS.ffffffZ>.json` `{"decision", "message", "reason"?, "started", "finished", "base",
  "head"}`; `plannotator.log` (stderr of plannotator and supervisor lines, appended).
- Decisions: plannotator's `approved` / `annotated` / `dismissed`, plus mt's own `ended` with `reason`
  `"closed by the run"` or `"worktree removed"` (message empty).
- plannotator binary: `set_changes` (runs in the agent's shell, full PATH) stores `shutil.which("plannotator")`
  in state key `plannotator`; `changes_ensure` and the supervisor use the stored absolute path when it is an
  executable file, else `shutil.which("plannotator")`. Needed because the agterm overlay has the GUI PATH.
- Constants: `CHANGES_START_WAIT = 10.0` s, `CHANGES_TREE_POLL = 2.0` s, `CHANGES_KILL_WAIT = 3.0` s,
  `CHANGES_CLOSE_WAIT = 5.0` s, POST body cap 64 KiB.
- Port: bind `("0.0.0.0", 0)`, read the port, close; pass as `PLANNOTATOR_PORT`. Readiness: TCP connect to
  `127.0.0.1:<port>` succeeds and `session.json` exists.
- Session liveness: `session.json` pid alive (`os.kill(pid, 0)`) and the port answers → live. Pid alive but
  port silent → end that process first (SIGTERM, only when it is still a plannotator process: `ps -o command=`
  runs a file named plannotator; `comm` names the interpreter of a script install, such as the test fake),
  then start a new one. Dead pid → stale, removed under the lock.
- `is_plannotator(pid)`: one helper used by `close` and the liveness check.
- Supervisor spawn: same interpreter and mt path as `serve_launch`, `start_new_session=True`, stdin
  `/dev/null`, stdout/stderr appended to `plannotator.log`, `cwd=<run>/changes` (never the tree, which may
  vanish). plannotator itself runs with cwd `<toplevel>`.
- plannotator env: `PLANNOTATOR_REMOTE=1`, `PLANNOTATOR_BROWSER=none`, `PLANNOTATOR_PORT=<port>`; argv
  `<plannotator> review <toplevel> --base <review_base> --no-git-remote-check --json --title "make-task: <title>"`.
- `closing` marker lifecycle: `close` writes the pid it signals; the supervisor writes the `ended`/`closed by
  the run` record only when the marker names its own plannotator pid, then deletes the marker;
  `changes_ensure` deletes a marker naming no live session before it starts one.
- `changes_ensure` errors (`MtError`): `review_base` or `toplevel` unset ("no changes yet"), toplevel
  directory missing ("the run's tree is gone"), plannotator not found ("plannotator is not installed"), start
  timeout or early exit (message names `plannotator.log`).
- `open --agterm`: target = `AGTERM_SESSION_ID` from the environment (the session the overlay runs in, so a
  `#all-runs` dashboard opens the page beside the index, never on another session), else state
  `agterm_session`; `agtermctl session overlay open --url <url> --companion --js --follow --target <t>`. Each
  click opens one more page companion row (a reused session gets a second row: documented, not deduplicated).
  On any failure it prints the message to stderr and, when stdin is a tty, waits for Enter ("press Enter to
  close"), so the command overlay shows the error before it closes; exit 1.
- POST route order: Host (421); path shape `/<x>/changes` (anything else → 405 `Allow: GET, HEAD`, so the
  existing 405 test keeps passing without an Origin); Origin present with netloc == Host (403);
  `Sec-Fetch-Site` when present == `same-origin` (403; the GET navigate exemption does not apply); `<x>` a
  direct child dir of the root holding `state.json`, no dot segments (404); body read up to the cap and
  discarded (larger → 413). Success 303 `Location: http://<Host without port>:<port>/`; `MtError` 409
  text/plain.

## What Goes Where
- **Implementation Steps**: code, tests and docs in `skills/make-task/`
- **Post-Completion**: manual check on the iPad and in agterm

## Implementation Steps

### Task 1: `mt watch` shows the progress tail only with `--progress`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_watch.py`

- [x] add `--progress` to the `watch` subparser; `watch_render(run, urls, progress=False)` passes
      `progress_tail(...)` only when set, `[]` otherwise; `cmd_watch` passes `args.progress` (also with `--once`)
- [x] update the module docstring's "Watch:" paragraph (the tail only with `--progress`); the Rex launch stays
      without the flag
- [x] write tests: default frame (`--once`) has no "Progress" block but keeps phases, the `✓ n/m · Task k · …`
      row and review rounds; `--once --progress` shows the tail
- [x] update existing watch tests that expected the tail by default
- [x] run tests - must pass before next task

### Task 2: Changes session lifecycle: `changes_ensure` and `mt changes supervise`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/conftest.py`
- Create: `skills/make-task/tests/test_changes.py`

- [x] conftest: the autouse fixture puts a failing stub `plannotator` first on PATH; add a `fake_plannotator`
      fixture (script described in Testing Strategy) and a finalizer helper that `killpg`s every spawned
      supervisor group
- [x] add the `<run>/changes/` path helpers, `is_plannotator(pid)`, the plannotator-binary lookup (stored state
      key, then `shutil.which`), session read with the liveness rules, and `changes_ensure(run) -> {"port",
      "pid", "reused"}` per Technical Details (flock, stale marker cleanup, free port, detached supervisor spawn
      through one small function tests can replace, readiness wait)
- [x] add `mt changes supervise --port P` (internal): runs plannotator (binary, env, argv, cwd above), writes
      `session.json` with plannotator's pid, polls the tree every `CHANGES_TREE_POLL` s and ends plannotator
      (SIGTERM, SIGKILL after `CHANGES_KILL_WAIT`) with an `ended`/`worktree removed` record when the tree is
      gone, writes a valid stdout JSON record to `reviews/<time>.json` atomically with `head` (`git -C <toplevel>
      rev-parse HEAD`, null when the tree is gone), writes `ended`/`closed by the run` per the marker rule, logs
      other endings without a record, and removes `session.json` when it still names its pid
- [x] write tests: ensure starts one session and a second call reuses it (`reused: true`, same port);
      concurrent ensures start one; a dead pid in `session.json` starts a new session; a live pid with a silent
      port is ended before a new start; the stored binary path is used when PATH lacks plannotator
- [x] write tests for errors and endings: missing review_base, missing tree dir and missing plannotator raise
      MtError with the messages above; start timeout names the log; a decision file appears after the fake
      prints a record and `session.json` goes; deleting the tree dir yields `ended`/`worktree removed` and the
      fake is gone; a leftover `closing` marker for another pid does not label a crashed session
- [x] run tests - must pass before next task

### Task 3: `mt changes open`, `close` and `take`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_changes.py`

- [ ] add `mt changes open [--agterm]`: prints `{"url", "port", "pid", "reused"}` (`url` =
      `http://127.0.0.1:<port>/`); with `--agterm` opens it as a page companion per Technical Details (target,
      flags, error shown until Enter on a tty, exit 1)
- [ ] add `mt changes close`: writes the `closing` marker, SIGTERM only when the pid is still a plannotator
      process, waits up to `CHANGES_CLOSE_WAIT` for `session.json` to go, prints `{"closed": bool}`; failures
      only warn (exit 0)
- [ ] add `mt changes take`: unseen `reviews/*.json` oldest first, appends names to state `changes_taken`
      (missing key = empty), one `event` per record ("Changes: user approved" / "Changes: user annotations
      taken" / "Changes: dismissed" / "Changes: session ended (<reason>)"), prints `{"reviews": [...]}` with
      `file`, `decision`, `message`, `reason`, `finished`
- [ ] write tests: `open` JSON; `open --agterm` calls the fake agtermctl with the URL, `--companion` and the
      `AGTERM_SESSION_ID` target (fallback `agterm_session`); a failing `open --agterm` exits 1 with the message
      on stderr
- [ ] write tests: `close` ends a live session with an `ended`/`closed by the run` record and the marker is
      gone; `close` with no session prints `{"closed": false}`; `take` returns each record once (second call
      empty), adds events, and works on a state without `changes_taken`
- [ ] run tests - must pass before next task

### Task 4: `mt serve` answers `POST /<run>/changes`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_serve.py`

- [ ] add `do_POST` to `ServeHandler` with the order and answers in Technical Details, calling `changes_ensure`
      (through a hook tests can replace); every other method still 405 with `Allow: GET, HEAD`; GET/HEAD
      behaviour unchanged
- [ ] update the docstring "Serve:" paragraph (read only except this one route, its checks and answers) and
      `ServeHandler`'s docstring
- [ ] write tests: same-origin POST (Origin = Host, and with `Sec-Fetch-Site: same-origin`) → 303 with
      `Location: http://<host>:<port>/` for both 127.0.0.1 and a listen-address Host; reuse returns the same port
- [ ] write tests for refusals: no Origin, foreign Origin, `Sec-Fetch-Site: cross-site` + `Sec-Fetch-Mode:
      navigate` → 403; bad Host → 421; unknown run / run without state.json / dot segments → 404; POST to
      another path → 405 (with and without Origin); oversize body → 413; `changes_ensure` MtError → 409 with
      the message; keep `test_refuses_methods_other_than_get_and_head` passing (update it only if needed)
- [ ] run tests - must pass before next task

### Task 5: Changes artifact and dashboard button use plannotator

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/tests/test_agterm.py`
- Modify: `skills/make-task/tests/test_artifacts.py`
- Modify: `skills/make-task/tests/test_state.py`
- Modify: `skills/make-task/tests/test_viewer.py` (where it names revdiff)

- [ ] `set_changes`: stores the plannotator path in state `plannotator`; hint `plannotator review <base[:12]>`
      or `plannotator is not installed`; `command` = the shell-quoted `<python> <mt> --run <run> changes open
      --agterm` (None without plannotator); drop revdiff; `cmd_init` output key `revdiff` → `plannotator`;
      update the docstring "Dashboard:" paragraph, the `VIEWER_TABS` comment and the `artifact changes` help text
- [ ] dashboard: in a browser over http(s) Changes is a `<form method="post" action="changes" target="_blank">`
      whose submit button looks like the other file buttons (enabled when the artifact has a `command`, disabled
      with its hint otherwise); under `file://` it is not drawn; in agterm it keeps opening the artifact's
      command overlay; update the header comment and code comments (no revdiff left); no `fetch(` added
- [ ] write tests: browser over http draws the form (method post, action `changes`, target `_blank`), disabled
      without a command; under `file://` no Changes; in agterm a click sends `session.overlay.open` with the
      `changes open --agterm` command; the static checks still pass
- [ ] update tests that named revdiff (`test_artifacts.py`, `test_state.py`, `test_viewer.py`, init output)
- [ ] run tests - must pass before next task

### Task 6: Orchestrator steps and docs; acceptance checks

**Files:**
- Modify: `skills/make-task/SKILL.md`
- Modify: `skills/make-task/README.md`
- Modify: `skills/make-task/CLAUDE.md`
- Modify: `skills/make-task/tests/test_skill_md.py`

- [ ] SKILL.md: `mt changes take` before every fixer (round step 8, leftovers fix) with annotated messages
      added to `FINDINGS_LIST` as user findings (`"source": "user (plannotator)"`, severity major); before the
      leftovers question and on a clean stop, taken annotations count as open items, and they always go to the
      leftovers fixer whatever `defaults.leftovers` says (the user asked for them); Completion before
      `mt done`: `mt changes take`, `mt changes close`, `mt changes take`, untaken annotations and a closed
      session in the final report; every stop runs `mt changes close`; `take` is a workflow-state command,
      `open`/`close` are UI commands; Start step 2's init output list (`plannotator` instead of `revdiff`);
      Errors row `revdiff` → `plannotator missing → Changes button disabled`
- [ ] SKILL.md "Outside agterm": Changes in a browser starts a plannotator session in a new window and writes
      `<run>/changes/` (fix "neither writes anything into the run"); `mt watch --progress`
- [ ] README.md: requirements line (plannotator instead of revdiff), `mt watch --progress`, Changes in a
      browser/agterm, `<run>/changes/` in the run dir listing; CLAUDE.md: the dashboard's one POST form and the
      serve route as the exception to "read only", no `fetch(` still holds
- [ ] write/extend `test_skill_md.py` checks: SKILL.md names `mt changes take` and `mt changes close`, and no
      longer names revdiff for Changes
- [ ] verify every requirement of the Overview is implemented (watch default frame, `--progress`, POST route
      with its refusals, agterm companion, take/close in SKILL.md, tree-removal handling)
- [ ] verify edge cases: stale session, missing tree, missing plannotator, GUI PATH, old run's copied dashboard
      running the new command, old state without the new keys; `grep -rn revdiff skills/make-task --include=*.py
      --include=*.html --include=SKILL.md --include=README.md` shows no Changes-related hit outside the profile
      template
- [ ] run the full test suite: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`

## Post-Completion
*Manual verification*
- iPad, in Safari and from the home-screen web app (`http://10.0.0.2:8733/<run>/dashboard.html`): Changes opens
  the plannotator session in a new Safari window on `10.0.0.2:<port>`; a second tap reuses it; Approve /
  annotations land in `<run>/changes/reviews/`
- agterm: Changes opens the session as a page companion of the run's session; an error flashes visibly
- two runs at once get two ports
