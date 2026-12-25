# Using go-ask

## Install

Build the binary first:

```sh
cd mcps/go-ask
go build -o ~/.local/bin/go-ask .
```

Then register it with Claude Code in one of two modes. Use one, not both: two registrations give
Claude two copies of each tool.

### stdio

Claude Code starts its own go-ask process for every session.

```sh
claude mcp add -s user go-ask -- ~/.local/bin/go-ask
```

A running session keeps the old binary after a rebuild until `/mcp` reconnects it.

### HTTP

One go-ask process serves every session. Start it:

```sh
go-ask -http                      # http://127.0.0.1:7275/mcp
go-ask -http -addr 127.0.0.1:9000 # another port
```

Register it with headers that tell go-ask which pane the caller sits in:

```sh
claude mcp add --transport http -s user go-ask http://127.0.0.1:7275/mcp \
  --header 'X-Agterm-Session-Id: ${AGTERM_SESSION_ID:-}' \
  --header 'X-Agterm-Pane: ${AGTERM_PANE:-}'
```

Keep the single quotes, so Claude Code expands the variables in each session and not your shell
once. With `:-` a Claude session outside agterm sends empty headers and still connects, with no pane
as `self`. `claude mcp get` prints the headers without `:-`, the config keeps it.

Restart the server after a rebuild. The restart ends every MCP session, and a Claude session may
need `/mcp` to reconnect.

### HTTP from other machines

go-ask only listens on loopback unless it has a token. Make one:

```sh
mkdir -p ~/.config/go-ask
openssl rand -hex 32 > ~/.config/go-ask/token
chmod 600 ~/.config/go-ask/token
```

Listen on the VPN address, or on `0.0.0.0` for every interface:

```sh
go-ask -http -addr 10.0.0.2:7275 -token-file ~/.config/go-ask/token
```

macOS may ask once whether go-ask can accept incoming connections.

On the other machine, register the server with the token. Copy the token over a channel you trust,
such as `scp`:

```sh
claude mcp add --transport http -s user go-ask http://10.0.0.2:7275/mcp \
  --header "Authorization: Bearer $(cat ~/.config/go-ask/token)"
```

Double quotes here, so your shell puts the token into the config once. The pane headers are left out
on purpose: the other machine's agterm session ids never match a session on this Mac.

Claude Code on this Mac can use the same server. It needs the token too, and keeps the pane headers:

```sh
claude mcp add --transport http -s user go-ask http://10.0.0.2:7275/mcp \
  --header "Authorization: Bearer $(cat ~/.config/go-ask/token)" \
  --header 'X-Agterm-Session-Id: ${AGTERM_SESSION_ID:-}' \
  --header 'X-Agterm-Pane: ${AGTERM_PANE:-}'
```

With a wrong token `claude mcp get go-ask` says `Server rejected the configured Authorization header
(HTTP 401)`.

An SSH tunnel needs no token and no open port. On the other machine:

```sh
ssh -N -L 7275:127.0.0.1:7275 me@10.0.0.2
```

It then registers `http://127.0.0.1:7275/mcp` as if the server ran there.

### launchd

To keep the HTTP server running, give it to launchd. Save this as
`~/Library/LaunchAgents/com.rashpile.go-ask.plist`. For other machines, add `-addr 10.0.0.2:7275`
and `-token-file /Users/me/.config/go-ask/token` to `ProgramArguments`, one `<string>` per
word:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.rashpile.go-ask</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/me/.local/bin/go-ask</string>
    <string>-http</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>/Users/me/Library/Logs/go-ask.log</string>
</dict>
</plist>
```

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.rashpile.go-ask.plist
launchctl kickstart -k gui/$(id -u)/com.rashpile.go-ask   # restart after a rebuild
launchctl bootout gui/$(id -u)/com.rashpile.go-ask        # stop and unload
```

agtermctl finds the agterm socket without any env, so launchd needs none.

### Config

`projects` and `start` read `~/.config/goask/config.yaml`. go-ask needs no config for the other
tools. Without the file, `projects` and `start` fail and name the path. Write it on the Mac where
the agents run:

