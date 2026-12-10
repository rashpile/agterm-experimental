# make-task
Run one development task end to end: brainstorm, plan, plan review, task-by-task execution, revmux review loop, finalize, proof. Inside agterm it shows a live dashboard, and its buttons open the viewer: one page with the tabs Design, Plan, Progress, Review, Stats and Proof, updated while the run goes on. In a browser the dashboard's menu reads `Dashboard | Design | Plan | Progress log | Review | Stats | Proof | Changes | Wrapup` (agterm draws it without `Dashboard`), and the viewer's tabs end at Proof; a button stays disabled until its view exists. The Review tab follows a running revmux round live (stages, agents, findings). Closing the viewer never affects the run. Every question is asked in the terminal, in agterm or not, also in a remote session: in chat during brainstorm, each one restating the task, and as an `AskUserQuestion` after it.

**Proof of done:** brainstorm describes the result as 2–3 numbered scenarios in the words of whoever uses it (a starting point, an action, what is seen) and asks one `Scenarios` question, Approve or Revise (typed edits by number), before the worktree question. Under `interactive` the scenarios come first in the `design` gate instead; under `autonomous` they are recorded as assumptions, not asked. `design.md` starts with them and with a proof recipe. At the end of the run, after the plan move, a fresh prover agent walks the scenarios on the final HEAD as their user would: the project's own checks first, then a real run of the built version (a CLI, a local server with a headless browser, agterm). It writes `<state_dir>/proof.md` with a status per scenario (`pass`, `fail` with expected / got, `blocked` with what was missing, `n/a` with the reason), the commit it checked, the command and what it saw, and up to two screenshots per scenario with a visible UI under `<state_dir>/proof/`. The Proof view shows that file with its frames. A run ends `clean` only when the proof passed; `fail` or `blocked` makes it `not clean`, and the branch stays. The final report lists the scenarios with their statuses and frame paths; in agterm it opens one frame over the session, outside agterm it gives the Proof view's address. There is no fix loop on `fail`.

**Usage:** `/make-task [--profile=<name>] [--update] [task text]`. Without `--profile` the profile is `default`.

