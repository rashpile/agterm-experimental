# make-task — notes for editing this skill

Commands below run from the repository root (`agterm-experimental`).

## Bundled paths

`SKILL.md` and `references/*.md` name bundled files by paths relative to the skill directory and say so in a
resolution line ("Paths below are relative to this skill's directory …"). Keep that line near the first
bundled path. Do not use `${CLAUDE_SKILL_DIR}` or a hardcoded `~/.claude/skills/make-task/…` path in them:
the skill is used through a `~/.claude/skills/make-task` symlink, where `${CLAUDE_SKILL_DIR}` expands to
nothing.

## Tests

Run: `uv run --with pytest --with pytest-xdist --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q -n auto`

The suite runs in parallel (`-n auto`), so a test never shares a path, a port or a process with another:
state under `tmp_path`, a free port per server, its own fakes on `PATH`. To debug one test, drop `-n auto`.

What gets a test. The suite was cut on 2026-12-12 from 1002 test functions to the ones below; keep it there:
- A test names the failure it guards. It is worth writing when that failure would lose or corrupt the user's
  work (git state, the stash, recorded commits, `.revmux`, a profile's files), open a hole (`mt serve`'s checks,
  escaping), break what `SKILL.md`, a reference or the template relies on in `mt`, or change what a person or
  the orchestrator sees a command or a page do.
- No test for exact markup, CSS, element order, prose wording, argparse's own behaviour, a test fake, or that a
  removed feature stays removed.
- One test per behaviour: before adding one, look for the test that already reaches the branch. A parametrize
  list holds the cases that reach different branches, not every value.
- Compare the keys that matter, not a whole dict, string or key set, unless the exact set is the contract (a
  command's JSON that `SKILL.md` reads, a record in `UPDATE.md`).
- A test that waits polls with a long deadline and returns when the condition holds. It never passes or fails
  by how fast the machine is. A file another process polls for is written under another name and renamed.

Tests often run inside agterm, so they must never reach the live terminal. An autouse fixture in
`tests/conftest.py` removes every `AGTERM_*` variable, puts a fake `agtermctl` (`tests/fake_agtermctl.py`)
first on `PATH` and redirects state to `tmp_path`. The fake logs its argv and returns canned replies per
subcommand; it can also sleep or fail. A test that needs agterm sets the variables itself.

The same goes for the server and Rex. The fixture sets `MT_SERVE_AUTOSTART=0` (so `mt init` never starts
`mt serve`) and removes `TERM_PROGRAM` and every `REX_*` variable (so init never calls `rex`). A server test
runs `MtServe` in a thread on `127.0.0.1` with a free port and stops it before it ends; a Rex test puts a fake
`rex` on `PATH` and sets `TERM_PROGRAM=rex` and `REX_BLOCK` itself. No test starts a long-lived process or
opens a real pane. A stub `plannotator` that fails is first on `PATH`; a Changes test uses the
`fake_plannotator` fixture and kills the process group of every supervisor it spawns.

`mt stats` never reads the real session logs in a test: the fixture points `MT_CLAUDE_PROJECTS` under
`tmp_path`. `mt profile tools` never reaches GitHub in a test: the fixture points `MT_RELEASES_API` at a `file://` dir under
`tmp_path`, where a test writes `repos/<owner>/<repo>/releases/latest`.

`metrics.json` is the run's numbers as data (`run_metrics`). When its shape or the meaning of a number changes,
bump `METRICS_SCHEMA`, so `mt analytics` computes every run again while its logs exist.
Tokens are weighed and priced per model from `MODEL_PRICES` in `scripts/mt`: when a price changes or a new model
appears in the logs (the page's footer lists the models without a price), add it there and bump the schema.

The same fixture isolates profiles: `MT_CONFIG_HOME` points under `tmp_path` (`XDG_CONFIG_HOME` is dropped),
`MT.PROFILE_TEMPLATES` too, and a stub `revmux` is on `PATH`. `mt init` requires `--profile-dir`: use conftest's
`init()`/`init_args()`, which pass `isolate.profile_dir` (a stub profile outside `MT_CONFIG_HOME`), and the
`profile_factory` fixture for a profile under `MT_CONFIG_HOME`. A test that needs the shipped template sets
`MT.PROFILE_TEMPLATES = MT.ASSETS / "profiles"` and only reads it; copy it under `tmp_path` before changing it.

The pages' scripts run in node with a stub DOM: `test_viewer.py` for `assets/viewer.html` (`run_viewer`, its
steps listed in its docstring: inject a `state.js` or `artifacts/<id>.js` text, click, scroll, fail a script
load, set the clock, fire the timers, snapshot) and `test_agterm.py` for `assets/dashboard.html` (`run_page`,
clicks and a `reject` message that makes every `agterm.request` fail). Both skip when `node` is missing.
Build state and payloads with `MT.state_js`, `MT.script_json` and `MT.render_markdown`, so a test sees what
`mt` writes. A fixture taken from a real run (`tests/fixtures/progress.txt`, `events-round.jsonl`) is trimmed
and has its home paths scrubbed.

## The dashboard, the viewer and their data

- Pages: `assets/dashboard.html` (`mt init` copies it into the run dir), `assets/viewer.html` (`mt init`
  writes it as `viewer-<tab>.html`, one per tab, differing only in `<body data-tab>`; the dashboard's file
  buttons open them), `assets/doc.html` (the static page `render_artifact` fills for each artifact) and
  `assets/index.html` (the page of all runs; `mt init` copies it into the state root, it re-injects
  `index.js`, `window.mtIndex(<json>)`, which `save()` writes).
- `assets/analytics.html` is the page of the runs' numbers, in the state root beside `index.html` (`mt init` and
  `mt serve` write it with the theme files; the index links it as "Analytics"). It injects `analytics.js`
  (`window.mtAnalytics(<json>)`) once and never polls: the numbers change once a run. Its charts are SVG the
  script writes, a mark's `data-tip` its tooltip. The chart series are `--s1`..`--s7` of `theme.css`, a fixed
  order checked for colour-blind readers on both backgrounds: add no series colour in the page, and keep
  `--ok`, `--warn` and `--bad` for states (severity), never for a series.