```yaml
default_dir: ~/workspace/repos
default_agent: claude
default_workspace: go-ask # optional; this is the default
agents:                 # name -> command line agterm runs as the session's process
  claude: claude
  codex: codex
prompt: |               # optional: appended to Claude's system prompt on every start
  You are driven remotely: by another agent, or by a person by voice from a phone.
  Do not use AskUserQuestion or any other tool that shows a menu. Ask questions as
  plain text in your reply and stop.
disallowed_tools: [AskUserQuestion]   # optional; this is the default; [] turns it off
projects:
  - name: go-ask
    dir: ~/workspace/repos/agterm-experimental/mcps/go-ask
  - name: other-project
    dir: ~/workspace/repos/other-project
    agent: codex        # optional: this project's default agent
    workspace: llms     # optional: the agterm workspace start opens it in
  - name: scratch
    dir: ~/tmp/scratch
    prompt: ""          # optional: this project's own prompt; "" turns it off here
```

| Key | Required | Meaning |
|-----|----------|---------|
| `default_dir` | yes | The folder `start` opens without a project. |
| `default_agent` | yes | The agent `start` runs when neither the call nor the project names one. Must be in `agents`. |
| `default_workspace` | no | The agterm workspace `start` opens a session in when the project names none, or without a project. Absent or blank means `go-ask`. |
| `agents` | yes | Agent names and the command line agterm runs for each. A caller passes the name only. |
| `prompt` | no | Text added to the system prompt of every Claude `start` opens. |
| `disallowed_tools` | no | Tools switched off in every Claude `start` opens. Absent means `[AskUserQuestion]`, `[]` means none. |
| `projects` | no | The projects `start` can open: `name` and `dir`, with an optional `agent`, `workspace` and `prompt` of their own. A project's `workspace` is the agterm workspace its sessions open in; agterm creates it the first time. A project's `prompt` replaces the top-level one, and `""` turns it off for that project. |

A `~` at the start of a path is the home folder. Every other path must be absolute. Project names
match ignoring case and surrounding spaces, so two names that differ only in case are an error.

go-ask reads the file on every call, so an edit applies at once, with no daemon restart. A file
that doesn't parse or check fails both tools with the file name and the problem, and the next call
after a fix works. go-ask checks that a project's `dir` exists only when `start` opens it, so one
stale entry doesn't break the rest.

The prompt and the tool list apply to Claude only, and only when the agent's command starts with
the `claude` binary, `VAR=value` words aside: `claude --model opus` counts, `zsh -lc 'claude'` does
not. A Claude opened through a wrapper gets neither, and `start` gives it no first message.

### Hooks

`answer` reads the replies from a journal that the target Claude writes through two hooks. A third
one, on `SessionStart`, tells `start` when a Claude it opened has loaded. Three more let `dialog`
and `respond` read and answer a question or a permission prompt. Install them on the Mac where the
agents run. The machine that only calls go-ask needs no hooks.

Add `go-ask hook` to `UserPromptSubmit`, `Stop`, `SessionStart`, `PermissionRequest`,
`PostToolUse` and `PostToolUseFailure` in `~/.claude/settings.json`, with the binary's absolute
path:

```json
{"hooks": {
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "/Users/me/.local/bin/go-ask hook"}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "/Users/me/.local/bin/go-ask hook"}]}],
  "SessionStart": [{"hooks": [{"type": "command", "command": "/Users/me/.local/bin/go-ask hook"}]}],
  "PermissionRequest": [{"matcher": "*", "hooks": [{"type": "command", "command": "/Users/me/.local/bin/go-ask hook", "timeout": 86400}]}],
  "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "/Users/me/.local/bin/go-ask hook"}]}],
  "PostToolUseFailure": [{"matcher": "*", "hooks": [{"type": "command", "command": "/Users/me/.local/bin/go-ask hook"}]}]
}}
```

Without the `SessionStart` hook `start` still opens the session, but it never sends `text`: it
waits 30 seconds for the `ready` record and returns `status: "timeout"`.