**Watching a run outside agterm:**
- **Browser.** `mt init` starts `mt serve`, an HTTP server over the run state (one per machine, port 8733, read only except the Changes button's `POST /<run>/changes`), when it is not running yet, and the run prints its dashboard address, for example `http://127.0.0.1:8733/<run>/dashboard.html`. `http://127.0.0.1:8733/` lists every run. In a browser the file buttons open the viewer pages in the same window, and each viewer page links back to the dashboard and to all runs; Changes starts (or reuses) the run's plannotator review of the diff and opens it in a new window, also from an iPad on the listen address; Close, Expand and Agent need agterm. In agterm Changes opens the same session as a page companion. Annotations sent from plannotator go to the next review fixer. A toggle at the top of the pages switches the theme between auto, light and dark for every page. On an iPad the pages can be added to the home screen as a web app.
- **Other devices.** The server listens on `127.0.0.1` only, unless `~/.config/make-task/serve.json` names more IPv4 addresses. To reach it from an iPad over WireGuard, with the Mac at `10.0.0.2`:
  ```json
  {"listen": ["10.0.0.2"], "port": 8733}
  ```
  then open `http://10.0.0.2:8733/`. Every key is optional; `"autostart": false` stops `mt init` from starting the server (start it by hand with `mt serve`). `0.0.0.0` and IPv6 are refused. An address that is not up yet (WireGuard off) is retried every 30 s. A server already running reads `serve.json` only at start: stop it (its pid is in `/.mt-serve`) and the next run starts it again. Its log is `<state root>/serve.log`. A page on another site cannot load the run data. Where the browser sends no `Sec-Fetch-Site` (every browser on an address like `10.0.0.2`, older ones on `127.0.0.1`), the server lets a data script (`index.js`, `state.js`, `artifacts/*.js`) through only with a `Referer` naming the server, so a browser set to send no `Referer` shows the pages there without data.
- **Terminal.** `mt --run <state_dir> watch` draws the run as text in any terminal pane and redraws it as the run goes on; `--once` prints one frame and `--progress` adds the progress log's last lines. In Rex, `mt init` opens it in a floating panel along the top of the window (a block split beside the agent when the panel cannot be opened) and replaces the block an earlier run opened from the same block.

**Profiles:** a profile is a directory `~/.config/make-task/profiles/<name>/` (`MT_CONFIG_HOME` or `XDG_CONFIG_HOME` move it; its path may not hold a space or a shell metacharacter, since the copies and the skill use it in shell commands unquoted). It holds:
- copies of the companion skills (brainstorm, planning and revmux, with make-task's edits in them); a run reads these copies, not the installed plugins
- which companion runs each phase; `brainstorm` and `review` may be `skip`
- optional `## <phase>` sections in `profile.md` with your own instructions for that phase
- the autonomy: `autonomous` (asks nothing; the worktree and leftovers choices come from `defaults`), `default` (during brainstorm it asks only what needs your knowledge or taste) or `interactive` (asks more, validates the design section by section, and adds the `design`, `plan` and `review-round` gates)

The first run installs `default` and asks one question, the autonomy. `--update` checks the copies against their sources, shows the diffs, merges your own edits (listed under `## Changes` in the profile's `UPDATE.md`) and offers the workflow interview; `--update` without task text stops after that. `--profile=<name>` with a new name installs another profile from the template. Do not copy a profile directory: its copies hold absolute paths, and `mt profile check` refuses the copy.

**Requires:**
- `uv`: `scripts/mt` runs through it (`uv run -q --script` in its shebang)
- for the review: the `revmux` CLI on PATH, `jq`, and the model CLIs (`claude`, `codex`) its review profile names; the copy's `preflight.sh` checks them. Without them the review is skipped and the run ends `review skipped`, never `clean`
- no umputun or revmux plugin: the profile's copies take their place
- optional: agterm for the dashboard, the viewer and the sidebar status; Rex for the `mt watch` block; `plannotator` for the Changes button (disabled without it); a headless browser (playwright or terminal-browser) for the prover's screenshots, without which a UI scenario may end `blocked`; network access for a companion with a `git:` source (`--update` only); `gh` to file an issue proposal

**What it changes:**
- the first run creates `~/.config/make-task/profiles/default/`; `--update` and the interview edit `profile.md` and `UPDATE.md` there
- run state under `${MT_STATE_HOME:-${XDG_STATE_HOME:-~/.local/state}/make-task}/<repo>-<slug>-<date>` (dashboard, viewer pages, the theme files `theme.css` and `theme.js`, rendered artifacts, the data scripts the viewer reads, `changes/` with the plannotator session and the user's reviews, and `proof.md` with the prover's frames in `proof/`)
- while the prover runs: the processes it starts (a local server on a free port, a headless browser), recorded in `<state_dir>/proof/pids` and stopped when it ends, and demo data (never a copy of real data) under `<state_dir>/proof/tmp`, removed at the end; it makes no commit and no edit in the tree
- in the state root itself: the run index (`index.json`, `index.js`, `index.lock`), the page of all runs (`index.html`), the theme files (`theme.css`, `theme.js`), the home-screen icon (`icon.png`), `serve.log`, and in Rex a `rex-watch-<block>` file with the id of the last watch block
- a detached `mt serve` process that keeps running after the run (unless `autostart` is false or `MT_SERVE_AUTOSTART=0`)
- a detached plannotator session per run once Changes is used; the run closes it before it ends, and it ends by itself when the worktree is removed. It listens on `127.0.0.1` only, unless `serve.json` lists another `listen` address: then plannotator runs in its remote mode, which listens on every interface (`0.0.0.0`, not only the listed addresses) with no authentication, so anyone who can reach the Mac on its port can read the diff and send annotations that go to the fixer. A session started on `127.0.0.1` only is not reachable from the iPad: Changes there answers 409 until `mt changes close` ends it
- a feature branch, plus a worktree under `.claude/worktrees/` when you choose one
- in place on a dirty tree: your dirty paths are stashed before execution and restored at the end (also when the run stops); only make-task's own stash entry is touched
- `.revmux/tasks/` is appended to `.git/info/exclude` when it is not ignored
- outside agterm two concurrent runs share the `current-default` pointer, so every `mt` call passes `--run <state_dir>`
- an issue proposal (a workflow change a profile cannot express) runs `gh issue create -R rashpile/agterm-experimental`, only after you confirm the draft

**Upgrading from a version before profiles:**
- user-level prompts and rules in `~/.claude/plugins/data/planning-umputun-cc-thingz/` (`prompts/`, `planning-rules.md`) and `~/.claude/plugins/data/brainstorm-umputun-cc-thingz/` (`brainstorm-rules.md`) are no longer read. `/make-task --update` offers to carry prompt edits into the profile's copy and rules files into `<profile>/data/planning/` and `<profile>/data/brainstorm/`
- project-level `.claude/exec-plan/prompts/`, `.claude/planning-rules.md` and `.claude/brainstorm-rules.md` still apply
- a run started before profiles cannot continue with this version: `mt status` warns; finish it with the old make-task or start a new run

**Third-party code:** `assets/profiles/default/` bundles MIT-licensed copies of Umputun's brainstorm and planning plugins and of the revmux skill. Their licenses are in `assets/profiles/default/LICENSES/`.

**Triggers:** "make-task", "/make-task", "make a task", "run the full dev workflow", "brainstorm, plan, execute and review", "take this from idea to reviewed branch"


Notes for editing the skill (tests, the default template, the profile schema) are in [`CLAUDE.md`](CLAUDE.md).