- `dashboard.html` runs in agterm and in a plain browser (`mt serve` or `file://`), told apart by
  `window.agterm`. Without it, file buttons are links and the agterm-only buttons are left out; a browser-only
  change leaves agterm's markup and behaviour as they were (`test_agterm.py` covers both). A dashboard loaded with
  `#all-runs` (a row of the index, opened in agterm by "All runs") acts on no session: a new control that
  calls `session.*` or changes focus is left out and does nothing in that mode. Only dashboards copied
  since that mode honor the hash: `mt init` marks them with the state's `all_runs_hash`, and in agterm the
  index opens nothing for a run without it.
- Browser navigation stays in one window (a home-screen web app has no browser UI to go back with). The
  tabs row is the run's menu on both pages: "Dashboard" first (on the dashboard its current tab, in the
  viewer a link to `dashboard.html`), then the viewer's tabs; the dashboard adds Changes and Wrapup after
  them. "← All runs" (`/` over http(s), `../index.html` under `file://`) is a page button, not in the
  menu: with the theme toggle it forms the `.ctl` group at the right end of the `.where` line. The
  dashboard opens viewer pages with no `target`, and Wrapup too over http(s): `mt serve` puts
  "← Dashboard" and "← All runs" (buttons) into the HTML pages of the `/<run>/wrapup/` route
  (`wrapup_way_back`; the file stays as it is). Only Wrapup under `file://` and the dashboard's
  "Open review ↗" link get `target="_blank"`; index rows carry no `target`. In agterm only the dashboard's
  "← All runs" button of this is drawn (it opens the index in an overlay).
- Changes in a browser: the form posts in the same window and `mt serve` sends it back to the dashboard
  (`?to=dashboard`); while `<run>/changes.js` names a live session, the form gives way to "Open review ↗", a
  link to plannotator's origin with `target="_blank"`. An iPadOS home-screen web app keeps that link inside
  itself too; iOS's `x-safari-` prefix would hand it to Safari, but it takes https only and plannotator serves
  http. A refused POST is an HTML page with a way back.