The `PermissionRequest` hook runs for as long as the dialog is open, waiting for `respond`. Claude
stops a hook at its `timeout`, so keep `"timeout": 86400`. The hook gives up on its own after 23
hours and leaves the dialog to the terminal. `PostToolUse` and `PostToolUseFailure` close the
record when the dialog was answered in the terminal. Without them the hook of such a dialog keeps
waiting until the agent's next dialog or the end of the turn.

Most settings already have hooks for these events. Add each `{"hooks": [...]}` object to the
event's existing array, beside the entries there, and keep the rest of the file as it is.

Restart running Claude sessions to load the hooks. A session that started before you added them
writes no journal, and `answer` stays `pending` for messages sent to it. A session started before
the `PermissionRequest` hook records no dialogs: `dialog` shows its screen, and only the terminal
can answer it.

The hook never fails a turn and does nothing outside agterm. It prints nothing, except on
`PermissionRequest`: there it prints the decision `respond` sent, which Claude takes as the answer
to the dialog. It writes to `~/.local/state/go-ask/turns/` and `~/.local/state/go-ask/dialogs/`. If
the server runs with `GO_ASK_STATE_DIR`, put the same variable in front of the hook command:

```json
{"type": "command", "command": "GO_ASK_STATE_DIR=/path/to/state /Users/me/.local/bin/go-ask hook"}
```

### Ollama for recap

