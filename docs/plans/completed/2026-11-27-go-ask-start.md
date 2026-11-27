# go-ask start Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** go-ask gets `projects` and `start` (open an agent session in a configured project, optionally with a first message, with Claude told to ask as plain text and `AskUserQuestion` off), and `ask` gets focus, on by default over HTTP and off over stdio.

**Architecture:** A YAML config read on every call maps project and agent names to folders and commands, and holds the remote prompt and the disallowed tools. `start` runs `agtermctl session new`; for Claude the command gets `--append-system-prompt-file` and `--disallowedTools`, and `start` waits for a `ready` record that `go-ask hook` writes on `SessionStart` into the new pane's journal, then sends the text through the same code path as `ask`. Focus is `agtermctl session select` + `session focus`, defaulted by a `remote` flag on the per-client `server`.

**Tech Stack:** Go 1.27, `github.com/modelcontextprotocol/go-sdk` v1.6.0, `gopkg.in/yaml.v3` (new), agtermctl.

**Spec:** `/Users/me/.local/state/make-task/agterm-experimental-go-ask-start-projects-start-focus-remote-20261127-1710/design.md` (a copy of the user's spec, which stays out of git on purpose).

All paths below are relative to `mcps/go-ask/` unless they start with `docs/` at the repo root. Run Go commands from `mcps/go-ask/`.

## Global Constraints

- Config path: `~/.config/goask/config.yaml`; keys `default_dir`, `default_agent`, `agents` (name → command), optional `prompt` (string), optional `disallowed_tools` (list), `projects[]` (`name`, `dir`, optional `agent`, optional `prompt`).
- Remote setup on every `start`, HTTP and stdio alike, Claude only: prompt = project `prompt` if the key is set (even `""`), else top-level `prompt`; non-empty → written to `<stateDir>/prompts/<sha256 hex of the text>.md` (0600, dir 0700) and passed as `--append-system-prompt-file <path>`. `disallowed_tools` absent → `[AskUserQuestion]`, `[]` → nothing, else `--disallowedTools <comma-joined>`. Non-Claude: nothing appended, `detail` says so.
- Config is read on every `projects` and `start` call; a missing file is an error naming the path; no fallback to `$HOME`.
- The caller never passes a path or a command: only a project name and an agent name; unknown names are errors listing the valid ones.
- Agent resolution: `agent` argument → project's `agent` → `default_agent`.
- Claude means: the command's first word, after `VAR=value` words, has basename `claude` (`claude`, `/opt/homebrew/bin/claude`, `FOO=1 claude --model opus`). A wrapper (`zsh -lc 'claude'`) is not Claude: no remote flags, no first message, `detail` says agent commands must start with the binary. Other agents: `sent: false` with a detail to use `ask`.
- Readiness wait: at most 30 s, inside the call; nothing typed on timeout or `blocked`; `start` still succeeds.
- Focus default (`server.remote`): on for an HTTP client whose first request had no `X-Agterm-Session-Id` (claude.ai on the phone), off for stdio and for HTTP clients that send it (local agents in agterm connect over HTTP with that header, see `~/.claude.json`), for both `start` and `ask`; `focus` argument overrides. Focus only after a successful send; `sessions`, `answer`, `recap`, `projects` never move focus.
- `go-ask hook` never writes to stdout and always exits 0 (unchanged).
- Version bump to `0.4.0`.
- Do not edit `~/.claude/settings.json`, `~/.config/goask/`, the launchd daemon or the installed binary `~/.local/bin/go-ask`; the orchestrator does that with the user after the run.
- Live facts from Task 1 (do not re-check): `session new --json` returns `{"ok":true,"result":{"id":"<session id>"}}` only — the new pane's id comes from `tree` (`surfaces[kind=left].paneID`), present right after creation; a new session's `status` is null; `--command` runs through a shell, `claude` is found on PATH, single-quoted arguments with spaces arrive whole; a bracketed paste sent right after the `SessionStart` hook ran arrives whole (`readyDelay = 0`); `session select` switches the workspace itself (no extra call).

## Review Focus

1. A project `dir` that does not exist or is a file → `start` errors before creating any session, naming the dir. (Task 2 test `TestResolveStartDir`.)
2. Project name typed from a phone with different case or stray spaces (`" Go-Ask "`) → matches `go-ask`; two names equal ignoring case are a config error. (Task 2 test `TestResolveProjectName`.)
3. Config edited into invalid YAML while the daemon runs → `projects` and `start` return an error naming the file and the YAML line, and the next call after a fix works. (Task 2 test `TestLoadConfigErrors`, Task 3 test `TestProjectsReadsEveryCall`.)
4. `ready` arrives but the tree still shows no agent in the pane's foreground (bare shell) or `blocked` → nothing typed, `sent: false`, detail from `checkSendable`; not an error. (Task 7 test `TestStartNotSendable`.)
5. The MCP client cancels the call during the wait → `start` returns promptly with the context error; the session stays open. (Task 7 test `TestStartContextCancel`.)
6. A prompt with quotes, `$`, backticks, newlines and Cyrillic, or a state dir path with a space → the command agterm runs through a shell still passes the file path and tool list as single words. (Task 6 test `TestRemoteCommandQuoting`.)
7. Claude's foreground shows up in the tree up to ~1 s after `SessionStart` → `start` waits for it instead of refusing a "bare shell". (Task 7 test `TestStartWaitsForForeground`.)
8. A local agent connected over HTTP with its agterm session header calls `ask` while the user types at the Mac → focus does not move. (Task 5 test `TestHTTPRemoteByHeader`.)

---

### Task 1: Live checks (no code)

Done by the orchestrator before execution, on 2026-11-27; results in "Live check results" at the end. Task agents: skip this task.

- [x] **Step 1: `session new --json` result and `--command` PATH**

Run: `agtermctl session new --cwd "$HOME" --command claude --no-select --json`
Expected: `{"ok":true,"result":{"id":"<session id>",...}}` and a pane running Claude (not "command not found"). Record the full `result` object. Then `agtermctl tree --json` and confirm the new session's `surfaces[].paneID` for `kind: left`. If `claude` is not found, record that a config command must be `zsh -lc claude` and say so in the usage docs (Task 8). Close it: `agtermctl session close --target <id>`.

- [x] **Step 2: `SessionStart` vs the trust dialog**

```bash
d=$(mktemp -d /tmp/goask-trust-XXXX); log=$d.log
id=$(agtermctl session new --cwd "$d" --no-select --json \
  --command "claude --settings '{\"hooks\":{\"SessionStart\":[{\"hooks\":[{\"type\":\"command\",\"command\":\"date +%s >> $log\"}]}]}}'" \
  | jq -r .result.id)
sleep 8; cat "$log"; agtermctl session text --target "$id" | tail -20
```
Expected (design holds): the trust dialog is on screen and `$log` is empty or missing. Accept the dialog by hand in agterm, wait 3 s, `cat "$log"` shows one line. **If `$log` has a line while the dialog is still shown, stop and report to the user** — the design needs the trust check from approach 3.

- [x] **Step 3: paste right after `SessionStart`**

In a trusted folder (e.g. this repo), start the same command, and the moment `$log` gets a line run `printf 'say hi\n' | agtermctl session type --stdin --target "$id"` followed by `agtermctl session type $'\r' --target "$id"` (or better, use go-ask's bracketed paste by hand). Expected: Claude receives "say hi" whole. If the first characters are lost, repeat with 0.5 s, 1 s, 2 s pauses and record the smallest that works as `readyDelay`.

- [x] **Step 4: `session select` across workspaces**

Pick a session in a workspace that is not active; run `agtermctl session select --target <id>`. Record whether agterm switches to that workspace. If it does not, find the command that does (`workspace select`) and record it; Task 5 then calls it before `session select`.

- [x] **Step 5: `--command` and the remote flags**

```bash
d="$(mktemp -d /tmp/goask\ flags-XXXX)"; p="$d/prompt.md"
printf 'Always start your reply with the word BANANA.\n' > "$p"
id=$(agtermctl session new --cwd "$PWD" --no-select --json \
  --command "claude --append-system-prompt-file '$p' --disallowedTools 'AskUserQuestion'" | jq -r .result.id)
```
(The path has a space on purpose.) Expected: Claude starts (the quoted path arrived whole, so `--command` goes through a shell). Send "ask me a multiple-choice question about colors" with go-ask's paste: the reply starts with BANANA and the question comes as plain text, no menu, status not `blocked`. If Claude fails to start, record how `--command` splits arguments; Task 6's quoting follows it. Close the session.

---

### Task 2: Config loading and name resolution

**Files:**
- Create: `config.go`, `config_test.go`
- Modify: `go.mod`, `go.sum` (`go get gopkg.in/yaml.v3@v3.0.1`)

**Interfaces:**
- Produces:
  - `type Config struct { DefaultDir string \`yaml:"default_dir"\`; DefaultAgent string \`yaml:"default_agent"\`; Agents map[string]string \`yaml:"agents"\`; Prompt string \`yaml:"prompt"\`; DisallowedTools *[]string \`yaml:"disallowed_tools"\`; Projects []Project \`yaml:"projects"\` }` — pointers tell an absent key from `[]` / `""`.
  - `type Project struct { Name string \`yaml:"name" json:"name"\`; Dir string \`yaml:"dir" json:"dir"\`; Agent string \`yaml:"agent,omitempty" json:"agent"\`; Prompt *string \`yaml:"prompt" json:"-"\` }`
  - `func defaultConfigPath(getenv func(string) string) string` — `$HOME/.config/goask/config.yaml`
  - `func loadConfig(path string) (Config, error)` — read, parse, expand `~`/`~/` in `default_dir` and every `dir`, validate (every dir absolute after expansion, every agent command non-blank); after load every project's `Agent` is filled with `DefaultAgent` when empty.
  - `type launch struct { Project, Dir, Agent, Command, Prompt string; DisallowedTools []string }` — `Command` is `Agents[Agent]` as written; Task 6 appends the remote flags.
  - `func (c Config) resolveStart(project, agent string) (launch, error)` — picks the folder, the agent, the prompt and the tool list; checks the folder is a directory.

- [x] **Step 1: Write the failing tests in `config_test.go`**

- `TestLoadConfig`: a file with the spec's example YAML (`~/x` dirs, one project with `agent: codex`) loads; `DefaultDir` and every `Dir` start with the test's `HOME` (set via `t.Setenv("HOME", tmp)`), the project without `agent` has `Agent == "claude"`.
- `TestLoadConfigErrors`, table, each `err` contains the given substring:
  - missing file → the path and `"no such file"`
  - `"projects: [\n"` (invalid YAML) → the path and `"line"`
  - no `default_dir` → `"default_dir"`
  - `default_agent: gemini` not in agents → `"default_agent"` and `"gemini"`
  - no `default_agent` key → `"default_agent"`
  - an agent `claude: "  "` → `"claude"` and `"command"`
  - `default_dir: rel/dir` or a project `dir: rel` → `"absolute"` and the dir
  - two projects `go-ask` and `Go-Ask` → `"duplicate project"` and `"Go-Ask"`
  - a project with empty `name` → `"name"`
  - a project without `dir` → the project name and `"dir"`
  - a project with `agent: nope` → the project name and `"nope"`
- `TestResolveProjectName`: `resolveStart(" Go-Ask ", "")` returns `Project == "go-ask"`; `resolveStart("zzz", "")` errors with `"unknown project"` and every configured name.
- `TestResolveAgentOrder`: argument `codex` beats project `claude`; project `codex` beats default `claude`; no argument, no project agent → default; `Command` is `Agents[Agent]`; unknown agent errors with `"unknown agent"` and the sorted agent names.
- `TestResolveStartDir`: empty project → `DefaultDir`, `Project == ""`; project whose dir is missing → error with the dir; project whose dir is a regular file → error with `"not a directory"`.
- `TestResolvePromptAndTools`, table: top-level `prompt: "P"`, project without the key → `Prompt == "P"`; project `prompt: "Q"` → `"Q"`; project `prompt: ""` → `""`; no project → `"P"`; no `disallowed_tools` key → `[]string{"AskUserQuestion"}`; `disallowed_tools: []` → empty; `disallowed_tools: [AskUserQuestion, ExitPlanMode]` → both, in order.

- [x] **Step 2: Run them to see them fail**

Run: `go test -run 'TestLoadConfig|TestResolve' ./...`
Expected: FAIL, undefined `loadConfig`.

- [x] **Step 3: Implement `config.go`**

Project names match after `strings.TrimSpace` with `strings.EqualFold`; duplicates are checked the same way. Agent names match exactly. Errors listing names list them sorted, comma-separated. Wrap YAML errors as `fmt.Errorf("%s: %w", path, err)` so yaml.v3's `line N` stays in the message.

- [x] **Step 4: Run them to see them pass**

Run: `go test -run 'TestLoadConfig|TestResolve' ./... && go vet ./...`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add go.mod go.sum config.go config_test.go
git commit -m "feat: go-ask config file with projects and agents"
```

---

### Task 3: `projects` tool

**Files:**
- Create: `projects.go`, `projects_test.go`
- Modify: `main.go` (server field, registration), `http.go` (pass the path), `http_test.go`, `recap_test.go` (callers)

**Interfaces:**
- Consumes: `loadConfig`, `Config`, `Project`, `defaultConfigPath` (Task 2).
- Produces:
  - `server.configPath string` — set in `main()` (stdio) and in `httpHandler` from a new parameter; `httpHandler(ctl agtermctl, token, dir, configPath string, deps recapDeps)` and `serveHTTP(addr, tokenFile, dir, configPath string, ctl agtermctl, deps recapDeps)`. Update existing callers in `http_test.go` and `recap_test.go` (lines ~146 and ~376).
  - `type projectsOut struct { Projects []Project \`json:"projects"\`; DefaultDir string \`json:"default_dir"\`; DefaultAgent string \`json:"default_agent"\`; Agents []string \`json:"agents"\` }` (agents sorted)
  - `func (s *server) projects(ctx context.Context, _ *mcp.CallToolRequest, _ struct{}) (*mcp.CallToolResult, projectsOut, error)`

- [x] **Step 1: Write the failing tests**

- `TestProjects`: config with two projects → `out.Projects` in file order with expanded dirs and filled agents, `Agents == []string{"claude","codex"}`, empty projects list encodes as `[]`, not `null`.
- `TestProjectsReadsEveryCall`: call, overwrite the file with invalid YAML, call → error with the path; fix the file, call → the new content.
- `TestHTTPProjects`: over `httptest` with `connect`/`callTool` from `http_test.go`, `projects` returns the configured names.

- [x] **Step 2: Run them to see them fail**

Run: `go test -run 'TestProjects|TestHTTPProjects' ./...`
Expected: FAIL.

- [x] **Step 3: Implement and register**

Description: "List the projects start can open, from the go-ask config on this Mac: name, folder and default agent, plus the default folder, the default agent and the agent names start accepts. Reads only."

- [x] **Step 4: Run all tests**

Run: `go test ./... && go vet ./...`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add projects.go projects_test.go main.go http.go http_test.go recap_test.go
git commit -m "feat: go-ask projects tool"
```

---

### Task 4: `ready` record from the `SessionStart` hook

**Files:**
- Modify: `hook.go` (event switch, doc comment), `turns.go` (`Event` comment: `prompt | stop | ready`), `answer.go` (`requestState`)
- Test: `hook_test.go`, `answer_test.go`

**Interfaces:**
- Produces: a journal record `{"event":"ready","t":<ms>,"session":"<claude session id>"}` in `journalPath(dir, AGTERM_PANE_ID)` for every `SessionStart`; `requestState` drops `ready` records before anything else.

- [x] **Step 1: Write the failing tests**

- `hook_test.go` `TestHookSessionStart`: input `{"hook_event_name":"SessionStart","session_id":"S1","source":"startup"}` with `hookEnv(hookPaneID)` and `fixedNow(1000)` → `readTurns` gives exactly `[]turnRecord{{Event:"ready", T:1000, Session:"S1"}}`; stdout untouched, exit 0.
- `answer_test.go` `TestRequestStateIgnoresReady`: take one existing done case and one pending case from `TestRequestStateTable`, insert `ready` records (empty `prompt_id`) before, between and after the prompt/stop records (with `T` inside the window) → the same `requestResult` as without them, including a done case that is `Final` (without the filter, `sessionQueue` would see the empty `prompt_id` and drop `Final`).

- [x] **Step 2: Run them to see them fail**

Run: `go test -run 'TestHookSessionStart|TestRequestStateIgnoresReady' ./...`
Expected: FAIL.

- [x] **Step 3: Implement**

`case "SessionStart": rec.Event = "ready"`. In `requestState`, filter `recs` to `prompt`/`stop` at the top, after the `Final` and agent checks.

- [x] **Step 4: Run all tests**

Run: `go test ./... && go vet ./...`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add hook.go hook_test.go turns.go answer.go answer_test.go
git commit -m "feat: go-ask hook records SessionStart as a ready record"
```

---

### Task 5: Shared send path and focus in `ask`

**Files:**
- Modify: `main.go` (`server.remote`, `askIn.Focus`, `ask`), `agterm.go` (`focus`), `http.go` (`remote: true`)
- Test: `http_test.go`

**Interfaces:**
- Produces:
  - `server.remote bool` — in `httpHandler`'s `getServer`: true when `selfFromHeaders(r.Header).SessionID == ""` (no `X-Agterm-Session-Id`: the phone), false otherwise; false in stdio.
  - `func (s *server) focusOn(arg *bool) bool` — `*arg` when set, else `s.remote`.
  - `askIn.Focus *bool \`json:"focus,omitempty" jsonschema:"bring the session into view in agterm after sending. Default: true for a remote client (HTTP without an agterm session header), false for local ones"\``
  - `func (s *server) sendRequest(ctx context.Context, p Pane, text string) (string, error)` — the body of today's `ask` from `checkSendable` through `setLastRequest`; returns the `request_id`. `ask` = resolve target + `sendRequest` + focus.
  - `func (a agtermctl) focus(ctx context.Context, p Pane, split bool) error` — `session select --target <sessionID>` (it switches the workspace itself), then, only when `split` (the session has a right pane in the tree), `session focus left|right --target <sessionID>`: on a session without a split agterm answers `session has no split` (checked live 2026-11-27).

- [x] **Step 1: Write the failing tests**

- `TestAskFocusDefaults`, table over `remote` × `Focus` (nil/true/false) with `fakeAgtermctlTree(t, treeJSON)`: `calls()` contains `session select --target <id>` and `session focus right --target <id>` (for a `:right` target) exactly when `focusOn` is true; remote+nil → focus, local+nil → none, `false` remote → none, `true` local → focus. The focus calls come after the last `session type`. A left target in a session without a right split → `session select` and no `session focus`.
- `TestHTTPRemoteByHeader`: over `httptest`, a client without `X-Agterm-Session-Id` that calls `ask` causes `session select`; a client with the header (another pane than the target) does not.
- `TestAskRefusedNoFocus`: `remote: true`, `blockedTreeJSON` → error, and `calls()` has no `session select`.
- Existing `TestAsk*` and `TestHTTP*` still pass unchanged.

- [x] **Step 2: Run them to see them fail**

Run: `go test -run 'TestAskFocus|TestAskRefusedNoFocus' ./...`
Expected: FAIL.

- [x] **Step 3: Implement**

A focus failure after a successful send does not fail `ask`: the text is already sent. Return the result with `Detail` set (add `askOut.Detail string \`json:"detail,omitempty"\``) to "sent, but focusing failed: …".

- [x] **Step 4: Run all tests**

Run: `go test ./... && go vet ./...`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add main.go agterm.go http.go http_test.go
git commit -m "feat: go-ask ask focuses the target, by default over HTTP only"
```

---

### Task 6: Remote setup in the Claude command

**Files:**
- Create: `remote.go`, `remote_test.go`

**Interfaces:**
- Consumes: `launch` (Task 2); `writeFileAtomic` (existing, `turns.go`).
- Produces:
  - `func isClaudeCommand(cmd string) bool` — the first `strings.Fields` word that has no `=` has `filepath.Base == "claude"`.
  - `func writePromptFile(stateDir, text string) (string, error)` — `<stateDir>/prompts/<sha256 hex>.md`, dir 0700, file 0600, written atomically (existing `writeFileAtomic`); same text → same path, rewritten only when missing.
  - `func shellQuote(s string) string` — POSIX single-quoting (`'` → `'\''`); words of `[A-Za-z0-9_./,=-]+` stay bare.
  - `func remoteCommand(l launch, stateDir string) (cmd string, applied bool, err error)` — for a Claude command: `l.Command` + ` --append-system-prompt-file <quoted path>` when `l.Prompt != ""` + ` --disallowedTools <quoted comma-joined>` when the list is non-empty; `applied` is true when anything was appended. Not Claude: `l.Command`, `false`, nil.

- [x] **Step 1: Write the failing tests in `remote_test.go`**

- `TestIsClaudeCommand`: `claude`, `claude --model opus`, `/opt/homebrew/bin/claude`, `FOO=1 claude` → true; `zsh -lc 'claude --model opus'`, `codex`, `pi`, `node claude-wrapper` → false.
- `TestWritePromptFile`: same text twice → same path, file content equals the text, mode 0600; other text → other path.
- `TestRemoteCommand`: `launch{Command:"claude", Prompt:"P", DisallowedTools:[]string{"AskUserQuestion"}}` → `claude --append-system-prompt-file <dir>/prompts/<hex>.md --disallowedTools AskUserQuestion`, `applied`; empty prompt and nil tools → `claude`, not applied; `Command:"codex"` with prompt and tools → `codex`, not applied, no file written.
- `TestRemoteCommandQuoting`: state dir `t.TempDir()+"/a b"`, prompt with `'`, `"`, `$HOME`, a backtick, a newline and Cyrillic, tools `[AskUserQuestion, ExitPlanMode]`; a fake `claude` script on `PATH` (`t.Setenv("PATH", fakeDir+":"+os.Getenv("PATH"))`) prints its arguments NUL-separated; `exec.Command("/bin/sh", "-c", cmd)` (and `/bin/zsh -c` when it exists: agterm runs `--command` through a shell) prints exactly `--append-system-prompt-file`, <path with the space>, `--disallowedTools`, `AskUserQuestion,ExitPlanMode`; the file holds the prompt byte for byte. Do not use `commandWords` here: it does not honour quotes.

- [x] **Step 2: Run them to see them fail**

Run: `go test -run 'TestIsClaudeCommand|TestWritePromptFile|TestRemoteCommand' ./...`
Expected: FAIL.

- [x] **Step 3: Implement `remote.go`** (`--command` runs through a shell, live check 5).

- [x] **Step 4: Run all tests**

Run: `go test ./... && go vet ./...`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add remote.go remote_test.go
git commit -m "feat: go-ask builds the Claude command with the remote prompt and disallowed tools"
```

---

### Task 7: `start` tool

**Files:**
- Create: `start.go`, `start_test.go`
- Modify: `agterm.go` (`newSession`), `main.go` (registration), `http_test.go` (`fakeAgtermctlTree` answers `session new`; a variant whose tree the test can change)

**Interfaces:**
- Consumes: `Config.resolveStart`, `launch` (Task 2); `server.configPath` (Task 3); `ready` records (Task 4); `sendRequest`, `focusOn`, `ctl.focus` (Task 5); `remoteCommand`, `isClaudeCommand` (Task 6); `readTurns`, `journalPath`, `findPaneByID`, `checkSendable` (existing).
- Produces:
  - `type newSessionOpts struct { Cwd, Command, Name string; Select bool }`
  - `func (a agtermctl) newSession(ctx context.Context, o newSessionOpts) (string, error)` — `session new --cwd --command [--name] [--no-select]`, returns `result.id`.
  - `type startIn struct { Project string \`json:"project,omitempty"\`; Agent string \`json:"agent,omitempty"\`; Text string \`json:"text,omitempty"\`; Focus *bool \`json:"focus,omitempty"\` }` with jsonschema text from the spec's table.
  - `type startOut struct { Target, Name, Dir, Project, Agent string; Sent bool \`json:"sent"\`; RequestID string \`json:"request_id,omitempty"\`; Status string \`json:"status,omitempty"\`; Detail string \`json:"detail,omitempty"\` }` (snake_case json tags for every field).
  - `server.readyTimeout time.Duration` (0 → `30 * time.Second`), `const readyPoll = 200 * time.Millisecond`. No delay after `ready` (live check 3).
  - `func (s *server) start(ctx context.Context, _ *mcp.CallToolRequest, in startIn) (*mcp.CallToolResult, startOut, error)`
  - `func (s *server) waitReady(ctx context.Context, sessionID string, since int64) (Pane, string, error)` — one deadline of `readyTimeout` for three stages, each polled every `readyPoll`: (1) the session's left pane in the tree with a `paneID` (present at once per live check 1; read the tree only until found); (2) a `ready` record with `T >= since` in that pane's journal (journal only, no tree reads); (3) the tree shows that pane with `Agent == "claude"` (foreground lags `SessionStart` by up to ~1 s, live checks 1 and 3) or `Status == "blocked"`. Returns the last pane read and `""` when stage 3 passed, else the stage that timed out (`"no pane"`, `"no ready"`, `"no agent"`); `ctx.Err()` on cancel.

Flow: `resolveStart` → `remoteCommand(launch, s.dir)` → `since := time.Now().UnixMilli()` → `newSession` (`Command`: the remote command, `Name: launch.Project`, `Select: focusOn(in.Focus)`) → not Claude and the launch had a prompt or tools: detail "the remote prompt and disallowed tools apply to Claude only; this agent got neither" → no text (after `TrimSpace`): return → not Claude: `sent:false`, detail (joined to any above) "the first message works for Claude only for now; send it with ask once the agent is ready" → `waitReady` → a stage timed out: `sent:false`, `status:"timeout"`, detail naming the stage (for `no ready`: "no ready signal from Claude in 30s: is go-ask hook installed for SessionStart, or is a trust dialog open?") → `checkSendable` fails (here only `blocked` can): `sent:false`, `status` = the pane's status, detail = the error text; this check repeats the one inside `sendRequest` on purpose, so `start` reports a status instead of an error (say so in a comment) → `sendRequest` → `sent:true`, `request_id` (the saved request's `Agent` is `claude`, so `answer` works). `Name` in the result: `launch.Project`, else `filepath.Base(launch.Dir)` (agterm's own default). On cancel, `log.Printf` the created session id before returning the error. `start` itself never focuses after creation: `session new` without `--no-select` already did.

- [x] **Step 1: Extend the fake**

`fakeAgtermctlTree` answers `session new` with `{"ok":true,"result":{"id":"NEW00000-0000"}}`; other calls unchanged. The script already `cat`s the tree file on every `tree` call; add `fakeAgtermctlTrees(t, tree) (ctl agtermctl, calls func() string, setTree func(string))` that rewrites it, so a test can change the tree mid-call. Add `startTreeJSON` with a session `NEW00000-0000`, `foreground: ["claude"]`, left surface `paneID: "NEWPANE-1"`, plus a blocked variant and a variant with empty foreground.

- [x] **Step 2: Write the failing tests in `start_test.go`**

Each writes a config via `t.TempDir()` with projects `go-ask` (claude) and `pk` (agent codex), sets `readyTimeout: 500 * time.Millisecond`.
- `TestStartNoText`: config without `prompt`, `disallowed_tools: []`, `{project:"go-ask"}` over stdio → `calls()` has `session new --cwd <dir> --command claude --name go-ask --no-select`; out `Sent == false`, `Detail == ""`, `Target == "NEW00000-0000"`, `Agent == "claude"`.
- `TestStartRemoteSetup`: config with `prompt: "P"` and no `disallowed_tools`, over stdio and over HTTP → both `session new` calls carry `--append-system-prompt-file` and `--disallowedTools AskUserQuestion` in the `--command` value; the same for agent `pk` (codex) → `--command codex` alone and `Detail` mentions "Claude only".
- `TestStartFocusDefault`: `remote: true` → no `--no-select`; `remote: true, Focus: false` → `--no-select`; `remote: false, Focus: true` → no `--no-select`.
- `TestStartDefaultDir`: `{}` → `session new --cwd <default_dir> --command claude` with no `--name`; `Name == filepath.Base(default_dir)`, `Project == ""`.
- `TestStartSendsAfterReady`: a goroutine appends `{event:"ready", t: now}` to `journalPath(dir, "NEWPANE-1")` after 100 ms → `Sent == true`, `RequestID != ""`, request file saved with `Target == "NEW00000-0000"`, `calls()` has `session type --stdin --target NEW00000-0000`.
- `TestStartIgnoresOldReady`: a `ready` record with `t` one minute before the call and nothing else → `Status == "timeout"`, no `session type`.
- `TestStartWaitsForForeground`: ready present, the tree starts with empty foreground and a goroutine `setTree`s `startTreeJSON` after 300 ms → `Sent == true`, saved request `Agent == "claude"`.
- `TestStartNotSendable`: ready present, blocked tree → `Sent == false`, `Status == "blocked"`, no `session type`; foreground that never appears → `Status == "timeout"`, detail names `no agent`, no `session type`.
- `TestStartWrappedClaude`: agent `wrapped: zsh -lc claude` with `text` → `--command 'zsh -lc claude'` unchanged (no flags), `Sent == false`, detail says the command must start with the binary.
- `TestStartNonClaude`: `{project:"pk", text:"hi"}` → `session new … --command codex`, `Sent == false`, detail mentions `ask`, returns at once (well under `readyTimeout`).
- `TestStartContextCancel`: cancel the context 100 ms in, `readyTimeout` 5 s → returns within 1 s with `context.Canceled`.
- `TestStartErrors`: unknown project → error listing `go-ask, pk`, and `calls()` has no `session new`; missing config → error with the path.

- [x] **Step 3: Run them to see them fail**

Run: `go test -run TestStart ./...`
Expected: FAIL, undefined `startIn`.

- [x] **Step 4: Implement and register**

Description: "Open a new agterm session running an agent in a project's folder from the go-ask config (see projects); without project, in the config's default folder. agent picks one of the config's agents; default: the project's, then the config's. With text, waits up to 30 s for Claude to load and sends text as ask does, returning its request_id for answer; other agents get the session but not the text. focus selects the new session in agterm; default true for a remote client (HTTP without an agterm session header), false for local ones. Never takes a path or a command."

- [x] **Step 5: Run all tests**

Run: `go test ./... && go vet ./...`
Expected: PASS.

- [x] **Step 6: Commit**

```bash
git add start.go start_test.go agterm.go main.go http_test.go
git commit -m "feat: go-ask start tool opens an agent session in a configured project"
```

---

### Task 8: Docs and version

**Files:**
- Modify: `main.go` (package comment: the two tools, `SessionStart`; `version = "0.4.0"`), `README.md` (tool table rows for `projects`, `start`, `focus` on `ask`; hook line), `docs/api.md` (sections `## projects`, `## start` after `## ask`, with a `### Remote prompt` subsection and one line that the readiness wait assumes the folder is already trusted by Claude (an untrusted folder's trust dialog was not checked against `SessionStart`; the user accepted that); `focus` in `## ask`; `ready` in `### Turn journal`; `SessionStart` in `## Hook`; `prompts/` in `## State files`), `docs/usage.md` (`### Config` under Install with the spec's YAML including `prompt` and `disallowed_tools`; `SessionStart` in `### Hooks for answer`)

- [x] **Step 1: Write the docs** in the existing style of each file (short sentences, tables for arguments).

- [x] **Step 2: Check**

Run: `go test ./... && go vet ./... && go build -o /dev/null .`
Expected: PASS, build OK.

- [x] **Step 3: Commit**

```bash
git add main.go README.md docs/api.md docs/usage.md
git commit -m "docs: go-ask projects and start tools, focus, SessionStart hook"
```

After the run, not part of this plan: the orchestrator installs the binary, the `SessionStart` hook, the config and restarts the daemon with the user, then does a live run over HTTP.

---

## Live check results

Run by the orchestrator on 2026-11-27, agterm with Claude Code v2.1.332.

1. `session new --cwd $HOME --command claude --no-select --json` → `{"ok":true,"result":{"id":"06185230-…"}}`, nothing else. The tree has the session at once with `status: null`, `foreground: null` (then `["claude"]` within ~2 s) and `surfaces: [{kind: "left", paneID: "1E9C72F3-…", active: true, …}]`. `claude` was found: no `zsh -lc` needed.
2. Not verifiable here: `~/.claude.json` marks `/` as trusted, so no folder ever shows the trust dialog on this Mac. A new folder under `/tmp` started straight to the prompt and the `SessionStart` hook ran (log line written). User decision: leave it, no trust check; the docs say the wait assumes a trusted folder.
3. In this repo, `SessionStart` fired 1.42 s after `session new`; go-ask's exact payload (200 × DEL, bracketed paste, 1 s, CR) sent the moment the hook's file appeared arrived whole and Claude answered it. `readyDelay = 0`.
4. `session select --target <id in another workspace>` switched the active workspace to that session's. No extra call.
5. `--command "claude --append-system-prompt-file '<path with a space>' --disallowedTools 'AskUserQuestion'"` started Claude: `--command` goes through a shell. The reply began with the prompt file's BANANA marker, and asked for a multiple-choice question it answered in plain text, saying AskUserQuestion is not available; the status ended `completed`, never `blocked`.