- Colors come from the shared `assets/theme.css` and `assets/theme.js` (`mt init` writes them into the run
  dir and the state root, plus `icon.png` into the root). A page never declares the palette: it links
  `theme.css` and loads `theme.js` in `<head>` (doc pages through `../`) and uses `--bg`, `--fg`, `--run`,
  `--ok`, `--warn`, `--bad`, `--you`, `--dim`, `--faint`, `--wash` and `--mono`. In agterm the injected
  `--agterm-*` win; in a browser `theme.css`'s `--mt-*` palette applies. The auto/light/dark toggle
  (`mtTheme.button()`, clicks on `[data-theme-cycle]` call `mtTheme.cycle()`) is drawn only without
  `window.agterm` and only when `window.mtTheme` exists, so a page without `theme.js` (an old run's copy)
  still renders.
- Every page's `<head>` carries the web-app tags: `apple-mobile-web-app-capable`, `mobile-web-app-capable`,
  `apple-mobile-web-app-title` (`make-task`), `apple-mobile-web-app-status-bar-style`, `theme-color` for
  light and dark, and `<link rel="apple-touch-icon" href="/icon.png">`.
- A javascript page cannot `fetch()` a `file://` URL, so `mt` writes its data as scripts the pages re-inject
  every 1.5 s: `state.js` (`window.mtState(<json>)`) and `artifacts/<id>.js` (`window.mtArtifact("<id>", {...})`).
  `artifact_payload` is the one builder per artifact id and `write_artifact_data` the one writer (new
  `updated` only when the rest changed). `render_changed` and `review start`/`wait`/`result` all go through
  them, so a later call never replaces a payload with another shape. The payload shapes are in `mt`'s
  docstring.
- The review data is rebuilt each time from the state's round entries, each finished round's report and
  each round's `events.jsonl` folded by `fold_events`. Finding bodies and fixes never go into `state.json`.
- The static checks in `test_viewer.py`, `test_agterm.py`, `test_index.py`, `test_artifacts.py` and
  `test_theme.py` hold for every page and for `theme.css`/`theme.js`: no declared `--agterm-*` variable
  (agterm injects them; the pages only read them), no `fetch(`, and no `src=` other than the local
  `theme.js` (`../theme.js` in doc pages, whose only script it is).
- The pages write nothing, with two exceptions: over http(s) the dashboard's Changes button is a
  `<form method="post" action="changes?to=dashboard">` and a finished run's "Write wrapup" button a
  `<form method="post" action="wrapup">`, and `mt serve`'s `POST /<run>/changes` and `POST /<run>/wrapup` are
  the only routes outside its read-only GET/HEAD (`/<run>/changes.js` is a GET it computes, read only). Both
  POSTs pass the same Host, same-origin, run and body checks. Keep these the only ones; no page sends a request
  from script (no `fetch(`).
- `mt wrapup` runs a headless `claude -p` (sonnet, effort low) in the background. Tests put a fake `claude` on
  the run's `agent_path` and never reach the real one.
- Every string from the state or a payload is escaped; only renderer output (the `html` fields, markdown-it
  with raw HTML off) goes in as HTML.
- Expanded items, scroll positions, the Progress filter and the picked review round live in the page's
  script, keyed by id, never read back from the DOM, so a re-render keeps them. Handle clicks, not
  `toggle` (it does not bubble).
- A run started before a change keeps its copied dashboard and may lack newer files (`viewer-<tab>.html`, `theme.css`, `theme.js`):
  `mt` must keep working for it.

## Profiles and the default template

A user's profile lives in `~/.config/make-task/profiles/<name>/` (`MT_CONFIG_HOME` or `XDG_CONFIG_HOME` move
it). The shipped template is `skills/make-task/assets/profiles/default`. Its `profile.md` says
`template: true`, so its copies keep the raw `${CLAUDE_PLUGIN_ROOT}`-style tokens: `mt profile install-default`
rewrites them per user profile and `mt init` refuses the template. Maintain it with the same `mt profile`
commands plus `--dir <template>` (`import`, `outdated`, `fetch`, `accept`, `check`), not by copying plugin files in.
make-task's own edits to the copies are listed in the template's `UPDATE.md` under `## Changes`, one line per
edit; the tests check that it names exactly the files where `companions/<id>` differs from `upstream/<id>`.
Setup, the `--update` flow and the template steps are in `references/profiles.md`.

Rules for the template that the tests enforce or that keep it working:
- Example: `uv run -q --script skills/make-task/scripts/mt profile check --dir skills/make-task/assets/profiles/default`; the same form for `outdated`, `fetch <id>`, `accept <id> --expect <tree>` and `import`.
- Never edit `upstream/`: it is the merge base. Edit `companions/<id>/` only.
- Each make-task edit to a copy gets a `## Changes` line and a `TEMPLATE_EDITS` row in `tests/test_profile.py`.
- A copy never names an `mt` command (`test_template_companions_name_no_mt_command`). Text that names an `mt` command, a git state change or a run-state key stays in `SKILL.md`, and so do rules that protect the user's data (the revmux project-profile and archive-housekeeping rules): a user's replaced or merged copy may lack them.
- A rule that changes what a phase does with git for this run (the finalizer's fetch, rebase base and squash range) goes into a SKILL.md addendum appended to that subagent's prompt (No-origin, Local-base), not into the template's copy: every profile gets it without `--update` or a `PROFILE_SCHEMA` bump. Write an addendum without step numbers, so a project override of the copy with other numbering still fits.
- revmux non-negotiables 1, 3, 4, 5 and 6 in the copy stay byte-identical to upstream's (`test_template_revmux_copy_keeps_the_safety_non_negotiables`).
- The template holds plugin-shaped dirs (`skills/`, `commands/`, `agents/`, `.claude-plugin/plugin.json`). Claude Code does not register them only because they sit under `skills/make-task/assets/`, below the one level it scans in a skills dir. Never add a `.claude/` dir there or move the template higher (`test_shipped_template_holds_no_claude_dir`).
- The raw `${CLAUDE_PLUGIN_ROOT}`/`${CLAUDE_SKILL_DIR}` tokens in the template are a deliberate exception to "Bundled paths" above: `install-default` rewrites them. Do not "fix" them.
- An unaccepted `fetch` leaves `<template>/.staging/`, which is not gitignored. Delete it before committing.
- When `SKILL.md` starts to rely on text that only the template's copies carry, bump `PROFILE_SCHEMA` in `scripts/mt` and the template's `schema`, instead of letting runs silently miss the rule. `check` (so every run) then stops a profile with an older `schema` and names `/make-task --update`: its update flow takes the template's companion updates, then runs `mt profile raise-schema`, which raises the profile's `schema` only once every `make-task:default/<id>` companion records the template's current version. The user keeps `## Changes`, `## Preferences` and the `## <phase>` sections; never tell them to reinstall.
