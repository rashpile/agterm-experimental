# go-ask

An MCP server in Go that types a message into another agterm session and presses Enter. `ask`
returns once the message is sent. From a Claude agent, `answer` gets the reply later, and either of
them can wait up to 30 seconds for it with `wait_seconds`. `recap` sums up what the Claude in a pane has been doing. `dialog` reads the question or permission prompt a
Claude waits on, and `respond` answers it. `start` opens a new session in a project from a config
file, so a caller on a phone can begin work that has no session yet. It runs over stdio, or over HTTP with `-http` at
`http://127.0.0.1:7275/mcp`. Other machines can connect with `-addr` and a bearer token from
`-token-file`.

| Tool | Arguments | What it does |
|------|-----------|--------------|
| `sessions` | `agents?: bool` | Lists every session's primary pane and its open right split. `target` is the address for `ask`, `self` marks the caller's own pane, `focused` the pane with focus. `agents=true` keeps only panes running an agent CLI. |
| `ask` | `text`, `session_id?`, `focus?`, `wait_seconds?` | Clears the target's input, pastes `text` as one message and submits it. Returns a `request_id`. `session_id` is an id, a unique id prefix or an exact session name, with `:right` for the split pane. Without it, or with `focused`, the message goes to the pane that has focus in agterm. `focus` brings the target into view in agterm after the send. It is on by default for a remote client, an HTTP client without an agterm session header, and off for local ones. `wait_seconds`, at most 30, also waits for the reply and returns it in `answer`; without it `ask` returns once the text is sent. |
| `answer` | `request_id?`, `wait_seconds?` | Returns the reply to an `ask` sent to a Claude agent, or with the state that says why there is none yet: `running`, `blocked`, `pending`, `interrupted`, `lost` or `unsupported`. It returns at once; with `wait_seconds`, at most 30, it waits while the state is `running` or `pending` and returns as soon as that changes. Without `request_id` it answers the last `ask` of this MCP session. In state `blocked` it also lists the pending dialogs, as `dialog` does. When the pane ran more turns after the answered one, `later_turns` and `detail` say the reply is not the session's latest state. |
| `dialog` | `session_id?` | Reads the dialog a `blocked` Claude pane waits on: an `AskUserQuestion` with numbered options, or a permission prompt with the tool and its input, each with a `dialog_id`. Reads only. When the go-ask hook recorded nothing, returns the last 40 lines of the screen, and only the terminal can answer. `session_id` works as for `ask`, the caller's own pane included. Claude only. |
| `respond` | `session_id?`, `dialog_id`, `answers?`, `decision?`, `message?` | Answers a dialog `dialog` listed. A question takes `answers`, one list of strings per question: an option label, a 1-based option number or free text. A permission takes `decision` `allow` or `deny`, and with `deny` an optional `message`. Waits up to 5 s for the hook to pass the reply to Claude and says whether it did. The person at the Mac can answer in the terminal too; the first answer wins. Refuses the caller's own pane. Claude only. |
| `recap` | `session_id?`, `turns?`, `model?`, `language?` | Returns a markdown recap of the Claude session in a pane over the user's last `turns` prompts, 6 by default: what was done, the user's decisions, the current state, what is left. It is in `language`, English by default. A local Ollama model writes it from the session's transcript in under a minute. `session_id` works as for `ask`. It types nothing, so it accepts the caller's own pane. Claude panes only. |
| `projects` | none | Lists the projects `start` can open, from `~/.config/goask/config.yaml`: name, folder, agent and agterm workspace, plus the defaults and the agent names. Reads the file on every call. |
| `start` | `project?`, `agent?`, `text?`, `focus?` | Opens a new agterm session in a project's folder and agterm workspace (`go-ask` when the project names none), or in the default folder without `project`, running the project's agent or the one `agent` names. The caller passes names only, never a path or a command. With `text`, waits up to 30 s for Claude to load and sends `text` as `ask` does, returning its `request_id`. A Claude it opens gets the config's remote prompt and has `AskUserQuestion` switched off, so it asks in plain text. `focus` selects the new session, with the same default as `ask`. |
| `focus` | `session_id` | Shows a session in agterm on the Mac: selects it, which switches to its workspace, and focuses the named pane of a split session. Types nothing, so any pane works. Claude takes the target from `sessions`; there is no fuzzy name matching. |
| `wait_event` | `event_id?`, `wait_seconds?` | Waits for the outcome of a long job on the Mac, such as a reply in Telegram or the end of a build, and returns as soon as it is there. A script reports it with `go-ask event`. State `done` comes with the `text`, `timeout` means the script waited in vain, `expired` that it wrote nothing by its deadline, `waiting` that the caller should call again. Waits 30 s by default, at most 170. Reading removes nothing, so a call that broke off can be repeated. |

`ask` refuses the caller's own pane, any pane at a bare shell, where the pasted lines would run
as commands, and any agent whose status is `blocked`, where the paste and Enter could answer its
permission prompt. Read that prompt with `dialog`, answer it with `respond`, then `ask` again.

`answer` needs `go-ask hook` installed as Claude's `UserPromptSubmit` and `Stop` hook. The hook
writes each turn of the pane into a journal in `~/.local/state/go-ask`, and `answer` finds the turn
by the message text. `start` needs it for `SessionStart` too: the hook writes a `ready` record when
Claude has loaded, and `start` sends `text` only after it.

`dialog` and `respond` need the same hook on `PermissionRequest`, with a timeout of 86400 s, and on
`PostToolUse` and `PostToolUseFailure`. While a dialog is open, the `PermissionRequest` hook records
it and waits for a reply from `respond`, which it hands to Claude as the hook's decision. The other
two close the record when the person answers in the terminal. A Claude session started before these
hooks were installed gets the screen fallback only.

`wait_event` needs no hooks. An agent runs `go-ask event open` and gets an id, and a script it starts
later runs `go-ask event post <id>` or `go-ask event timeout <id>`. The command writes to the state
dir, so it needs neither the server nor a token. Only this Mac's user can write events; there is no
MCP tool for it.

`recap` needs no hooks, only Ollama running on the same Mac with `gemma4:e4b` pulled, or the model
named in `model` or `RECAP_MODEL`.

## Docs

- [docs/usage.md](docs/usage.md): install in stdio or HTTP mode, access from other machines, launchd, the config for `projects` and `start`, the hooks for `answer`, `start`, `dialog` and `respond`, Ollama for `recap` and the Codex timeout, use from Claude, events with an example script, call by hand, tests.
- [docs/api.md](docs/api.md): transports, the MCP messages, tool schemas, target resolution, the bytes `ask` sends, the `answer` states and matching rules, `dialog` and `respond`, `projects`, `start` and its remote prompt, how `recap` finds a pane's Claude and builds its digest, `wait_event` and `go-ask event`, the hook with its decisions and the state files, errors.
