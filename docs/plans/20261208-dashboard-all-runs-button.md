# make-task dashboard: "All runs" in every mode

## Overview
- The run dashboard (`skills/make-task/assets/dashboard.html`) links to the page of all make-task runs
  (`<state root>/index.html`) only in a browser over http(s) (`/`). It gets the same "All runs" entry under
  `file://` and in agterm.
- Design: `~/.local/state/make-task/agterm-experimental-dashboard-all-runs-button-20261208-1346/design.md`.

## Context (from discovery)
- `skills/make-task/assets/dashboard.html`: `render()` builds the header where-line; today
  `allRuns = !agt && overHttp() ? '<span><a class="open" href="/">All runs</a></span>' : ''`.
  Viewer pages open in agterm through `agterm.request('session.overlay.open', { args: openArgs(id, a) })`
  in the delegated `app` click listener; a refusal is kept in `refused[id]` and shown as the tooltip.
- `assets/index.html` is copied by `mt init` to the state root; every run dir sits right under it, so
  `<state_dir>/../index.html` is that page; it re-injects `index.js` from its own directory.
- `skills/make-task/tests/test_agterm.py`: `run_page` (agterm or browser, `protocol`), `browser()`,
  `where_line()`, `test_browser_all_runs_link_only_over_http` (asserts no "All runs" under `file:` and in
  agterm — changes with this task).
- Docs that describe the link: the header comment of `dashboard.html`, the module docstring of
  `skills/make-task/scripts/mt` ("over http(s) adds "All runs", a link to /"), `skills/make-task/SKILL.md`
  "Outside agterm".
- Tests: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`

## Development Approach
- **testing approach**: Regular (code first, then tests)
- complete each task fully before moving to the next
- make small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
- **CRITICAL: all tests must pass before starting next task** - no exceptions
- **CRITICAL: update this plan file when scope changes during implementation**
- run tests after each change
- maintain backward compatibility

## Testing Strategy
- **unit tests**: `test_agterm.py` drives the page's script in node with a stub DOM (`run_page`), in agterm
  and browser modes. No e2e suite.

## Progress Tracking
- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix
- document issues/blockers with ⚠️ prefix

## Solution Overview

| mode | "All runs" |
|---|---|
| browser, http(s) | `<a class="open" href="/">All runs</a>` (unchanged) |
| browser, `file://` | `<span><a class="open" href="../index.html">All runs</a></span>` |
| agterm | `<span><a class="open" data-runs="1">All runs</a></span>`; a click sends `session.overlay.open` with `{html: <root>/index.html, cwd: <root>, javascript: true, sizePercent: 85, follow: true}` |

`<root>` is `state.state_dir` with trailing slashes dropped and its last path component removed
(`runsRoot()`). Under `file://` and in agterm the entry is drawn only when `runsRoot()` is non-empty (one
rule for drawing and clicking); over http(s) always, as now. A refused open keeps agterm's error in
`refused.runs` and shows it as the entry's `title` until its next click, as the file buttons do
(`tipAttr('runs')`). No `navigation` arg.

**A run dashboard opened from the index in agterm.** The index opens as a `--js` session overlay, so a
clicked run row loads `<id>/dashboard.html` in the same web view, with `window.agterm`. That dashboard
must not act on a live session: its X would send `session.split.close` to the run's session (closing the
live run's split when the row is the current run), and Expand/Agent would change focus and split. So the
index's row links carry the hash `#all-runs` (`<id>/dashboard.html#all-runs`), and a dashboard whose
`location.hash` is `#all-runs` draws no X, Expand, Agent and no "All runs" entry in agterm, and its
handlers for them do nothing. Its file buttons stay (agterm refuses them with `overlay already open`, shown
as the tooltip). In a browser the hash changes nothing.

## Technical Details
- A helper `runsRoot()` returns the root (or `''`), and `runsArgs()` returns the overlay args.
- Click: in the `app` listener, before the `[data-open]` branch:
  `e.target.closest('[data-runs]')` → when `window.agterm` and a root: `delete refused.runs`, request,
  on rejection `refused.runs = el.title = String(err.message || err)` and `render()`.
