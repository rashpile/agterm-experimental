# make-task pages in a browser: navigation, light/dark theme, mt watch as a Rex floating panel

## Overview
- Fixes three findings from the "runs button" run (iPad Safari, Split View and the home-screen web app):
  1. the dashboard opens viewer pages with `target="_blank"` and the viewer has no link back, so in a
     browser (and in a home-screen web app with no browser UI at all) there is no way back to the dashboard;
  2. outside agterm all four pages fall back to the gruvbox palette, with no light/dark choice, and the
     palette block is repeated in each page;
  3. in Rex, `mt init` opens `mt watch` with `rex split`, halving the agent's pane.
- Result: every page reaches every other in the same window; one neutral palette in light and dark with an
  auto/light/dark toggle shared by all pages over `mt serve`; agterm looks and behaves as before; `mt watch`
  opens in a floating Rex layer along the top of the window, falling back to the split.
- Design: `/Users/me/.local/state/make-task/agterm-experimental-dashboard-browser-findings-navigation-th-20261208-1458/design.md`.

## Context (from discovery)
- Pages: `skills/make-task/assets/dashboard.html` (copied into the run dir), `assets/viewer.html` (written as
  `viewer-<tab>.html` by `write_viewer_pages`), `assets/index.html` (copied to the state root),
  `assets/doc.html` (filled by `render_artifact` into `<run>/artifacts/<id>.html`).
- Each page repeats `.page { --bg: var(--agterm-background, #1d2021); … }` and
  `body { background: var(--agterm-background, #1d2021); color: … }`.
- Dashboard browser links: `openLink` (~line 356) and `fileButton` (~line 369) use `target="_blank"`;
  `fileHref` gives `viewer-<id>.html` or Wrapup's URL. "All runs" already exists in every mode.
- `scripts/mt`: `cmd_init` copies the pages (~line 1090–1110), `SERVE_TYPES` (~line 4981) lacks `.css` and
  `.png`, `open_rex_watch` (~line 5688) runs `rex split -b <anchor> --focus=false --json --label make-task --
  <python> <mt> --run <run> watch`, `rex_new_block` already reads `block_ids`.
- Tests: `skills/make-task/tests/` — `test_agterm.py` (dashboard in node, `run_page`), `test_viewer.py`
  (`run_viewer`), `test_index.py` (`run_index_page`), `test_serve.py`, `test_watch.py` (`fake_rex`).
  Rules for editing and testing: `skills/make-task/CLAUDE.md`.
- Test command: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`

## Development Approach
- **testing approach**: Regular (code first, then tests in the same task)
- complete each task fully before moving to the next; small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
- **CRITICAL: all tests must pass before starting next task**
- **CRITICAL: update this plan file when scope changes during implementation**
- agterm mode keeps its markup and behaviour; runs started before this change keep working with their
  copied pages (no theme files)

## Testing Strategy
- unit tests in pytest; page scripts in node with the existing stub DOM helpers (they skip without `node`)
- no e2e suite in this project

## Progress Tracking
- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix, blockers with ⚠️ prefix

## Solution Overview
- **Theme**: new `assets/theme.css` holds the neutral palette as `--mt-*` variables (light default; dark under
  `@media (prefers-color-scheme: dark)` for `:root:not([data-theme="light"])`, and under
  `:root[data-theme="dark"]`) and, on `body`, the mapping every page uses:
  `--bg: var(--agterm-background, var(--mt-bg))`, `--fg`, `--run` (`--agterm-color-4`), `--ok` (2),
  `--warn` (3), `--bad` (1), `--you` (5), the derived `--dim`/`--faint`/`--wash` (same `color-mix` as today),
  `--mono`, and `background: var(--bg); color: var(--fg)`. `color-scheme` follows `data-theme` only when it
  is set. In agterm the injected `--agterm-*` win, so agterm is unchanged.
  New `assets/theme.js` (sync in `<head>`): reads `localStorage["mt-theme"]` (`auto`|`light`|`dark`; every
  access in try/catch), sets/removes `data-theme` on `<html>`, follows the `storage` event, and exposes
  `window.mtTheme = { get(), cycle(), button() }` (the setter stays internal, tested through `cycle`).
  `button()` returns the toggle's HTML (`<button type="button" class="theme" data-theme-cycle="1" …>` naming
  the current choice); a page draws it only without `window.agterm` and calls `mtTheme.cycle()` on its click.
  Every apply (load, cycle, `storage` event) also updates the label of each `[data-theme-cycle]` element and
  the `<meta name="theme-color">` content to the applied background, so pages need no re-render and other
  open pages follow at once.
- **Palette**: light bg `#ffffff`, fg `#1f2328`, run `#0969da`, ok `#1a7f37`, warn `#9a6700`, bad `#cf222e`,
  you `#8250df`; dark bg `#16181d`, fg `#e6e8eb`, run `#58a6ff`, ok `#3fb950`, warn `#d29922`, bad `#f85149`,
  you `#bc8cff`.
