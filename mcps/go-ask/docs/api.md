# go-ask MCP API

go-ask speaks MCP as JSON-RPC 2.0, over stdio or over Streamable HTTP. Both carry the same tools.

## Transports

| | stdio | HTTP |
|---|---|---|
| Start | `go-ask` | `go-ask -http [-addr 127.0.0.1:7275] [-token-file path]` |
| Who starts it | The client, once per client session | You or launchd, once for all clients |
| Messages | One JSON message per line on stdin and stdout | `POST /mcp`, replies as JSON or SSE |
| Caller's own pane | `AGTERM_SESSION_ID` and `AGTERM_PANE` from the env it inherits | `X-Agterm-Session-Id` and `X-Agterm-Pane` headers |

Logs go to stderr in both modes. In HTTP mode go-ask logs every new MCP session with the pane it
treats as the caller's.

A client is remote when it connects over HTTP and the request that opens its MCP session has no
`X-Agterm-Session-Id`, such as claude.ai on a phone. Every other client is local: stdio, and a
Claude in agterm that connects over HTTP with its session header. `ask` and `start` bring their
target into view for a remote client by default, see [ask](#ask) and [start](#start).

### HTTP

The endpoint is `http://127.0.0.1:7275/mcp` unless `-addr` says otherwise. It follows the MCP
Streamable HTTP transport. The reply to `initialize` carries an `Mcp-Session-Id` header, and every
later request sends it back. A session left idle for 24 hours is closed, and the client has to
initialize again.

The pane headers are read once, from the request that opens the MCP session:

| Header | Value |
|--------|-------|
| `X-Agterm-Session-Id` | The caller's agterm session id. Without it no pane is `self`. |
| `X-Agterm-Pane` | `right` when the caller sits in the split pane, else `left` or absent. |

`ask` types into terminals, so go-ask refuses requests a web page could make:

- a request that reached a localhost address with a non-localhost `Host` header gets 403. This
  stops DNS rebinding. The MCP SDK does this check.
- a browser request from another origin gets 403, by `Sec-Fetch-Site` or `Origin`. Clients outside a
  browser send neither header and pass.

### Token

With `-token-file`, every request to `/mcp` must carry the token from that file:

```
Authorization: Bearer <token>
```

A missing or wrong token gets `401` with `WWW-Authenticate: Bearer realm="go-ask"`, and go-ask logs
`401 from <address>`. go-ask compares tokens in constant time.

go-ask refuses to start when:

- `-addr` is anything but a loopback address, `127.0.0.1`, `::1` or `localhost`, and there is no
  `-token-file`. `0.0.0.0`, an empty host and hostnames count as reachable from other machines;
- the token file can be read by group or others. It wants mode `600`, as ssh does for keys;
- the token is shorter than 16 characters after trimming whitespace.

On loopback the token is optional. Without it, anyone with a shell on this Mac can type into your
sessions through the port.

The token travels in plain HTTP. Use it on a network you already trust, such as a VPN, or put the
port behind an SSH tunnel.

## Message flow

```
client                                   go-ask
  │── initialize ────────────────────────▶│
  │◀──────────────── serverInfo, capabilities
  │── notifications/initialized ─────────▶│  notification, no reply
  │── tools/list ────────────────────────▶│
  │◀──────────────── sessions, ask, answer, dialog, respond, recap, projects, start, focus, wait_event + schemas
  │── tools/call ask {text} ─────────────▶│  saves a request, types the text
  │◀──────────────── sent, request_id     │  returns once Enter is sent, or waits with wait_seconds
  │                                       │
  │   the caller carries on               │  the target Claude's hooks journal its turn
  │                                       │
  │── tools/call answer {request_id} ────▶│  reads the request and the journal
  │◀──────────────── state, reply         │  returns at once, or waits with wait_seconds
```

Reply to `initialize`:

```json
{"protocolVersion": "2025-06-18",
 "serverInfo": {"name": "go-ask", "version": "0.10.0"},
 "capabilities": {"logging": {}, "tools": {"listChanged": true}}}
```

Claude Code shows the tools to the model as `mcp__go-ask__sessions`, `mcp__go-ask__ask`,
`mcp__go-ask__answer`, `mcp__go-ask__dialog`, `mcp__go-ask__respond`, `mcp__go-ask__recap`,
`mcp__go-ask__projects`, `mcp__go-ask__start`, `mcp__go-ask__focus` and `mcp__go-ask__wait_event`.

## sessions

Lists the panes `ask` can send to. Every session gives one entry for its primary pane and a second
one for its right split when the split is open. Scratch panes are not listed.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `agents` | bool | no | Keep only panes whose foreground process is an agent CLI. |

Output is `{"sessions": [pane, ...]}`. Each pane:

| Field | Always | Meaning |
|-------|--------|---------|
| `target` | yes | The address to pass to `ask`. `<session-id>` for the primary pane, `<session-id>:right` for the split. |
| `workspace` | yes | Workspace name. |
| `name` | yes | Session name as the sidebar shows it. |
| `pane` | yes | `left` or `right`. |
| `cwd` | no | Working directory of the pane. |
| `foreground` | no | Command line of the foreground process. Absent means a bare shell. |
| `agent` | no | Agent CLI found in `foreground`: claude, codex, pi, gemini, opencode, aider, amp, goose, crush, qwen or cursor-agent. |
| `status` | no | agterm's agent status: `idle`, `active`, `blocked` or `completed`. A session has one status, and it goes on the pane agterm reports it for. |
| `self` | no | `true` on the caller's own pane, see [Transports](#transports). |
| `focused` | no | `true` on the pane with keyboard focus: the selected session of the active workspace in agterm's frontmost window, and its left or right pane, whichever has focus. No pane has it when focus is on a scratch pane. |

go-ask finds the agent in the foreground argv. It checks `argv[0]`, the command string of a shell
started with `-c` such as `zsh -ilc "VAR=x claude"`, and the script of a runtime such as
`node /opt/homebrew/bin/codex`. An agent it doesn't know gets no `agent` field, and `ask` still
sends to it.

Example:

```json
{"jsonrpc": "2.0", "id": 3, "method": "tools/call",
 "params": {"name": "sessions", "arguments": {"agents": true}}}
```

```json
{"jsonrpc": "2.0", "id": 3, "result": {
  "structuredContent": {"sessions": [
    {"target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C", "workspace": "ops", "name": "agent",
     "pane": "left", "cwd": "/Users/me/workspace/ops",
     "foreground": "claude --resume 636abdbb-8439-493f-a620-cf7952b447f6", "agent": "claude"},
    {"target": "885D35D1-0109-4B67-A106-4064E0A1F435", "workspace": "agterm-experimental",
     "name": "sh:agterm-experimental", "pane": "left",
     "cwd": "/Users/me/workspace/repos/agterm-experimental",
     "foreground": "claude", "agent": "claude", "status": "active", "self": true}]},
  "content": [{"type": "text", "text": "{\"sessions\":[...]}"}]}}
```

`structuredContent` follows the tool's `outputSchema`. `content` holds the same JSON as a string,
for clients that don't read structured output.

## ask

Types `text` into a pane's input and submits it. Returns once Enter is sent, or with `wait_seconds`
once the reply is there or the wait ends.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `text` | string | yes | The message. Newlines are kept. |
| `session_id` | string | no | Which pane to send to, see below. Omitted means `focused`. |
| `focus` | bool | no | Bring the target into view in agterm after the send. Omitted means `true` for a remote client and `false` for a local one, see [Transports](#transports). |
| `wait_seconds` | integer | no | How long to wait for the reply after the send, at most 30, see [Waiting for the reply](#waiting-for-the-reply). Omitted or 0 means no wait. |

go-ask resolves `session_id` in this order:

1. `focused`, case ignored, picks the pane `sessions` marks `focused`. It is also the default.
2. A `:right` suffix picks the split pane. `:left` or no suffix picks the primary pane.
3. An exact session id, case ignored.
4. A unique prefix of a session id.
5. An exact session name.

A prefix or a name that matches more than one session is an error, and the error lists the ids.

go-ask reads the focus at the moment of the call. A Claude that runs `ask` without `session_id` while
the user is looking at it gets its own pane back, and `ask` refuses it. The default is for callers
the user is not looking at: a Claude on another machine, or one working in a background session.

`ask` refuses four targets, and types nothing into them:

- the caller's own pane;
- a pane at a bare shell, because each pasted line would run as a command there;
- a pane whose `status` is `blocked`. The agent there waits for a person to answer a permission
  prompt or a question, and the pasted text and the Enter could pick an answer in that menu. Read
  the dialog with [dialog](#dialog) and answer it with [respond](#respond), then `ask` again;
- `:right` on a session without an open split.

The checks apply to every target, `focused` and the default included. `blocked` is agterm's status,
set by the agent's hook, and go-ask trusts it as it is. A status left over from an answered prompt
blocks `ask` until agterm clears it, for example when the user opens the session.

Every send is three writes through `agtermctl session type --stdin`:

1. 200 DEL bytes (`0x7f`) clear whatever is in the input box.
2. `text` wrapped in a bracketed paste, `ESC[200~ ... ESC[201~`. go-ask removes ESC bytes from `text`
   first, so the text can't close the paste early. Claude Code, codex and pi keep a newline inside a
   paste as a newline, so a multi-line message arrives as one message.
3. One second later, `\r` submits it. agconv's `agent-conversation` waits the same second.

go-ask doesn't read the target's screen after that, and without `wait_seconds` it doesn't wait for a
reply.

With `focus` on, after the last write go-ask runs `agtermctl session select --target <session>`,
which also switches agterm to the session's workspace. When the session has a right split, it then
runs `agtermctl session focus left|right --target <session>` for the pane it sent to. A refused
`ask` moves no focus. A focus call that fails doesn't fail `ask`: the text is already sent, and
`detail` says what went wrong. `sessions`, `answer`, `dialog`, `respond`, `recap` and `projects`
never move focus.

Before the first write, `ask` saves a request to `requests/<request_id>.json` in the state dir, see
[Requests](#requests). If go-ask can't save it, `ask` returns an error and types nothing. The
`request_id` in the output is what `answer` takes. The MCP session also remembers it as its last
`ask`, so `answer` without an id answers this message.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `sent` | yes | `true`. |
| `target` | yes | The resolved address. |
| `name` | yes | Session name. |
| `agent` | no | Agent CLI found in the target pane. |
| `request_id` | yes | 12 lowercase hex characters. Pass it to `answer` to get the reply. |
| `detail` | no | What went wrong after the send, such as a failed focus or a failed wait. |
| `answer` | no | With `wait_seconds`, the output of [answer](#answer) for this message when the wait ended. Absent without `wait_seconds` and when the wait failed. |

Example:

```json
{"jsonrpc": "2.0", "id": 4, "method": "tools/call",
 "params": {"name": "ask", "arguments": {"text": "run the tests", "session_id": "agent"}}}
```

```json
{"jsonrpc": "2.0", "id": 4, "result": {
  "structuredContent": {"sent": true, "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C",
                        "name": "agent", "agent": "claude", "request_id": "3f9a0c1b2d4e"},
  "content": [{"type": "text", "text": "{\"sent\":true,...}"}]}}
```

## projects

Lists the projects `start` can open, from the config file `~/.config/goask/config.yaml`, see
[usage.md](usage.md#config). go-ask reads the file on every call, so an edit applies without a
restart. It takes no input and moves no focus.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `projects` | yes | `[{name, dir, agent, workspace}, ...]` in the config's order. `dir` is absolute, with `~` expanded. `agent` is the project's own agent, else `default_agent`. `workspace` is the project's own agterm workspace, else `default_workspace`. |
| `default_dir` | yes | The folder `start` opens without a project, absolute. |
| `default_agent` | yes | The agent `start` runs when nothing else names one. |
| `default_workspace` | yes | The agterm workspace for a project without its own, `go-ask` unless the config says otherwise. |
| `agents` | yes | The agent names `start` accepts, sorted. The commands stay on the Mac. |

A project's `prompt` is not in the output.

Example:

```json
{"jsonrpc": "2.0", "id": 8, "result": {
  "structuredContent": {"projects": [
    {"name": "go-ask", "dir": "/Users/me/workspace/repos/agterm-experimental/mcps/go-ask", "agent": "claude", "workspace": "go-ask"},
    {"name": "other-project", "dir": "/Users/me/workspace/repos/other-project", "agent": "codex", "workspace": "llms"}],
    "default_dir": "/Users/me/workspace/repos", "default_agent": "claude", "default_workspace": "go-ask",
    "agents": ["claude", "codex"]},
  "content": [{"type": "text", "text": "{\"projects\":[...],...}"}]}}
```

## start

Opens a new agterm session running an agent in a configured folder and, for Claude, sends it a
first message once Claude has loaded. The caller passes names only. The config maps them to a
folder and a command, so a caller can't run anything the config doesn't list.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `project` | string | no | A project name as `projects` lists it. Case and surrounding spaces are ignored. Omitted means `default_dir`, with no project. |
| `agent` | string | no | An agent name from the config's `agents`, matched exactly. Omitted means the project's `agent`, else `default_agent`. |
| `text` | string | no | The first message, sent as `ask` sends it once the agent is ready. Claude only. |
| `focus` | bool | no | Select the new session in agterm. Omitted means `true` for a remote client and `false` for a local one, see [Transports](#transports). |

go-ask:

1. reads the config, resolves the folder and the agent, and checks that the folder exists and is a
   directory. Any error here comes before a session is created;
2. adds the remote setup to a Claude command, see [Remote prompt](#remote-prompt);
3. runs `agtermctl session new --cwd <dir> --command <command> [--name <project>]
   --workspace-name <workspace> --create-workspace`, with `--no-select` when focus is off. The
   session opens in the project's `workspace`, else `default_workspace` (`go-ask` by default), in
   agterm's frontmost window; agterm creates the workspace when it has none of that name. With
   focus on, agterm switches to that workspace. Without a project agterm names the session after
   the folder;
4. returns at once when `text` is empty or blank;
5. returns `sent: false` with a `detail` when the agent isn't Claude: the first message works for
   Claude only for now, and the caller sends it with `ask` once the agent is ready;
6. waits for Claude, see below, and sends `text` the way `ask` does: the same checks, the request
   saved before the send, the same bytes. The saved request's `agent` is `claude`, so `answer`
   works on the `request_id`.

The wait has one deadline of 30 seconds for three stages, each polled every 200 ms:

1. the new session's primary pane shows up in agterm's tree with a pane id;
2. that pane's journal holds a `ready` record written at or after the moment before
   `session new`. `go-ask hook` writes it on Claude's `SessionStart`, see [Hook](#hook). An older
   `ready` record doesn't count;
3. the tree shows `claude` in the pane's foreground, or the pane is `blocked`. Claude's foreground
   can show up about a second after its `SessionStart` hook ran.

The text goes out as soon as stage 3 passes, with no extra delay: a paste sent right after
`SessionStart` arrives whole. A stage that times out types nothing and gives `status: "timeout"`
with a `detail` that names it: `no pane`, `no ready` or `no agent`. A pane that is `blocked` gets
nothing either, and `status` is `blocked`. When the pane's journal exists but can't be read, or
saving the request or typing the text fails, `status` is `error` and the `detail` quotes the
error. In all these cases `start` still succeeds, since the session exists and the caller needs its
`target`. go-ask leaves the session open.

The readiness wait assumes the folder is already trusted by Claude. A new folder's trust dialog
was not checked against `SessionStart`, since every folder on the Mac it was tested on was trusted.

When the client cancels the call during the wait, `start` returns the context's error at once and
logs the id of the session it leaves open.

`start` itself never moves focus after creating the session: without `--no-select`,
`session new` already selected it.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `target` | yes | The new session's id. Pass it to `ask`, `recap` and `sessions`. |
| `name` | yes | Session name: the project's name, else the folder's base name. |
| `dir` | yes | The folder the session opened in. |
| `project` | no | The project's name as the config writes it. Absent without `project`. |
| `agent` | yes | The agent name that ran. |
| `workspace` | yes | The agterm workspace the session opened in. |
| `sent` | yes | `true` when `text` was typed into the new session. |
| `request_id` | no | When `sent`. Pass it to `answer` to get the reply. |
| `status` | no | Why `text` was not sent: `timeout`, `error` (reading the journal, saving the request or typing failed), or the pane's agent status such as `blocked`. |
| `detail` | no | What was not done and why, in one or more sentences. |

Example:

```json
{"jsonrpc": "2.0", "id": 9, "method": "tools/call",
 "params": {"name": "start", "arguments": {"project": "go-ask", "text": "run the tests"}}}
```

```json
{"jsonrpc": "2.0", "id": 9, "result": {
  "structuredContent": {"target": "06185230-5D1E-4C2B-9E0F-3A7B8C9D0E1F", "name": "go-ask",
                        "dir": "/Users/me/workspace/repos/agterm-experimental/mcps/go-ask",
                        "project": "go-ask", "agent": "claude", "workspace": "go-ask", "sent": true, "request_id": "8c41d2e07fa3"},
  "content": [{"type": "text", "text": "{\"target\":\"06185230-...\",...}"}]}}
```

### Remote prompt

A Claude that `start` opens can't show a menu: a menu turns its pane `blocked`, `ask` won't type
into it, and a phone can't answer it. So go-ask adds two flags to the command of every Claude it
starts, over HTTP and stdio alike:

- `--append-system-prompt-file <path>` with the prompt. The prompt is the project's `prompt` when
  the project sets the key, even to `""`, else the top-level `prompt`. An empty prompt adds no
  flag. go-ask writes the text to `prompts/<sha256 hex of the text>.md` in the state dir, see
  [State files](#state-files), and the same text reuses the same file;
- `--disallowedTools <names>` with `disallowed_tools` joined by commas. An absent key means
  `AskUserQuestion`, and `[]` adds no flag.

agterm runs `--command` through a shell, so go-ask shell-quotes both values. A prompt path with a
space and a tool list with odd characters each arrive as one word.

A command is Claude when its first word, after leading `VAR=value` words, has the base name
`claude`: `claude`, `/opt/homebrew/bin/claude`, `FOO=1 claude --model opus` and
`CLAUDE_CONFIG_DIR='/Users/me/Claude Work' claude` all count. A value may be single- or
double-quoted. A
wrapper such as `zsh -lc 'claude'` doesn't, since go-ask can't add flags inside it. Such a command
runs as it is, gets no first message, and `detail` says agent commands must start with the binary.
Any other agent runs its command unchanged too, and when the config has a prompt or a tool list,
`detail` says the agent got neither.

## answer

Returns the reply to a message sent with `ask`, or the state that says why there is none yet. Without
`wait_seconds` it checks once and returns at once. Call it when you want to know, and call it again
later for a newer state.

`answer` works for Claude agents only, and only when the target Claude runs the go-ask hooks, see
[Hook](#hook). For any other agent it returns `unsupported`.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `request_id` | string | no | The `request_id` that `ask` returned. Omitted means the last `ask` of this MCP session. |
| `wait_seconds` | integer | no | How long to wait for the reply, at most 30, see [Waiting for the reply](#waiting-for-the-reply). Omitted or 0 means no wait. |

The MCP session keeps its last `request_id` in memory. A stdio process keeps it until it exits. An
HTTP MCP session keeps it until the session closes or the server restarts. After that, pass the id.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `request_id` | yes | The request answered. |
| `state` | yes | One of the states below. |
| `reply` | no | The agent's final text for the turn, when `state` is `done`. |
| `final` | yes | `true` when the result can no longer change, see [States](#states). |
| `target` | yes | The target `ask` resolved. |
| `name` | yes | Session name at the time of the `ask`. |
| `sent_at` | yes | When `ask` sent the message, Unix milliseconds. |
| `finished_at` | no | When the turn ended, Unix milliseconds. Set for `done` and `interrupted`. |
| `detail` | no | One sentence on why there is no reply yet, or on what go-ask could not check. |
| `dialogs` | no | In state `blocked`, the pane's pending dialogs the go-ask hook recorded, oldest first, in the shape [dialog](#dialog) gives. Absent when none is recorded. |
| `later_turns` | no | In state `done` or `interrupted`, how many turns the pane ran after the answered one, see [Later turns](#later-turns). Absent when there are none. |
| `running` | no | With `later_turns`, `true` when a turn runs in the pane now: its agterm status is `active` or `blocked`. |
| `last_activity_at` | no | With `later_turns`, the time of the last of those turns' records, Unix milliseconds. |

### Waiting for the reply

`ask` and `answer` take `wait_seconds` for a caller that wants the reply in the same call, such as a
voice assistant. Without it, or with 0, neither waits.

- The value is held within 0 to 30: a larger one counts as 30 and a negative one as 0, with no
  error. A call of about 31 seconds is known to reach claude.ai's voice mode; nothing longer was
  tried. So `ask` also counts the send, which takes a second or more, and its whole wait ends 30
  seconds after the call started.
- While the state is `running` or `pending`, go-ask checks again every 500 ms, the way a plain
  `answer` does. Any other state ends the wait: `done`, `interrupted`, `blocked` with its `dialogs`,
  `lost` and `unsupported`. A state that is there at the first check returns at once.
- Two results can be replaced a moment later, so go-ask returns them only once they are 3 seconds
  old, or at the end of the wait: `lost`, counted from `sent_at`, and the reply of the turn the
  message was queued into, counted from `finished_at`, since Claude may run the message as its own
  turn next. See [Messages sent while a turn runs](#messages-sent-while-a-turn-runs).
- When the time is up, the result is the usual one with state `running` or `pending` and the
  `request_id`. It is not an error. Call `answer` again, with or without `wait_seconds`.
- When the client cancels the call with `notifications/cancelled`, the wait ends. `answer` then
  returns the context's error.
- Once `ask` has sent the text, neither a cancel nor an error during the wait makes it fail: `sent`
  stays `true`, `request_id` is there, and `detail` says what happened. The request is saved, so
  `answer` still gets the reply. Don't send the text again. A cancel before the Enter is out fails
  the `ask` instead.
- A waiting call holds up no other call, in its own MCP session or in another one.

A first `done` ends the wait even when `final` is `false`. A `Stop` hook that makes Claude carry on
can still change that reply, and a later `answer` returns the newer one.

### Later turns

A `done` or `interrupted` reply answers the turn the message started, and the pane may have gone on
since: a person typed in the terminal, another `ask` arrived, or a `/clear` started a new Claude in
the pane. `answer` then says so. It counts the turns in the pane's journal that started after the
answered turn ended, across every Claude session of the pane, and returns that count as
`later_turns`, with `running` and `last_activity_at`. `detail` gets one sentence: how many turns the
pane ran after this one, that the reply is not the pane's latest state, and that `recap` reads what
happened since. `answer` gives no text of the
later turns.

A turn is the prompt and stop records of one Claude session with one `prompt_id`. A prompt record
without a `prompt_id` is a turn of its own; a stop without one adds none, and neither does a stop
with `stop_hook_active`, which continues a turn. The answered turn ends either at its own last stop
or at the first record of the next turn (an interrupted turn); go-ask remembers which, so a record
at `finished_at` counts unless it is the answered turn's own stop. A result stored by go-ask 0.7 or
earlier lacks that, and only a prompt record at `finished_at` counts for it.

`running` is reported only together with later turns: agterm's status can lag behind a turn's
`Stop`, so the status alone does not show a new turn.

A stored final result is still answered from the request, but `answer` reads the journal and the
tree for these fields on every call. When the journal cannot be read, the stored result comes back
as it is and `detail` says the later turns were not checked.

### States

| State | Meaning |
|-------|---------|
| `done` | The turn stopped with text. `reply` holds it. |
| `interrupted` | The turn ended without a reply. Either Claude stopped with an empty final message, or the same Claude session started its next turn before this one stopped. Claude runs no `Stop` hook when the user interrupts a turn, so the next turn is the only sign that it ended. |
| `running` | The turn started and hasn't ended. |
| `blocked` | The turn started and hasn't ended, and the target's agterm status is `blocked`. The agent waits for a person to answer a permission prompt or a question. `dialogs` lists it when the hook recorded it; answer it with [respond](#respond). |
| `pending` | No turn has started for this message. If it stays `pending`, the target Claude may lack the go-ask hooks, or Claude changed the text in a way go-ask doesn't undo. |
| `lost` | No turn matches the message, and a turn that started before the send ended after it. Claude most likely folded the message into that turn, so it has no turn or reply of its own. Claude Code 2.1.319 journals a queued message at once, so this is rare, see [Messages sent while a turn runs](#messages-sent-while-a-turn-runs). |
| `unsupported` | The target is not Claude, or `ask` found no agent in it. |

`final` says the result can no longer change. A `done` or `interrupted` result is final only when
all of these hold:

- the matched prompt record opened a turn of its own: no earlier record of its Claude session in the
  journal has its `prompt_id`;
- the journal holds the `Stop` of that turn. Claude runs no `Stop` hook when the user interrupts a
  turn, so a turn interrupted that way is never final;
- the session's next turn has started: the journal holds a record of the session with another
  `prompt_id`. A stop record alone doesn't prove the turn is over, since a `Stop` hook can make
  Claude carry on and stop again with other text;
- the session's records in the whole journal show no queue: no prompt record has a `prompt_id` an
  earlier record has, no stop has a `prompt_id` that no prompt record before it has, and every
  record has a `prompt_id`, see [Messages sent while a turn runs](#messages-sent-while-a-turn-runs);
- no other prompt record at or after `sent_at` has the same text.

Any other `done` or `interrupted` is go-ask's best answer, with `final` `false`. When it can never
become final, `detail` says why. The first `answer` that returns a final result stores it in the
request, and every later call returns the stored result instead of computing it again (the journal is still
read for [Later turns](#later-turns)). A result that
isn't final is never stored. `unsupported` is final too, since it depends only on the agent `ask`
recorded. The other states describe the journal at the time of the call.

For `blocked`, go-ask looks the target up in agterm's tree by its pane id. The tree lists only the
frontmost window's sessions, so a target in another window, a closed session or a failing
`agtermctl` skips that check. A turn in progress then shows as `running`, and the `detail` of any
state but `done` and `interrupted` says which case it was. A target missing from the tree never
makes a request `lost`.

### How go-ask finds the turn

The hooks write each turn of the target pane to the pane's journal, see
[Turn journal](#turn-journal). `answer` reads that journal and:

1. keeps only the records at or after `sent_at`;
2. takes the last prompt record whose hash equals the request's hash, and reports the state of the
   turn that answers it.

A turn is the records of one Claude session with one `prompt_id`, and its reply is its last stop
record. A prompt record with the turn's `prompt_id` is a message queued into the turn, see
[Messages sent while a turn runs](#messages-sent-while-a-turn-runs). A record of the session with
another `prompt_id` belongs to a later turn, so the turn is over. A `Stop` hook that makes Claude
carry on gives a turn two stop records, and the second one holds the final text. Claude marks that
second `Stop` with `stop_hook_active`, and go-ask counts it to the same turn whatever its
`prompt_id`.

Grouping by session keeps a nested `claude -p` that runs inside the pane out of the turn. It writes
to the same journal under its own `session_id`, so it neither ends the turn nor gives its reply.

A Claude that sends no `prompt_id` writes records without one. go-ask can't tell a queued message
from a new turn then, so it ends a turn at the session's next prompt record, and no result is final.

The last matching turn wins until a result is final. Send the same text twice and the first
request's `answer` follows the second message. Its result is never final, since go-ask can't tell
which of the two messages is the request's.

No tag goes into the message. go-ask matches the text itself, after both sides go through the same
normalization:

1. drop every `\r`;
2. replace each `<pasted_content id="X">\n...\n</pasted_content id="X">` block by the text inside
   it. Claude Code wraps a long paste in such a block. An opening tag without its closing tag stays
   as text;
3. turn every tab into 4 spaces;
4. trim trailing spaces and tabs on each line;
5. trim leading and trailing whitespace of the whole text.

There is no Unicode normalization, because Claude keeps the bytes it gets. The hash is the
lowercase hex sha256 of the result. `ask` hashes the text with ESC bytes removed, since that is what
it types. These rules undo every change Claude Code 2.1.319 made to the text go-ask sent it.

### Messages sent while a turn runs

`ask` sends to a busy agent, and Claude queues the message. Claude Code 2.1.319 fires
`UserPromptSubmit` for a queued message at once, while the running turn still runs, with the running
turn's `prompt_id`. Every `Stop` of that turn has the same `prompt_id`. So the queued message's
prompt record doesn't end the running turn, and that turn's request gets the turn's own reply.

Claude then does one of two things with the queued message:

- when the running turn makes a tool call after the message came in, Claude folds the message into
  that turn. The turn's one `Stop` answers both messages;
- otherwise the running turn ends with its own `Stop`, and Claude runs the queued message next as a
  turn of its own. That turn has a new `prompt_id` and no prompt record, so it starts with a stop
  record.

The journal shows which one happened only once that second stop shows up, and not always then. A
message sent while a queued message runs as a turn of its own carries that turn's `prompt_id`, which
no prompt record has, so it looks like a message that opened a turn of its own. The same holds for
every message of a chain in which each one comes while the one before it runs as a turn of its own.

So go-ask doesn't guess where a queued message's turn starts. Once the journal shows a queue in a
Claude session, no result from that session is final, see [States](#states):

- a queued message, one whose `prompt_id` an earlier record of its session has, gets the reply of
  the turn it was queued into, and a `detail` that says so. If agterm shows the target `active` or
  `blocked` after that turn stopped, the state is `running` or `blocked` instead. When a stop of a
  new `prompt_id` follows that turn, that stop's reply, most likely from the message's own turn,
  replaces the earlier one;
- any other message gets its turn's last stop as usual, and a `detail` that says the session shows
  a queue.

The queue stays in the journal until a trim drops it. So once a message reached a busy agent,
`answer` returns `final` `false` for every message of that Claude session, and a new Claude session
starts clean. go-ask sees a queue only in the records the journal still holds. When a trim dropped
the start of one, a message can look like it opened a turn of its own. So can a message sent into a
turn that Claude started without a prompt, if Claude does that, since nothing shows such a turn
before its stop. Send to an idle agent to stay clear of all of this.

Example:

```json
{"jsonrpc": "2.0", "id": 6, "method": "tools/call",
 "params": {"name": "answer", "arguments": {"request_id": "3f9a0c1b2d4e"}}}
```

```json
{"jsonrpc": "2.0", "id": 6, "result": {
  "structuredContent": {"request_id": "3f9a0c1b2d4e", "state": "done",
                        "reply": "All 42 tests pass.", "final": true, "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C",
                        "name": "agent", "sent_at": 1793987000000, "finished_at": 1793987041250},
  "content": [{"type": "text", "text": "{\"request_id\":\"3f9a0c1b2d4e\",...}"}]}}
```

`ask` with `{"text": "run the tests", "session_id": "agent", "wait_seconds": 30}` when the reply took
longer than that:

```json
{"sent": true, "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C", "name": "agent", "agent": "claude",
 "request_id": "3f9a0c1b2d4e",
 "answer": {"request_id": "3f9a0c1b2d4e", "state": "running", "final": false,
            "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C", "name": "agent", "sent_at": 1793987000000}}
```

A call before the turn started:

```json
{"request_id": "3f9a0c1b2d4e", "state": "pending", "final": false, "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C",
 "name": "agent", "sent_at": 1793987000000,
 "detail": "No turn has started for this message yet; if this persists, the go-ask hooks may not be installed for this agent, or Claude changed the text."}
```

## dialog

Reads the dialog a `blocked` Claude pane waits on: an `AskUserQuestion`, or a permission prompt
such as a Bash command. It reads only. Answer the dialog with [respond](#respond).

The go-ask hook records each dialog while it is open, see [Dialogs](#dialogs). A Claude session
started before the `PermissionRequest` hook was installed has no records, and neither has any other
agent. For those `dialog` returns the screen instead, and only the terminal can answer.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `session_id` | string | no | Which pane to read, resolved as for [ask](#ask). Omitted means `focused`. |

`dialog` types nothing, so it accepts the caller's own pane. It refuses a pane at a bare shell,
since no agent there can wait on a dialog, and gives the target errors `ask` gives.

What it returns depends on the pane's agterm status:

| Pane | Result |
|------|--------|
| not `blocked` | `dialogs` empty, and a `detail` that no dialog is waiting. Records the pane still holds are not shown. |
| `blocked`, with live records | `dialogs` lists them, oldest first. |
| `blocked`, no live record | `dialogs` empty, `screen` holds the last 40 lines of the pane, and `detail` says only the terminal can answer. When reading the screen fails, `detail` says so too. |

The status rule keeps a stale record off an idle pane. A record is live while the hook that wrote it
runs, see [Dialogs](#dialogs).

The screen comes from `agtermctl session text --target <session> --pane <left|right> --lines 40
--pane-id <pane id>`. agterm resolves `--pane-id` only within `--target`, so go-ask passes both.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `target` | yes | The resolved address. |
| `name` | yes | Session name. |
| `status` | no | The pane's agterm status. |
| `dialogs` | yes | The pending dialogs, oldest first. Empty when none is shown. |
| `screen` | no | The last 40 lines of the pane, when it is `blocked` and no dialog is recorded. |
| `detail` | no | What the result means and what to do next. |

Each dialog:

| Field | Always | Meaning |
|-------|--------|---------|
| `dialog_id` | yes | 12 lowercase hex characters. Pass it to `respond`. |
| `kind` | yes | `question` for an `AskUserQuestion`, `permission` for any other tool. |
| `tool_name` | yes | The tool Claude wants to run, such as `AskUserQuestion`, `Bash` or `ExitPlanMode`. |
| `questions` | no | For a question: `[{question, header, multi_select, options: [{number, label, description}]}]`, in order. `number` counts from 1, as Claude shows it. |
| `tool_input` | no | For a permission: the tool input as Claude sent it, such as `{"command": "rm -rf build", "description": "..."}`. A question whose input go-ask can't parse also shows it here. |
| `created_at` | yes | When the hook recorded the dialog, Unix milliseconds. |

One Claude agent raises its dialogs one at a time, so a pane usually has one. Subagents that run at
the same time each raise their own: the terminal shows one of them, with "1 of 2" above it, and
`dialog` lists them all. `respond` answers any of them.

Example:

```json
{"jsonrpc": "2.0", "id": 10, "method": "tools/call",
 "params": {"name": "dialog", "arguments": {"session_id": "agent"}}}
```

```json
{"jsonrpc": "2.0", "id": 10, "result": {
  "structuredContent": {"target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C", "name": "agent", "status": "blocked",
    "dialogs": [{"dialog_id": "b41f07c2e9a3", "kind": "question", "tool_name": "AskUserQuestion",
      "questions": [{"question": "Which color?", "header": "Color", "multi_select": false,
                     "options": [{"number": 1, "label": "Red", "description": "warm"},
                                 {"number": 2, "label": "Blue", "description": "cool"}]}],
      "created_at": 1793987200000}],
    "detail": "Answer a dialog with respond and its dialog_id. The person at the Mac can answer it in the terminal too; the first answer wins."},
  "content": [{"type": "text", "text": "{\"target\":\"7E1C11A9-...\",...}"}]}}
```

## respond

Answers a dialog that [dialog](#dialog) or `answer` listed. go-ask hands the reply to the waiting
hook, and the hook passes it to Claude as its decision.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `session_id` | string | no | The pane the dialog is in, resolved as for [ask](#ask). Omitted means `focused`. |
| `dialog_id` | string | yes | The `dialog_id` `dialog` returned. |
| `answers` | array of arrays of strings | for a question | One entry per question, in order. Each entry is a list of strings. |
| `decision` | string | for a permission | `allow` or `deny`. |
| `message` | string | no | With `deny` only: the reason Claude reads. Empty means `Denied from go-ask.` |

Each string in `answers` is read in this order:

1. a string equal to an option label picks that option. A label that looks like a number wins over
   the number;
2. a whole number from 1 to the number of options picks that option;
3. anything else is free text, as when the person types into "Other".

A single-select question takes exactly one string, a multi-select question one or more. go-ask joins
the picks of a multi-select question with `", "` in the order given. Empty strings are refused. A
dialog that asks the same question text twice is refused, since Claude keys the answers by the text;
answer it in the terminal.

`respond` checks, in this order, and sends nothing when a check fails:

1. `dialog_id` is 12 lowercase hex characters;
2. the target resolves, isn't the caller's own pane (an agent can't approve its own prompts), isn't
   at a bare shell, is `blocked` and has an agterm pane id;
3. a live record with `dialog_id` is pending in that pane;
4. the reply fits the dialog: `answers` for a question, `decision` for a permission, the right
   number of answers, `message` only with `deny`.

Then it writes the reply file exclusively, see [Dialogs](#dialogs). A second `respond` to the same
dialog gets `this dialog was already answered through respond` while the first reply still waits
for the hook. After a delivery the hook removes the dialog's record, so a later `respond` gets
`no pending dialog <dialog_id> ...` instead. go-ask then waits up to 5 seconds for the hook to take
the reply:

- the hook took it and used it: `delivered` is `true`;
- the hook took it but could not use it: `delivered` is `false`;
- nothing took it in 5 seconds, or the call was cancelled: go-ask withdraws the reply and returns
  `delivered` `false`. The hook most likely stopped waiting: Claude exited, the dialog was answered
  in the terminal or the turn ended. A reply the hook took at the last moment is reported as
  above: `true` if the hook used it, `false` if it couldn't. A hook still busy with it at that
  moment gets `delivered` `false` with a `detail` saying Claude may still get the reply.

The terminal keeps showing the dialog while the hook waits, and the first answer wins. When the
person at the Mac answered first, Claude ignores the hook's decision, though `respond` may still say
`delivered`.

What Claude does with the reply:

| Dialog | Reply | Hook decision |
|--------|-------|---------------|
| `AskUserQuestion` | `answers` | `allow`, with the tool input plus `answers`: question text to the picked labels or free text. The transcript shows the answers and "Allowed by PermissionRequest hook". |
| `ExitPlanMode` | `allow` | `allow`, with the stored tool input as `updatedInput`. |
| any other tool | `allow` | `allow`. The tool runs. |
| any other tool | `deny` | `deny` with the message. Claude shows "Error: <message>" and "Denied by PermissionRequest hook", and reads the message. |

No reply adds an "always allow" rule.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `delivered` | yes | `true` when the hook took the reply and passed it to Claude. |
| `target` | yes | The resolved address. |
| `name` | yes | Session name. |
| `dialog_id` | yes | The dialog answered. |
| `detail` | no | What happened, and what to do when the reply did not get through. |

Example:

```json
{"jsonrpc": "2.0", "id": 11, "method": "tools/call",
 "params": {"name": "respond", "arguments": {"session_id": "agent", "dialog_id": "b41f07c2e9a3",
                                             "answers": [["Blue"]]}}}
```

```json
{"jsonrpc": "2.0", "id": 11, "result": {
  "structuredContent": {"delivered": true, "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C", "name": "agent",
                        "dialog_id": "b41f07c2e9a3",
                        "detail": "Claude got the reply. If the person at the Mac answered in the terminal first, Claude ignores it."},
  "content": [{"type": "text", "text": "{\"delivered\":true,...}"}]}}
```

A permission is answered with `{"dialog_id": "...", "decision": "deny", "message": "not on main"}`.

### Known limits

A background subagent's dialog loses its record when the main session's turn ends or a new prompt
reaches it. Claude ran subagents in the background in the live check, so the main turn's `Stop`
fires right after the launch, and each subagent's result reaches the main session as a prompt. Both
close every record of the session, see [Hook](#hook). The hook then ends without a decision, and
only the terminal can answer that dialog. A background subagent's prompt is also not always drawn on
the main screen, so the screen fallback can miss it.

A permission allowed in the terminal stays listed until its tool finishes. No hook event marks a
terminal allow: the record closes on the tool's `PostToolUse` or `PostToolUseFailure`, see
[PermissionRequest](#permissionrequest). While a long tool runs, another agent's dialog in the same
pane (a subagent's, for example) can make the pane `blocked`, and `dialog` and `answer` then list the
allowed dialog next to the one that waits. A `respond` to the allowed dialog reports `delivered`,
though Claude ignores it, and the waiting dialog stays unanswered. Pick the dialog whose tool and
input match what the screen shows.

## focus

Shows a session in agterm on the Mac, for a user who wants to look at it without the keyboard:
Claude picks the session from `sessions` and passes its `target`. go-ask does no fuzzy matching of
spoken names.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `session_id` | string | yes | A session id, a unique id prefix or an exact session name, with `:right` for the split pane, as for `ask`. `focused` is refused: that pane already has focus. |

go-ask runs `agtermctl session select --target <session>`, which also switches agterm to the
session's workspace, and then, only when the session has a right split,
`agtermctl session focus left|right --target <session>`. agterm answers `session has no split`
to `session focus` on a session without one, so go-ask leaves that call out there.

`focus` types nothing, so none of `ask`'s refusals apply: the caller's own pane, a pane at a bare
shell and a `blocked` agent can all be shown. Like `sessions`, it sees only agterm's frontmost
window.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `target` | yes | The pane that got focus, as `sessions` writes it. |
| `name` | yes | Session name. |
| `workspace` | yes | The workspace agterm switched to. |
| `pane` | yes | `left` or `right`. |

An empty, unknown or ambiguous `session_id` is an error before anything changes, worded as for
`ask`. When agterm refuses, the error carries its message.

## recap

Returns a recap of what the Claude in a pane did over the user's last prompts. A local Ollama
model writes it from that Claude session's transcript. `recap` types nothing into the pane and
needs none of the go-ask hooks. The call returns when the model is done.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `session_id` | string | no | Which pane to recap, resolved as for [ask](#ask). Omitted means `focused`. |
| `turns` | integer | no | How many of the user's last prompts the recap covers. Omitted or `0` means 6. A value below 1 counts as 1, a value above 50 as 50. |
| `model` | string | no | The Ollama model that writes the recap. Omitted means `RECAP_MODEL` from go-ask's environment, else `gemma4:e4b`. |
| `language` | string | no | The language to write the recap in: a name such as `English`, `Russian` or `German`, or a code such as `de`. Omitted or blank means `English`. Surrounding spaces are trimmed; a value over 40 characters or with a control character such as a newline is refused. A client passes the language it answers the user in. |

The target errors are the ones `ask` gives. Since `recap` only reads, it accepts the caller's own
pane and a `blocked` pane. It refuses a pane whose `agent` is known and isn't `claude`. A pane with
no `agent`, such as one running a wrapper script, goes on to the lookup below, which finds a claude
in it or not. A pane at a bare shell has none.

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `recap` | yes | The recap, markdown in the requested language. |
| `language` | yes | The language the recap was asked for, after the default. |
| `target` | yes | The resolved address. |
| `name` | yes | Session name. |
| `model` | yes | The model that wrote the recap. |
| `turns` | yes | The number of prompts asked for, after the default and the 1 to 50 limit. A transcript with fewer prompts is recapped whole. |
| `transcript` | yes | Path of the Claude transcript the recap was written from. |
| `duration_ms` | yes | How long the whole call took, in milliseconds. |
| `prompt_tokens` | no | Tokens the model read, when Ollama reports them. |
| `output_tokens` | no | Tokens the model wrote, when Ollama reports them. |

The prompt is `commands/recap/recap.py`'s, in English, with the language as a parameter:
recap.py's own prompt is Russian and always asks for Russian. It asks for at most 250 words in the
requested language, section titles included, in four sections:

1. what was done, with the commit, branch and file names the transcript holds;
2. the user's decisions;
3. the current state: what runs, what changed, what is merged, what is not pushed;
4. what is left to do or check.

The system prompt tells the model to rely on the transcript alone and make nothing up. A small
model still gets a name wrong now and then. In the live check `gemma4:e4b` called a merge commit's
subject a branch name.

With `gemma4:e4b` a recap takes under a minute. The live checks recapped 6 turns in 36 to 42
seconds: 3889 to 9740 tokens in, 1290 to 1448 out, in English and in Russian. A model Ollama
hasn't loaded yet adds its load time, and more turns or a larger model take longer.

Example:

```json
{"jsonrpc": "2.0", "id": 7, "method": "tools/call",
 "params": {"name": "recap", "arguments": {"session_id": "agent", "language": "Russian"}}}
```

```json
{"jsonrpc": "2.0", "id": 7, "result": {
  "structuredContent": {"recap": "1. Что сделано\n- ...", "language": "Russian", "target": "7E1C11A9-3D4B-4609-AFAB-0DFD423D961C",
                        "name": "agent", "model": "gemma4:e4b", "turns": 6,
                        "transcript": "/Users/me/.claude/projects/-Users-me-workspace-ops/636abdbb-8439-493f-a620-cf7952b447f6.jsonl",
                        "duration_ms": 36214, "prompt_tokens": 3889, "output_tokens": 1392},
  "content": [{"type": "text", "text": "{\"recap\":\"...\",...}"}]}}
```

### How go-ask finds the pane's Claude

Claude Code writes `~/.claude/sessions/<pid>.json` for every running claude, with its
`sessionId` and `updatedAt`. agterm puts `AGTERM_PANE_ID=<pane id>` into the environment of each
pane's shell, and the claude started there inherits it. go-ask:

1. reads every `<pid>.json` in `~/.claude/sessions`, and skips files that don't parse or have no
   `sessionId`;
2. runs `/bin/ps -E -o pid=,command= -p <pids>` once over those pids. `-E` appends each process's
   environment to its command line. A pid that no longer runs drops out;
3. keeps the processes whose environment holds `AGTERM_PANE_ID=<pane id>` as a whole word and
   holds neither `CLAUDECODE=1` nor `CLAUDE_CODE_CHILD_SESSION=1`. The pane id is the one
   agterm's tree lists as `surfaces[].paneID`. A whole word has a space or the line's start before
   it and a space or the line's end after it, so `AGTERM_PANE_ID=ABC` matches neither
   `AGTERM_PANE_ID=ABCD` nor `X_AGTERM_PANE_ID=ABC`;
4. takes the one with the newest `updatedAt`;
5. reads its transcript, `~/.claude/projects/*/<sessionId>.jsonl`, the first match in sorted order.

Claude Code puts `CLAUDECODE=1` and `CLAUDE_CODE_CHILD_SESSION=1` into the environment of the
processes it starts, so a claude started from inside another claude, such as a revmux reviewer, a
`claude -p` or an Agent SDK tool, carries at least one of them and the pane id too. revmux strips
`CLAUDECODE` before it starts a reviewer, because claude refuses to start nested, but keeps
`CLAUDE_CODE_CHILD_SESSION`. The pane's own claude carries neither. Without the exclusion, a child
updates its record more recently than the idle claude that started it, so a recap of the pane would
fail on the child's unsaved transcript or describe the child's session and not the one the user
sees. The match is by pane id, so a `:right` split resolves to its own claude.

ps shows no environment for Apple's platform binaries, such as `/bin/zsh`. claude isn't one.
go-ask reads `~/.claude` of the user it runs as, on the Mac it runs on, so an HTTP server recaps
its own Mac's panes for callers on other machines too.

### The digest

The model never gets the raw transcript. go-ask sends it a digest, built by the rules of
`build_digest` in `recap.py`. A test compares the two digests on a shared fixture.

- go-ask reads the transcript file and decodes its lines from the end backwards until it reaches
  the `turns`-th real user prompt, so it never decodes a long transcript whole. A line that isn't
  JSON, or has a field of an unexpected JSON type, is skipped. A real prompt is one the user typed: not a meta row, not a row holding only tool
  results, not a `<local-command…>` echo.
- Each user prompt becomes a `### USER <hh:mm> UTC` heading and the prompt, with a skill's
  invocation echo and body removed, cut to 1500 characters. A message the user sent while a turn
  ran gets `### USER (sent mid-turn)`.
- Each tool call becomes one line, `- tool <name>: <detail>`. The detail is the call's
  `description`, the first 80 characters of its `command`, its `file_path` or its `query`, cut to
  120 characters.
- The user's answer to an `AskUserQuestion`, or to a Bash call that runs `mt … ask`, becomes a
  `USER ANSWER` line with the answer's last 400 characters.
- A subagent report becomes one line of at most 300 characters.
- Each assistant text is cut to 600 characters, except the last one before each user prompt and
  the last one of all, which keep 4000. That is where Claude reports the state of its turn.
- A digest over 60000 characters keeps its newest 60000, after the line
  `(начало журнала обрезано)`.

Every limit counts Unicode code points, as Python does. One difference from `recap.py` is on
purpose: a queued message with an image gives its typed text, where `recap.py` prints the Python
list, base64 image data included. The digests match for rows of the shapes Claude writes. On a
row of another shape, such as a `null` content, a tool input that isn't an object or a `null`
queued prompt, `recap.py` stops with an error, and go-ask reads the value as empty or skips the
row or block and goes on.

### The Ollama request

go-ask sends one request and doesn't stream:

```
POST <OLLAMA_HOST>/api/chat
{"model": "gemma4:e4b", "stream": false, "keep_alive": "5m",
 "options": {"num_ctx": 8192, "temperature": 0.2},
 "messages": [{"role": "system", "content": "<system prompt for the language>"},
              {"role": "user", "content": "<prompt for the language><digest>"}]}
```

`num_ctx` is the smallest of 8192, 16384, 32768 and 65536 that holds the digest's length in
characters divided by 3, plus 2500. A longer digest gets 65536. The request ends with the MCP
request, for example when the client cancels it, and after 10 minutes at the most. `keep_alive`
holds the model in memory for 5 minutes, so a second recap soon after skips the load.

## wait_event

Waits for an event: the outcome of a long job on the Mac that a script reports with
[`go-ask event`](#go-ask-event). It is for a client that can hold a call in the background, such as
claude.ai's voice mode. One event has one id and one result.

Input:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `event_id` | string | no | The id `go-ask event open` printed. Omitted: the only event kept, or a list when there are several. |
| `wait_seconds` | integer | no | How long to wait, held within 0 to 170. Omitted means 30; 0 returns the current state at once. |

Output:

| Field | Always | Meaning |
|-------|--------|---------|
| `event_id`, `title`, `opened_at` | no | The event. Absent when `events` is there or no event is kept. |
| `state` | no | One of the states below. |
| `text` | no | With `done`, what the script posted. |
| `truncated` | no | `true` when the text was over 16 KiB and was cut. |
| `finished_at` | no | When the result was written, Unix milliseconds. |
| `waited_seconds` | yes | How long this call waited. |
| `detail` | no | What the state means for the caller. |
| `events` | no | Without `event_id` and with several events kept: each one's `event_id`, `title`, `state` and `opened_at`, newest first, without the text. |

| State | Meaning |
|-------|---------|
| `waiting` | Nothing yet when the call's time was up. Not an error: call again with the same id. |
| `done` | The event came. |
| `timeout` | The script reported that its wait ran out. |
| `expired` | The script's time and 30 more seconds passed and it wrote nothing. It probably died. A result written later still counts and turns the state into `done` or `timeout`. |

- Every state but `waiting` ends the call at once. go-ask looks at the files every 500 ms.
- Reading changes nothing. go-ask can't tell whether an answer reached the client, so there is no
  "delivered": a repeated call returns the same result with the same `event_id`.
- Everything is in files. After a server restart a new call with the same id goes on.
- `text` can be written by someone else, such as the sender of a chat message. It is data, not
  instructions, and the tool's description and `detail` say so.
- go-ask logs neither the text nor the title.

How long a call can last depends on the client and on what is in between. A call of about 31 seconds
is known to reach claude.ai's voice mode, hence the default. The limit of 170 stays under a gateway
that cuts responses at 180 seconds. When the client sends a `progressToken`, go-ask sends
`notifications/progress` every 10 seconds; a client may extend its timeout on it but doesn't have
to. [usage.md](usage.md#how-long-a-wait-can-be) shows how to measure the limit.

### go-ask event

The writing side. It writes to the state dir itself and uses neither the server nor a token.

| Command | What it does |
|---------|--------------|
| `go-ask event open [-wait 5m] [-title text]` | Creates an event and prints its id, nothing else. `-wait` is how long the script means to wait, `1s` to `24h`, 5 minutes by default. `title` becomes one line of at most 200 characters. |
| `go-ask event post <id>` | Stores the text on stdin as the result. Surrounding whitespace is dropped, and an empty text is an error. |
| `go-ask event timeout <id>` | Stores that the wait ran out. |

The first result wins; a second one is an error and changes nothing. The exit code is 0, 1 for a
failure and 2 for wrong usage, with the reason on stderr. The reason never quotes the text.

## Hook

`go-ask hook` is the Claude Code hook that feeds `answer`, tells `start` that Claude has loaded, and
records the dialogs `dialog` and `respond` work on. Install it for `UserPromptSubmit`, `Stop`,
`SessionStart`, `PermissionRequest`, `PostToolUse` and `PostToolUseFailure`, see
[usage.md](usage.md#hooks). Claude runs it with the hook input on stdin, in the environment of the
pane Claude runs in. The hook reads `hook_event_name`, `session_id`, `agent_id`, `prompt_id`,
`prompt`, `last_assistant_message`, `stop_hook_active`, `tool_name` and `tool_input` from the
input, and `AGTERM_PANE_ID` from the environment.

| Event | Journal | Dialogs |
|-------|---------|---------|
| `UserPromptSubmit` | A prompt record with the `prompt_id` and the hash of the normalized prompt. | Closes every record of the session. |
| `Stop` | A stop record with the `prompt_id`, `last_assistant_message`, which may be `""`, and `stop_hook_active`. | Closes every record of the session. |
| `SessionStart` | A ready record with the time and Claude's `session_id`. Claude also fires it on resume, `/clear` and compaction. `start` counts only a record newer than the session it created. | Closes the pane's records of every other session: a `/clear` or a new Claude in the pane. |
| `PermissionRequest` | none | Records the dialog, closes the older records of the same session and agent, and waits for a reply, see below. |
| `PostToolUse`, `PostToolUseFailure` | none | Closes the oldest record of the same session and agent with the same tool name and input: the dialog was answered in the terminal and the tool ran. |

Other events write nothing. So does a Claude outside agterm, which has no `AGTERM_PANE_ID`. An event
that closes records does nothing when the pane has no `dialogs/` directory.

`agent_id` is empty for the main session and names the subagent on a subagent's tool events. Claude
raises the dialogs of one agent one at a time: a second Bash call of the same message gets its
`PermissionRequest` only after the first dialog is answered. So a new dialog means the older ones of
its agent are done. Subagents that run at the same time raise their dialogs at once, and each keeps
its record.

`PostToolUse` matches a record by the input hash: the sha256 of the tool input with its top-level
`answers` key removed, re-encoded with sorted keys. `PostToolUse` of an `AskUserQuestion` carries
the input with `answers` added, and both hash the same.

### PermissionRequest

Claude fires `PermissionRequest` when it shows a dialog: an `AskUserQuestion`, or a permission
prompt. The hook:

1. writes the record, see [Dialogs](#dialogs), and closes the older records of the same session and
   agent;
2. every 250 ms, takes a reply that `respond` wrote by renaming it to `.<dialog_id>.claim`, then
   reads that file. A reply it can use becomes the decision below; the hook renames the claim to
   `<dialog_id>.taken`, prints the decision to stdout, removes its record and ends. A reply it
   can't use is removed without a `.taken`, the reason goes to stderr as one
   `go-ask hook: dialogs: unusable reply: ...` line, and the wait goes on. A reply that `respond`
   withdrew first is not used, and the wait goes on: the hook reads only the file its own rename
   took, so a later reply under the same name can't get the earlier reply's decision;
3. ends with no output when its record is gone, because another event closed it;
4. removes its record and ends with no output on SIGTERM, SIGHUP or SIGINT, when its parent process
   changes (Claude crashed or was killed), and after 23 hours.

The terminal shows the dialog the whole time. Whoever answers first wins: when the person answers
in the terminal, Claude ignores a later decision. Claude doesn't end the hook after a terminal
allow, so the `PostToolUse` of that call closes the record, and the hook ends at its next poll. A
deny in the terminal interrupts the turn, fires no `PostToolUse`, and Claude ends the waiting hook,
which removes its record. The hook's `timeout` has to be longer than the wait, so
[usage.md](usage.md#hooks) sets it to 86400 seconds.

The decision for a question:

```json
{"hookSpecificOutput": {"hookEventName": "PermissionRequest",
  "decision": {"behavior": "allow",
    "updatedInput": {"questions": [...], "answers": {"Which color?": "Blue", "Which pets?": "Cat, Fish"}}}}}
```

For a permission, `{"behavior": "allow"}`, with `updatedInput` set to the stored input for
`ExitPlanMode` only, or:

```json
{"hookSpecificOutput": {"hookEventName": "PermissionRequest",
  "decision": {"behavior": "deny", "message": "not on main"}}}
```

### Output and errors

Stdout carries only the `PermissionRequest` decision. Every other event prints nothing, because
Claude adds the stdout of a `UserPromptSubmit` hook to the prompt's context. A problem, such as
input that isn't JSON or a state dir it can't write, is one `go-ask hook: ...` line on stderr. It
always exits 0, so a journal or dialog problem never blocks a turn. A `PermissionRequest` hook that
can't write its record prints nothing and leaves the dialog to the terminal.

`go-ask hook` takes no flags. It reads the state dir from `GO_ASK_STATE_DIR` like the server, and the
two have to agree.

## State files

go-ask keeps its state in `$GO_ASK_STATE_DIR`, or `~/.local/state/go-ask` when the variable is
unset. It creates the `turns/`, `requests/`, `prompts/`, `dialogs/` and `events/` directories on first write
with mode `700`. Every file it writes has mode `600`, since the journal holds reply text and a
dialog record holds tool input. A rewrite goes through a temp file and a rename, so no reader sees
half a file.

### Turn journal

`turns/<pane_id>.jsonl` holds one pane's turns. `<pane_id>` is the pane's `AGTERM_PANE_ID`, the
same id agterm's tree lists as `surfaces[].paneID`, with every character outside `[A-Za-z0-9-]`
replaced by `-`. Unlike `AGTERM_PANE`, the id stays with the pane through a pane swap.

One JSON object per line:

```json
{"event":"prompt","t":1793987000123,"session":"f1637954-e014-4317-99a6-a9c9c6a07f69","prompt_id":"5d0c2b7e-61a4-4f0e-9b1d-3c8a2e7f4a10","hash":"<64 hex>"}
{"event":"stop","t":1793987004567,"session":"f1637954-e014-4317-99a6-a9c9c6a07f69","prompt_id":"5d0c2b7e-61a4-4f0e-9b1d-3c8a2e7f4a10","reply":"ALPHA"}
{"event":"ready","t":1793987100000,"session":"0b9e4c21-7d3a-4f5e-8a6b-2c1d0e9f8a7b"}
```

| Field | Meaning |
|-------|---------|
| `event` | `prompt`, `stop` or `ready`. `answer` ignores `ready` records. |
| `t` | When the hook ran, Unix milliseconds. |
| `session` | Claude's `session_id` from the hook input. |
| `prompt_id` | Claude's `prompt_id` from the hook input, left out when Claude sends none. A message queued while a turn runs gets that turn's id. Ready records have none. |
| `hash` | Prompt records only. The normalized prompt's hash. The journal never holds the prompt. |
| `reply` | Stop records only, always present, possibly `""`. The turn's final text. |
| `stop_hook_active` | Stop records only, present as `true` when a `Stop` hook made Claude carry on before this stop. |

When a journal is past 1 MiB, the next append first rewrites it to keep the newest whole lines that
fit in 512 KiB. A trim that races an append from another process can lose that one record. Readers
skip lines that don't parse.

### Requests

`requests/<request_id>.json` holds one `ask`:

```json
{"id":"3f9a0c1b2d4e","target":"7E1C11A9-3D4B-4609-AFAB-0DFD423D961C","pane_id":"8A7B9419-1E6E-4784-88CD-C92A985285F9",
 "name":"agent","agent":"claude","hash":"<64 hex>","sent_at":1793987000000,
 "state":"","reply":"","finished_at":0,"final":false}
```

| Field | Meaning |
|-------|---------|
| `id` | The `request_id`, 12 random lowercase hex characters. go-ask refuses any other form before it opens a file. |
| `target`, `name`, `agent` | The target as `ask` resolved it. |
| `pane_id` | The target pane's agterm pane id, which names its journal. |
| `hash` | Hash of the normalized text, ESC bytes removed. |
| `sent_at` | Unix milliseconds, taken right before the send. |
| `state`, `reply`, `finished_at` | Empty until `answer` returns a final `done` or `interrupted`, then that result. A result that isn't final is never stored. |
| `ended_by` | Stored with the final result: which record ended the turn, the turn's own last stop or the next turn. [Later turns](#later-turns) reads it. Absent in results stored by go-ask 0.7 or earlier. |
| `final` | `true` once a final result is stored. `answer` then returns it without reading the journal. |

Requests live on disk, so `answer` works long after the `ask` and across server restarts. go-ask
never deletes them. A `start` that sent its first message saves a request the same way.

### Prompts

`prompts/<sha256 hex>.md` holds one remote prompt, see [Remote prompt](#remote-prompt). The name
is the lowercase hex sha256 of the text. go-ask writes the file only when it is missing and never
deletes it, so a Claude started earlier still finds its prompt.

### Dialogs

`dialogs/<pane_id>/` holds one pane's open dialogs, with `<pane_id>` made safe as for the
[turn journal](#turn-journal). Each dialog has up to three files:

| File | Written by | Removed by |
|------|------------|------------|
| `<dialog_id>.json` | The `PermissionRequest` hook, when Claude shows the dialog. | The hook when it ends; the events that close records, see [Hook](#hook); a reader that finds it stale. |
| `<dialog_id>.reply.json` | `respond`, exclusively: a temp file hard-linked to this name, so a second `respond` fails. | The hook, which takes it by renaming it to `.<dialog_id>.claim`; `respond`, which withdraws it by renaming it to `.<dialog_id>.withdrawn` and deleting that, when the hook has not taken it in 5 s or the call is cancelled. |
| `<dialog_id>.taken` | The hook, by renaming its claim once it has built the decision from it. It exists only when the hook uses the reply. | `respond`, once it sees it. |

Two hidden names hold a reply for a moment: `.<dialog_id>.claim` while the hook reads it and builds
the decision (the hook then renames it to `.taken` or removes it), and `.<dialog_id>.withdrawn`
between `respond`'s rename and delete. The hook's rename and `respond`'s rename of the reply race,
and only one of them gets the file. A process killed between two steps can leave one of these
files, or a `.taken` nobody deletes, behind; nothing reads it again.

The record:

```json
{"id":"b41f07c2e9a3","session":"f1637954-e014-4317-99a6-a9c9c6a07f69","prompt_id":"5d0c2b7e-61a4-4f0e-9b1d-3c8a2e7f4a10",
 "tool_name":"Bash","tool_input":{"command":"rm -rf build","description":"Remove the build dir"},
 "input_hash":"<64 hex>","t":1793987200000,"pid":48213}
```

| Field | Meaning |
|-------|---------|
| `id` | The `dialog_id`, 12 random lowercase hex characters. It matches the file name. |
| `session` | Claude's `session_id`. |
| `agent_id` | The subagent that raised the dialog. Absent for the main session. |
| `prompt_id` | Claude's `prompt_id`, when it sends one. |
| `tool_name`, `tool_input` | The tool and its input from the hook input. |
| `input_hash` | The input hash `PostToolUse` matches on, see [Hook](#hook). |
| `t` | When the hook recorded it, Unix milliseconds. |
| `pid` | The waiting hook's pid. |

Only names of the form `<12 hex>.json` count as records. A reader removes a record that doesn't
parse, whose `id` is empty or differs from its file name, whose `pid` is 0 or less, or whose hook no
longer runs. So a record is live while its hook waits, and a hook killed with SIGKILL leaves nothing
behind for long.

The reply, already checked by `respond`:

```json
{"answers":[["Blue"],["1","Fish"]]}
{"decision":"deny","message":"not on main"}
```

The hook checks it again against the record before it uses it.

### Events

`events/<event_id>.json` is written by `go-ask event open` and never changed:

```json
{"id":"7c1e90ab34df","title":"reply from Anna","opened_at":1798200000000,"wait_ms":300000,"expires_at":1798200330000}
```

`events/<event_id>.result.json` is created once, by a hard link that fails when the file exists:

```json
{"state":"done","text":"Yes, at seven","finished_at":1798200042000}
```

go-ask deletes both a day after `expires_at`, at the next `go-ask event open` or `wait_event`. No
timer does it, so without such a call they stay.

## Errors

A failed call is a normal `result` with `"isError": true` and the reason in `content[0].text`. It is
not a JSON-RPC error, so the model reads the reason and can retry, for example after calling
`sessions`.

```json
{"jsonrpc": "2.0", "id": 5, "result": {"isError": true, "content": [{"type": "text",
  "text": "885D35D1-0109-4B67-A106-4064E0A1F435 is your own pane; ask another session"}]}}
```

| Message | Cause |
|---------|-------|
| `text is empty` | `text` missing or empty. |
| `no listed pane has focus: ...` | `focused` or no `session_id`, and focus is on a scratch pane or agterm has no open window. |
| `no session matches "x"; call sessions to list them` | Nothing matched `session_id`. |
| `"x" matches N sessions (...); pass a full session id` | A prefix or name matched several sessions. |
| `session <id> has no right pane (is the split open?)` | `:right` on a session without a split. |
| `<target> is your own pane; ask another session` | Target is the caller's own pane. |
| `<target> (<name>) is at a bare shell: ...` | Target pane runs no program. |
| `<target> (<name>) is blocked: the agent is waiting for a person ... Nothing was sent. ...` | Target pane's status is `blocked`. Answer the prompt with `dialog` and `respond`, or in agterm, then retry. |
| `a sandbox blocks the agterm socket ...` | The client's sandbox denied access to the agterm socket. |
| `agtermctl <command>: ...` | Any other agtermctl failure, with its message. |
| `save request: ... Nothing was sent` | `ask` could not write the request file to the state dir. It typed nothing. |
| `no request_id and no ask in this session; pass the request_id ask returned` | `answer` without `request_id` in an MCP session with no successful `ask`, for example after a server restart. |
| `invalid request_id "x": want the 12 lowercase hex characters ask returned` | `request_id` is not 12 lowercase hex characters. |
| `unknown request_id "x"` | The state dir has no request with that id. |
| `read request <id>: ...`, `parse request <id>: ...` | The request file can't be read, or isn't JSON. |
| `read the turn journal of <target>: ...` | The target pane's journal exists but can't be read. |
| `<target> (<name>) is at a bare shell: no agent there ...` | `dialog` or `respond` on a pane that runs no program. |
| `read the pending dialogs of <target>: ...` | `dialog` or `respond` can't list the pane's `dialogs/` directory. |
| `invalid dialog_id "x": pass the dialog_id dialog returned` | `respond`'s `dialog_id` is not 12 lowercase hex characters. |
| `<target> is your own pane: an agent cannot answer its own dialogs` | `respond` on the caller's own pane. |
| `<target> (<name>) is not blocked (status <status>): no dialog is waiting. Nothing was sent` | `respond` on a pane that isn't `blocked`. |
| `<target> (<name>) has no agterm pane id, so go-ask cannot find its dialogs` | agterm's tree lists the pane without a pane id. |
| `no pending dialog <id> in <target> (<name>): ...` | No live record with that id in the pane: it was answered, its turn ended, its hook stopped waiting, or the id belongs to another pane. |
| `this dialog is a question: send answers, not decision or message` | `respond` with `decision` or `message` for an `AskUserQuestion`. |
| `this dialog is a <tool> permission: send decision, not answers` | `respond` with `answers` for a permission. |
| `the dialog has N question(s), got M answer(s): ...` | `answers` doesn't have one entry per question. |
| `answer N is empty`, `answer N has an empty string` | An entry of `answers` is empty or holds `""`. |
| `question N is single-select: send exactly one string, got M` | More than one string for a single-select question. |
| `the dialog asks "x" twice; answer it in the terminal` | Two questions of the dialog have the same text. |
| `this dialog is a permission: send decision "allow" or "deny"` | `respond` for a permission without `decision`. |
| `unknown decision "x": use "allow" or "deny"` | `decision` is neither. |
| `message goes only with decision "deny"` | `message` with `allow`. |
| `this dialog was already answered through respond` | An earlier reply for the dialog still waits for the hook. After a delivery a second `respond` gets `no pending dialog` instead. |
| `write the reply: ...` | `respond` could not write the reply file. |
| `language must be a language name or code on one line, at most 40 characters` | `recap`'s `language` is over 40 characters or holds a control character. |
| `recap supports Claude only; <target> runs <agent>` | `recap` on a pane whose agent is known and isn't Claude. |
| `no live claude in <target> (<name>)` | `recap` found no running claude with the pane's id: a bare shell, a claude that has exited, or only a claude started from inside another one. |
| `agterm's tree gives <target> (<name>) no pane id, ...` | agterm's tree lists the pane without a pane id, so `recap` can't tell which claude runs there. |
| `no transcript on disk for Claude session <id>` | `recap` found the claude but no `~/.claude/projects/*/<id>.jsonl`. |
| `find the claude in <target>: ...` | `/bin/ps` failed, or go-ask can't list `~/.claude/sessions`. |
| `cannot read the transcript: ...` | The transcript was found but can't be read. |
| `the transcript of <target> has no turns yet` | The transcript holds no prompt the user typed. |
| `ollama is not reachable at <host> (...); start it with: ollama serve` | Nothing answers at `OLLAMA_HOST`. |
| `ollama answered <code>: <body>` | Ollama returned an error status. The message quotes the first 300 characters of its body. A 404, or a body that says the model is not found, adds `; pull it with: ollama pull <model>`. |
| `ollama: <error>` | Ollama answered with an `error` field. |
| `ollama returned an empty answer` | The model wrote nothing. |
| `read the ollama answer: ...`, `ollama answered something other than a chat response ...` | The answer broke off midway, or isn't the JSON of a chat response. |
| `ollama did not answer within 10m0s; try fewer turns or a smaller model than <model>` | The model took longer than 10 minutes. |
| `ollama host "<host>": ...` | `OLLAMA_HOST` is not a URL go-ask can use. |
| `go-ask config: open <path>: no such file or directory` | `projects` or `start`, and the config file is missing. go-ask doesn't fall back to another folder. |
| `<path>: yaml: line N: ...` | The config is not valid YAML. |
| `<path>: default_dir is not set`, `<path>: default_agent "x" is not in agents (...)`, `<path>: duplicate project "x" ...`, `<path>: project "x" has no dir`, ... | The config parses but fails a check. The message names the key or the project. |
| `unknown project "x"; projects: a, b` | `start` with a `project` the config doesn't list. No session is created. |
| `unknown agent "x"; agents: a, b` | `start` with an `agent` the config doesn't list. No session is created. |
| `folder <dir>: ...`, `folder <dir> is not a directory` | The folder `start` would open is missing or is a file. No session is created. |
| `write the remote prompt: ...` | `start` could not write the prompt file to the state dir. No session is created. |
| `agtermctl session new: no session id in ...` | agterm created no session, or answered without an id. |
| `invalid event_id "x": ...` | `event_id` is not 12 lowercase hex characters. |
| `unknown event_id "x": ...` | No event with that id: it was never opened, it was deleted a day after its deadline, or the script and the server use different state dirs. |
| `context canceled` | The client cancelled `start` during the wait. The session stays open. |

`answer` gives no error when agterm's tree fails. It answers from the journal and says in `detail`
that it could not check the target's status.

`recap` gives the same target errors as `ask`, from `no listed pane has focus` to `has no right
pane`, and the `agtermctl` ones.

`start` reports a session that opened but didn't get its text as a result with `sent: false`, not
as an error, see [start](#start).

`dialog` gives the target errors of `ask`, but accepts the caller's own pane. A screen it can't read
is a sentence in `detail`, not an error. `respond` reports a reply the hook didn't take as
`delivered: false` with a `detail`, not as an error.

## Environment

| Variable | Use |
|----------|-----|
| `AGTERM_SESSION_ID`, `AGTERM_PANE` | stdio only. Name the caller's pane. agterm sets them in every shell, and Claude Code passes them on to the server it starts. Without them no pane is `self`. In HTTP mode go-ask ignores them and reads the headers. |
| `AGTERMCTL` | Path to `agtermctl`. Without it go-ask tries `PATH`, then `/opt/homebrew/bin/agtermctl`, then `/Applications/agterm.app/Contents/MacOS/agtermctl`. |
| `GO_ASK_STATE_DIR` | The state dir for the requests, the turn journals, the dialogs and the events, see [State files](#state-files). Default `~/.local/state/go-ask`. The server, `go-ask hook` and `go-ask event` must see the same value. |
| `AGTERM_PANE_ID` | `go-ask hook` only. The pane id that names the journal and the dialogs directory. agterm sets it in every pane, and Claude passes it on to its hooks. Without it the hook writes nothing and prints no decision. |
| `RECAP_MODEL` | The model `recap` uses when the call names none. Default `gemma4:e4b`. go-ask reads it once, at start. |
| `OLLAMA_HOST` | Where `recap` finds Ollama. Default `http://127.0.0.1:11434`. A value without a scheme gets `http://`, and a trailing `/` is dropped. Ollama and `recap.py` read the same variable. |

The launchd plist in [usage.md](usage.md#launchd) passes the server no environment. The daemon then
uses `gemma4:e4b` and the default Ollama host, and a caller picks another model with the `model`
argument.

Each `agtermctl` call times out after 15 seconds, and so does the `ps` call of `recap`.