- The `refused` key `runs` never collides with an artifact id (the FILES ids are design, plan, progress,
  review, stats, changes, wrapup).

## What Goes Where
- **Implementation Steps**: dashboard script, tests, docs in this repo.
- **Post-Completion**: a manual check in agterm.

## Implementation Steps

### Task 1: "All runs" entry under file:// and in agterm

**Files:**
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/tests/test_agterm.py`

- [x] in `render()`, draw the entry per mode (http(s) `/`, `file://` `../index.html`, agterm `data-runs` with `tipAttr('runs')`), the last two only when `state_dir` is non-empty
- [x] handle a `[data-runs]` click in the `app` listener: `session.overlay.open` with `{html: <root>/index.html, cwd: <root>, javascript: true, sizePercent: 85, follow: true}`; a refusal goes to `refused.runs` and the tooltip
- [x] update the page's header comment: the entry in each mode and how agterm opens it
- [x] replace `test_browser_all_runs_link_only_over_http` with tests: http(s) still `/`; `file:` links to `../index.html` with no `data-runs`; agterm (with `protocol="http:"` and `"file:"`) draws `data-runs` and no `href`; no entry under `file:` or in agterm when `state_dir` is empty
- [x] test the agterm click: one `session.overlay.open` request with exactly those args (root from `/state/run` and from `/state/run/`), and a click in a browser sends nothing
- [x] test a refused open (`reject="overlay already open"`), as `test_page_refused_open_shows_agterm_error_as_tooltip` does: one open request with the runs args, `titles == ["overlay already open"]`, and the re-rendered where-line holds `data-runs="1" title="overlay already open"`
- [x] run tests - must pass before next task

### Task 2: A run dashboard opened from the index acts on no session

**Files:**
- Modify: `skills/make-task/assets/index.html`
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/tests/test_agterm.py`
- Modify: `skills/make-task/tests/test_index.py` (or wherever the index page's row links are tested)

- [x] `index.html`: each row links to `<id>/dashboard.html#all-runs`; update its header comment
- [x] `dashboard.html`: with `location.hash === '#all-runs'` in agterm draw no X, Expand, Agent and no "All runs", and make `closeDashboard`, `toggleExpand`, `focusAgent` and the runs click no-ops; `pollSession` sends no `tree`; update the header comment
- [x] extend the node harness's options with a `hash` (default `''`) so a test can load the page with `#all-runs`
- [x] test: in agterm with `#all-runs` (state with `dashboard_pane` and `created_split`), clicks on X, Expand, Agent and All runs send no request and none of them is drawn; file buttons are still drawn
- [x] test: in a browser with `#all-runs` the page draws as without the hash; test the index row's href carries `#all-runs` (an existing index-page test or a new one)
- [x] run tests - must pass before next task

### Task 3: Verify acceptance criteria
- [x] verify all requirements from Overview are implemented (http(s), `file://`, agterm)
- [x] verify edge cases: empty `state_dir`, trailing slash, refusal tooltip, a dashboard loaded with `#all-runs`
- [x] run full test suite: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`
- [x] the page's static checks in `test_agterm.py` still hold (no `fetch(`, no declared `--agterm-*`, no external script)

### Task 4: [Final] Update documentation
- [x] `skills/make-task/scripts/mt` module docstring: "All runs" in a browser over http(s) (`/`) and `file://` (`../index.html`), and in agterm (an overlay of the state root's `index.html`)
- [x] `skills/make-task/SKILL.md` "Outside agterm": one clause that the dashboard's "All runs" opens the page of all runs
- [x] update `skills/make-task/CLAUDE.md` only if a new pattern came up
- [x] move this plan to `docs/plans/completed/` (left in place: the harness moves it after all phases)

## Post-Completion
**Manual verification**:
- in agterm, open a run's dashboard, click "All runs": the index opens over the session, a run row loads
  that run's dashboard in the overlay without X, Expand and Agent (open the current run too), the strip's close button closes it; with a viewer page open the
  click shows `overlay already open` as the tooltip.
- open `dashboard.html` from a `file://` URL: "All runs" opens the index beside the run dirs.