- **Files on disk**: `mt init` writes `theme.css`, `theme.js` into the run dir and `theme.css`, `theme.js`,
  `icon.png` into the state root (warning-only failures, like the page copies). Pages link them relatively:
  dashboard/viewer and index `theme.css`/`theme.js`; doc pages `../theme.css`/`../theme.js`.
- **Web app**: each page's `<head>` gets `apple-mobile-web-app-capable`, `mobile-web-app-capable`,
  `apple-mobile-web-app-title` = `make-task`, `apple-mobile-web-app-status-bar-style` = `default`,
  `theme-color` (light and dark via `media`), and `<link rel="apple-touch-icon" href="/icon.png">`.
  `assets/icon.png` is a committed 180×180 PNG drawn by a short throwaway script (stdlib `zlib`/`struct`,
  a simple geometric mark, no text).
- **Navigation (browser only)**: dashboard viewer links in the same window (Wrapup keeps `target="_blank"`:
  its page has no way back); viewer header gets "← Dashboard" (`dashboard.html`) and "All runs" (`/` over
  http(s), `../index.html` under `file://`); index rows stay same-window.
- **Rex**: `open_rex_watch` asks `rex whoami --json` for `window_id` (left out on failure), then
  `rex api call -s <anchor> session.new_layer <json>` with `bounds` from a named constant `REX_WATCH_BOUNDS`
  next to `REX_TIMEOUT`, `[0.03, 0.0, 0.94, 0.24]` (a strip along the top of the window: the place the user
  already floated a make-task watch block to by hand, clear of the agent's prompt at the bottom), `focus: false`,
  `layout: {"block": {"flavor": "com.superlogical.terminal.shell", "label": "make-task", "options":
  {"command": [<python>, <mt>, "--run", <run>, "watch"]}}}` (plus `window_id` when known). The block id is
  `rex_new_block(out, anchor)`. A failing call or no block id → a `rex:` warning naming why, then today's
  `rex split` call unchanged. Both failing → two `rex:` warnings (the float's, then the split's existing one). The earlier watch block is still closed with `rex block close <id>` first.

## What Goes Where
- Implementation Steps: code, tests and docs in this repository
- Post-Completion: checks on the iPad and in Rex by hand

## Implementation Steps

### Task 1: Shared theme assets and their install

**Files:**
- Create: `skills/make-task/assets/theme.css`
- Create: `skills/make-task/assets/theme.js`
- Create: `skills/make-task/assets/icon.png`
- Modify: `skills/make-task/scripts/mt`
- Create: `skills/make-task/tests/test_theme.py`
- Modify: `skills/make-task/tests/test_serve.py`

- [x] write `assets/theme.css` with the `--mt-*` palette (light, dark by media query, dark by attribute, light by attribute) and the `body` mapping described in Solution Overview; no declared `--agterm-*`
- [x] write `assets/theme.js`: stored choice read/applied before paint, `storage` event, `window.mtTheme` with `get`/`set`/`cycle`/`button`, every storage access in try/catch, no `fetch(`
- [x] draw and commit `assets/icon.png` (180×180 PNG) with a throwaway script outside the repo
- [x] `mt init`: write `theme.css`, `theme.js` into the run dir and `theme.css`, `theme.js`, `icon.png` into the state root, failures as init warnings; add `.css` (`text/css; charset=utf-8`) and `.png` (`image/png`) to `SERVE_TYPES`
- [x] write tests (`test_theme.py`, skipped without `node` like `test_agterm.py`): theme.js in node with a stub `document.documentElement` (setAttribute/removeAttribute), `document.querySelectorAll`, a theme-color meta, `localStorage` and `window.addEventListener` (default auto, stored light/dark applied, cycle order auto→light→dark→auto and persisted, throwing storage keeps auto and does not throw, `storage` event re-applies and relabels `[data-theme-cycle]`, theme-color follows, `button()` names the current choice); theme.css has the four blocks and no `--agterm-` declaration
- [x] write tests: `assets/icon.png` is a valid PNG (signature, IHDR 180×180)
- [x] write tests: `mt init` writes the theme files into the run dir and the root, `icon.png` into the root; a failed write only warns; `mt serve` serves `.css` and `.png` with exactly the `SERVE_TYPES` values
- [x] run tests - must pass before task 2

### Task 2: The four pages use the shared theme and carry web-app metadata

**Files:**
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/assets/viewer.html`
- Modify: `skills/make-task/assets/index.html`
- Modify: `skills/make-task/assets/doc.html`
- Modify: `skills/make-task/tests/test_agterm.py`
- Modify: `skills/make-task/tests/test_viewer.py`
- Modify: `skills/make-task/tests/test_index.py`
- Modify: `skills/make-task/tests/test_artifacts.py`
- Modify: `skills/make-task/tests/test_theme.py`

- [x] remove each page's own palette block (`--bg … --mono`) and the `body` colour fallbacks; link `theme.css` and load `theme.js` in `<head>` (doc.html via `../`); update each page's header comment ("Colors come …"; doc.html's "No scripts: the page is static" becomes "only the theme script")
- [x] add the web-app `<meta>` tags and `apple-touch-icon` link to all four pages
- [x] dashboard and viewer: draw `mtTheme.button()` in the header only without `window.agterm` and only when `window.mtTheme` exists; a `[data-theme-cycle]` click in the existing click delegation calls `mtTheme.cycle()`; style the button like the existing header controls
- [x] index: it has no header or click listener: draw the toggle beside the `<h1>` (also in the "Loading runs…"/no-index state, so it is there before `index.js` loads) and add an `app` click listener for `[data-theme-cycle]`
- [x] rewrite the existing static checks that this task contradicts: `test_agterm.py` (~648–653), `test_viewer.py` (~56–96) and `test_artifacts.py` (~157) — the "reads `var(--agterm-background`/`-foreground`" assertions move to `theme.css`; "no `<script src>`" becomes "no `src=` other than exactly the local `theme.js` (`../theme.js` in doc pages)"; the doc page allows only the theme script; "no declared `--agterm-*`" and "no `fetch(`" stay for every page and for theme.css/theme.js
- [x] write tests: every page links the theme files with the right relative path, declares none of the palette (`--mt-` definitions and the gruvbox hex values gone), and has the web-app tags; a run's `artifacts/<id>.html` links `../theme.css`
- [x] extend `run_page`, `run_viewer` and `run_index_page` so they can also evaluate `assets/theme.js` first (stub `document.documentElement`, `localStorage`, `window.addEventListener`); then write tests: the toggle is drawn in a browser and absent in agterm (dashboard, viewer, index); a click cycles the choice; without theme.js the pages render with no toggle and no error; agterm markup otherwise unchanged
- [x] run tests - must pass before task 3

### Task 3: Browser navigation in the same window

**Files:**
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/assets/viewer.html`
- Modify: `skills/make-task/tests/test_agterm.py`
- Modify: `skills/make-task/tests/test_viewer.py`
- Modify: `skills/make-task/tests/test_index.py`

- [ ] dashboard browser mode: viewer links from `fileButton` and `openLink` (file buttons, plan link, "Open live review") without `target`; Wrapup keeps `target="_blank"`; update the header comment
- [ ] viewer browser mode: a nav line in the header with "← Dashboard" (`dashboard.html`) and "All runs" (`/` over http(s), `../index.html` under `file://`, left out under `file://` while `state_dir` is empty, as the dashboard does); nothing new in agterm; update the header comment
- [ ] write tests: dashboard viewer links carry no `target`, Wrapup carries `_blank`; agterm buttons unchanged
- [ ] write tests: viewer nav links over http and under file, absent in agterm; index rows carry no `target`
- [ ] run tests - must pass before task 4

### Task 4: mt watch in a floating Rex layer

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_watch.py`

- [ ] `open_rex_watch`: `rex whoami --json` for `window_id`, then `rex api call -s <anchor> session.new_layer <json>` as in Solution Overview; on failure or no block id a `rex:` warning naming why, then the existing `rex split` call; the earlier block close and the state/file writes unchanged
- [ ] extend the fake `rex` in `test_watch.py` to answer `whoami` and `api call … session.new_layer` (canned JSON) with a separate failure switch per subcommand; narrow today's `FAKE_REX_EXIT` to `block close` so `test_a_failed_close_of_the_earlier_block_still_opens_the_new_one` fails only the close; the split-path tests (`test_a_failing_rex_split_warns_and_init_succeeds`, `test_split_output_without_a_new_block_id_warns`, `test_the_anchor_id_listed_first_is_never_recorded`) fail new_layer first and expect both `rex:` warnings
- [ ] write tests: init in Rex calls `whoami`, then `api call -s ANCHOR session.new_layer` with the expected JSON (bounds, `focus` false, flavor, label, command, `window_id`); records `block_ids[0]` in state and the rex-watch file; no split
- [ ] write tests: new_layer failing or returning no block id falls back to `split` with a warning; whoami failing leaves `window_id` out; the earlier-block close tests still hold (update their expected calls)
- [ ] run tests - must pass before task 5

### Task 5: Docs and acceptance checks

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/SKILL.md`
- Modify: `skills/make-task/CLAUDE.md`
- Modify: `skills/make-task/README.md`

- [ ] `mt` module docstring: the Rex paragraph (floating layer, split fallback), the serve types, the theme files and icon `mt init` writes, doc pages now carry the theme script
- [ ] `SKILL.md`: Start step 2 (~line 281, "in Rex, init opens `mt watch` in a block beside the agent") and "Outside agterm": `mt watch` opens in a floating panel along the top of the window (split as fallback); the browser dashboard's buttons open the viewer in the same window; the theme toggle in a browser
- [ ] `skills/make-task/CLAUDE.md` page notes: the shared `theme.css`/`theme.js` (pages never declare the palette), the static-check rule now allowing only the local theme script, browser navigation rules, the web-app tags
- [ ] `README.md`: the Rex block (~line 13) and the state-root file list (~line 32: `theme.css`, `theme.js`, `icon.png`)
- [ ] verify every requirement in Overview is implemented (navigation, theme, toggle, agterm unchanged, Rex float with fallback, web-app tags)
- [ ] verify edge cases: storage throwing, theme.js missing (old copies), old runs without theme files, Rex without `new_layer`
- [ ] run full test suite: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`
- [ ] confirm new code paths are covered by tests

## Post-Completion
*Informational only*

**Manual verification**:
- iPad Safari and the home-screen web app over `mt serve`: dashboard → Design → "← Dashboard" → "All runs" →
  a run's dashboard, all in the same window; the toggle cycles and holds across pages; the icon and the
  title `make-task` on the home screen
- agterm: dashboard and viewer look as before, no toggle
- Rex: `mt init` opens `mt watch` in a floating panel along the top of the window, not covering the agent's
  prompt on the iPad; the next init closes it