`recap` has a local model write the summary, so it needs [Ollama](https://ollama.com) running on
the Mac where go-ask runs, with the model pulled:

```sh
ollama pull gemma4:e4b
```

go-ask looks for Ollama at `http://127.0.0.1:11434`, or at `OLLAMA_HOST` when set. Another model
goes in the call's `model` argument, or in `RECAP_MODEL` for every call. The launchd plist above
passes go-ask no environment, so for the daemon use the `model` argument.

`recap` needs no hooks. It finds the pane's claude through `ps` and reads the transcript Claude Code
keeps in `~/.claude/projects`.

A recap takes up to about a minute. If Claude Code cuts the call off, raise `MCP_TOOL_TIMEOUT`, in
milliseconds, in the environment Claude starts with. Codex stops waiting for an MCP tool after
`tool_timeout_sec`, 60 seconds by default, and a recap can take longer. If you register go-ask in
Codex, raise it in go-ask's table in `~/.codex/config.toml`:

```toml
[mcp_servers.go-ask]
# command or url as you registered it
tool_timeout_sec = 180
```

### Check and remove

`claude mcp get go-ask` should say `✔ Connected`. Remove it with `claude mcp remove go-ask -s user`.

## From Claude

Start a new Claude session in agterm, or reconnect in `/mcp`. Then ask in plain words, and Claude
picks the tool:

> show the agents in agterm

Claude calls `sessions` with `agents: true` and lists each pane's name, workspace, agent and target.

> send to sh:kobo: "run the tests and tell me what failed"

> tell the agent in the right pane of sh:pako-channels to check the last commit

A session can be named by its exact name, its id or a unique id prefix. Add `:right` for the split
pane. Leave the target out and the message goes to the pane that has focus in agterm:

> send "check the build" to the agent I'm looking at

That helps a Claude on another machine or in a background session. A Claude you are looking at
holds the focus itself, so go-ask refuses to send it its own message.

`ask` returns as soon as the message is sent, and Claude carries on with your conversation. When you
want the reply, ask for it:

> what did sh:kobo answer?

> is the agent in sh:kobo done with the tests?

Claude calls `answer` once, with the `request_id` its `ask` got back, or with none for the last
`ask` of its MCP session. By default `answer` returns at once with the current state. Ask
again later if the reply isn't there yet. After go-ask restarts, Claude has to pass
the `request_id`. It still has it from the `ask` result.

To get the reply in the same call, let Claude wait for it:

> ask sh:kobo which branch it is on and wait for the answer

Claude passes `wait_seconds` to `ask`, or to `answer` for a message already sent:

```json
{"text": "which branch are you on?", "session_id": "sh:kobo", "wait_seconds": 30}
{"request_id": "3f9a0c1b2d4e", "wait_seconds": 30}
```

The call returns as soon as the reply is there or the agent is `blocked`, and after 30 seconds at the
latest. A larger number counts as 30. If the agent still works by then, the state is `running` or
`pending`, and Claude can call `answer` again. The message is sent once, whatever happens to the wait.
This suits a voice conversation on the phone: claude.ai's voice mode moves a call to the background
after about 10 seconds, so you keep talking while it waits. For a long task leave the wait out and
ask later.

The state tells you where the message is:

| State | What it means |
|-------|---------------|
| `done` | The agent finished the turn. Claude shows you its reply. |
| `running` | The agent is still working on the message. Check again later. |
| `blocked` | The agent waits for someone to answer a permission prompt or a question. `dialogs` in the result shows it; answer it with `respond`, or in agterm. |
| `pending` | The agent hasn't started on the message. If it stays that way, the target Claude may lack the hooks or may have started before you added them. |
| `interrupted` | The turn ended without a reply, for example after Esc. Send the message again if you still need it. |
| `lost` | The message went into a turn the agent was already running, so it has no reply of its own. Read the answer in the session. |
| `unsupported` | The target is not Claude. |

The reply can still change until the agent starts its next turn, for example when a Stop hook makes
Claude carry on. `final` in the result says it no longer can, and go-ask then keeps that result.
Send the same text twice, and `answer` for the first message follows the newer one and never says
`final`.

`answer` supports Claude only for now. For Pi, codex and the other agents it returns
`unsupported`, and you read the reply in their session.

When an agent is `blocked`, ask what it waits on:

> what is sh:kobo asking?

> the agent I'm looking at is stuck on a prompt, show it to me

Claude calls `dialog` and reads you the question with its numbered options, or the command a
permission prompt asks about. Then answer in plain words:

> tell it Blue, and for the second question 1 and 3

> allow it

> deny it and say: not on main, use a branch

Claude calls `respond` with the `dialog_id` from `dialog`, for example:

```json
{"session_id": "sh:kobo", "dialog_id": "b41f07c2e9a3", "answers": [["Blue"], ["1", "3"]]}
{"session_id": "sh:kobo", "dialog_id": "5e0d9a1c7b24", "decision": "allow"}
{"session_id": "sh:kobo", "dialog_id": "5e0d9a1c7b24", "decision": "deny", "message": "not on main, use a branch"}
```

An answer can be an option's label, its number or your own text, which Claude takes as typed into
"Other". `delivered: true` means Claude got it. The dialog stays on the Mac's screen meanwhile, and
whoever answers first, you through `respond` or someone at the Mac, wins.

`dialog` and `respond` need the hooks above, and work for Claude sessions started after you added
the `PermissionRequest` hook. For an older session, or another agent, `dialog` returns the last 40
lines of its screen, and only the terminal can answer.

To look at a session on the Mac without the keyboard, say which one, in any words:

> show me the kobo session

Claude calls `sessions`, picks the pane you mean from its name, workspace and folder, and passes
its `target` to `focus`. agterm switches to that session's workspace and selects it. `focus` types
nothing, so it also shows an agent waiting on a permission prompt.

To catch up on another session without opening it, ask for a recap:

> what has sh:kobo been doing?

> recap the last 10 turns of the agent in the right pane of sh:pako-channels

Claude calls `recap` and waits for it, for example with these arguments:

```json
{"session_id": "sh:kobo"}
{"session_id": "sh:pako-channels:right", "turns": 10}
{"session_id": "sh:kobo", "language": "Russian"}
```

Without a target it recaps the pane that has focus in agterm. The recap is markdown in the
`language` the call names, English by default, at most about 250 words, in four sections: what was done, your decisions, the current state with what
isn't pushed or merged, and what is left. It covers your last 6 prompts in that session unless you
name another number, at most 50. `recap` works on Claude panes only, your own pane included, since
it types nothing.

To open a new session in a project from the config, ask for it by the project's name:

> what projects can you start?

> start a session in go-ask and tell it to run the tests

Claude calls `projects`, then `start`:

```json
{"project": "go-ask", "text": "run the tests"}
{"project": "other-project", "agent": "claude"}
{}
```

The last one opens the default folder with the default agent. With `text`, `start` waits until the
new Claude has loaded, up to 30 seconds, then sends the text as `ask` does and returns its
`request_id`, so `answer` gets the reply. Without `text` it returns as soon as the session is
open. Other agents get the session but not the text: send it with `ask` once they are ready.

A Claude that `start` opens is told it is driven remotely, by the config's `prompt`, and has
`AskUserQuestion` switched off. It asks its questions in plain text, so its pane never turns
`blocked` on a menu that a phone can't answer.

For a caller on another machine, `start` selects the new session in agterm and `ask` brings its
target into view, so you see on the Mac what the phone drives. A Claude in agterm, over stdio or over HTTP with its
session header, counts as local: its `ask` and `start` leave the focus where it is. `focus: true` or
`focus: false` in the call overrides either default.

Claude asks permission for each tool the first time. To stop the prompts, add the tools to
`permissions.allow` in `~/.claude/settings.json`:

```json
{"permissions": {"allow": ["mcp__go-ask__sessions", "mcp__go-ask__ask", "mcp__go-ask__answer", "mcp__go-ask__recap",
                           "mcp__go-ask__projects", "mcp__go-ask__start", "mcp__go-ask__focus",
                           "mcp__go-ask__dialog", "mcp__go-ask__wait_event"]}}
```

`respond` approves other agents' tool calls, so it is left out of the list above: Claude asks you
before each one. Add `mcp__go-ask__respond` only if you want Claude to answer without asking.

## Events

`answer` waits for an agent's turn. An event is for everything that ends later, after the turn: a
reply in Telegram, a build, a deploy. The agent opens the event, starts a script in the background
and ends its turn. The client waits with `wait_event`.

For example, you say on the phone:

> ask the diary session to watch for Anna's reply, and tell me when it comes

1. The agent runs `go-ask event open` and starts the script. Without `nohup` and `&` its turn would
   stay open:

   ```sh
   id=$(go-ask event open -wait 5m -title "reply from Anna")
   nohup ./wait-for-file.sh "$id" 300 /tmp/reply.txt >/dev/null 2>&1 &
   echo "event_id: $id"
   ```

2. It answers with the `event_id`, and the assistant calls `wait_event` with it:

   ```json
   {"event_id": "7c1e90ab34df"}
   ```

3. The call moves to the background and returns once the script has written. In state `waiting` the
   assistant calls again.

The script waits, then posts what came or the timeout. This one waits for a file; replace the test
and the text with your own:

```sh
#!/bin/bash
# wait-for-file.sh <event-id> <seconds> <file>
id=$1 seconds=$2 file=$3
end=$((SECONDS + seconds))
while [ "$SECONDS" -lt "$end" ]; do
  if [ -s "$file" ]; then
    go-ask event post "$id" <"$file"   # the text goes to stdin, never into an argument
    exit
  fi
  sleep 2
done
go-ask event timeout "$id"
```

Give `-wait` the same time the script waits. If the script dies, the event turns `expired` 30
seconds after that time, so nobody waits forever.

- The text goes through stdin because `ps` shows arguments. The title is an argument: keep private
  things out of it.
- An event takes one result. For the next message open a new event.
- Several events can be open. Each `wait_event` call names its own `event_id`, and calls can wait
  side by side.
- Events stay for a day after their deadline and can be read again, so a dropped call loses nothing.
- If the server runs with `GO_ASK_STATE_DIR`, set the same variable for the script.

### How long a wait can be

`wait_event` waits 30 seconds by default, since a call of about 31 seconds is known to reach
claude.ai's voice mode. Nobody has measured a longer one. To find your limit, during a call:

1. Ask an agent to run `go-ask event open -wait 15m -title probe` and tell you the id.
2. Ask the assistant to call `wait_event` with that id and `wait_seconds` 45, and to say what came
   back. Then 60, 90, 120 and 170.
3. State `waiting` with `waited_seconds` means that length works. An error or silence means the
   limit is lower.

Then name the longest that worked when you ask for a wait. go-ask holds a call for at most 170
seconds, and a gateway in between may allow less.

## Things to know

- `ask` doesn't wait for the reply unless the call has `wait_seconds`. The other agent gets the text as a user message and answers in
  its own session. From a Claude agent with the hooks installed, `answer` fetches that reply later.
- A message sent while the agent is in the middle of a turn waits in Claude's queue. go-ask then
  can't be sure which turn answers which message, so from then on no result from that Claude
  session is `final`. The reply is go-ask's best guess, and the `detail` says so. Read the session
  when it matters, and send to an idle agent to avoid it. A new Claude session starts clean.
  [api.md](api.md#messages-sent-while-a-turn-runs) has the details.
- The journal in `~/.local/state/go-ask/turns/` holds the final text of every turn of every hooked
  Claude session in agterm, up to about 1 MiB per pane. Only your user can read it. go-ask never
  deletes the request files in `~/.local/state/go-ask/requests/`.
- `~/.local/state/go-ask/events/` holds the text of each event until about a day after its deadline.
  Only your user can read the files, but every client that may call go-ask can read the events
  through `wait_event`, clients that come through a gateway included.
- go-ask clears the target's input box before typing. A draft left there unsent is lost.
- The text is submitted, so the other agent starts working on it right away.
- go-ask won't send to your own pane, to a pane at a bare shell, or to an agent whose status is
  `blocked`, waiting for someone to answer a permission prompt or a question. Answer it with
  `dialog` and `respond`, or in agterm, then ask again.
- `respond` won't answer the caller's own pane, so an agent can't approve its own prompts. A
  `respond` allow runs the tool as if you pressed Yes at the Mac, with no "always allow" rule.
- A subagent running in the background loses its dialog record when the main session's turn ends
  or the subagent's result arrives there as a new prompt. That dialog can then only be answered in
  the terminal, and the screen fallback may not show it.
- A permission you allow in the terminal stays in `dialog`'s list until its tool finishes, since no
  hook event marks a terminal allow. If another agent in the same pane raises a dialog while that
  tool runs, both are listed. A `respond` to the allowed one reports `delivered` but changes
  nothing, so answer the dialog that matches the screen.
- The dialog records in `~/.local/state/go-ask/dialogs/` hold the tool input of each open dialog,
  such as a Bash command. Only your user can read them, and each goes away when its dialog closes.
- `start` runs only what the config lists: the caller names a project and an agent, and go-ask
  maps them to a folder and a command. A token holder can't start anything else.
- `start` waits for Claude's `SessionStart` hook and assumes the folder is already trusted. A
  trust dialog in a new folder was not checked against that hook. Open a new project's folder in
  Claude once on the Mac before you start it remotely.
- A session `start` opened stays open when the first message wasn't sent, or when the call was
  cancelled during the wait. Close it in agterm if you don't need it.
- `recap` sends a digest of the transcript to Ollama at `OLLAMA_HOST`. With the default host it
  stays on this Mac.
- A small local model writes the recap, and it can get a name wrong. Check commit and branch names
  in the session before you act on them.

## By hand

Pipe JSON-RPC into the stdio binary. This lists the agent panes:

```sh
{ echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"me","version":"0"}}}'
  echo '{"jsonrpc":"2.0","method":"notifications/initialized"}'
  echo '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"sessions","arguments":{"agents":true}}}'
  sleep 1; } | ~/.local/bin/go-ask
```

The `sleep` keeps stdin open until the reply is written. go-ask stops when stdin closes.

Against the HTTP server, `initialize` returns the session id in a header:

```sh
curl -si http://127.0.0.1:7275/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H "X-Agterm-Session-Id: $AGTERM_SESSION_ID" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"me","version":"0"}}}'
```

Later requests send it back as `Mcp-Session-Id`.

The MCP inspector gives the same calls a form in the browser. Pass it the binary for stdio, or
pick Streamable HTTP and enter the URL:

```sh
npx @modelcontextprotocol/inspector ~/.local/bin/go-ask
```

Message formats, schemas and errors are in [api.md](api.md).

## Tests

```sh
go test ./...
```

The tests cover tree parsing, agent detection, target resolution, the refusals, the paste bytes,
the per-session pane over HTTP, the 403s for browser and rebinding requests, the bearer token, the
token file checks and the refusal to listen off loopback without a token. For `answer` they cover
the text normalization with the shapes Claude was seen to send, the journal with its trim and file
modes, `go-ask hook` with good and bad input, the request store, every row of the state rules,
messages queued while a turn runs, Stop hook continuations, when a result becomes final, `ask`
saving its request, and `answer` over stdio and over two HTTP sessions. For `wait_seconds` they cover
the limits, an early reply, the end of the wait, each state that ends it at once, a cancel, an error
after the send, a hanging agtermctl, and other calls served over HTTP during a wait.

For `recap` they cover the digest and its limits, with Cyrillic text at the cut points, and compare
it with the output of `commands/recap/recap.py --digest` on a shared fixture when `python3` is on
`PATH`. They cover the transcript reader with long and broken lines, the prompts for a language,
the Ollama request and each Ollama error against an `httptest` server, and the pane-to-claude
lookup with temp `~/.claude` dirs and a fake `ps`, child claudes with `CLAUDECODE=1` or
`CLAUDE_CODE_CHILD_SESSION=1` included. One test runs the real `/bin/ps` on a helper process. Over
HTTP they cover the targets, a `:right` split, the caller's own pane, the `turns` limits, the
`language` default and refusals, and the errors.

For `projects` and `start` they cover the config: parsing, every check and its message, `~`
expansion, project names in another case or with spaces, the order in which the agent is picked,
a folder that is missing or a file, and the file read again on every call. They cover the remote
prompt file and its modes, which commands count as Claude, the shell quoting of the prompt path and
the tool list, the `ready` record from the `SessionStart` hook, which `answer` ignores, and `start`
with a `ready` record that comes late, comes from before the call or never comes, a foreground that
shows up late, a `blocked` pane, a wrapped Claude, another agent, a cancelled call and the focus
default over stdio and HTTP. For `ask` they cover the focus calls, the default by transport and by
session header, and a failed focus after a good send.

For `wait_event` and `go-ask event` they cover an event that came before, during and after a wait, a
timeout, a dead script, a late result, writers racing for the one result, several waits at once, a
call without an id, a broken connection with a server restart, a log without the text, file modes,
deletion, long texts and progress notifications.

For `dialog` and `respond` they cover the dialog store: its order, stale and invalid records, the
input hash and each way a record is closed. They cover every answer rule and validation error, the
hook decisions, and the `PermissionRequest` hook's wait: a reply taken, a bad reply skipped, a
record closed by another event, a signal, the deadline and a changed parent. Over MCP they cover
each `dialog` branch with the screen fallback, `answer` in state `blocked`, and `respond` delivered,
timed out, claimed at the timeout, already answered and refused. One test runs the hook and
`respond` together and checks the decision Claude would read. Race tests run the hook's claim
against `respond`'s withdraw, and against a second `respond` sent right after a withdraw, and check
that `delivered` matches the reply the hook used.

All of them run against a fake agtermctl, a temp state dir and a fake Ollama, and touch neither
agterm, `~/.local/state` nor `~/.claude`.

One more test runs against the real thing: the built binary over stdio, agterm, the Claude
processes and transcripts in `~/.claude`, and the local Ollama. It has the `live` build tag, so
`go test ./...` doesn't build it. Run it from a pane whose session runs Claude:

```sh
GO_ASK_LIVE_SESSION=$AGTERM_SESSION_ID go test -tags live -run TestRecapLive -v -timeout 10m
```

`GO_ASK_LIVE_LANGUAGE=Russian` asks for another language; without it the recap is in English. It
prints the recap, the transcript path, the token counts, the time and which of the four English
section words it found. It fails only on what doesn't depend on the model's wording: 6 turns, a
model, a `.jsonl` transcript and the language it asked for. A second subtest recaps the focused pane when that pane runs
claude, and skips otherwise.
