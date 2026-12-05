# go-ask: read and answer a Claude pane's pending dialog

## Overview

- A Claude pane in agterm status `blocked` waits on a dialog: an `AskUserQuestion` or a permission
  prompt. go-ask (the "Local Agents MCP", `mcps/go-ask/`) can neither show it nor answer it today:
  `ask` refuses blocked panes and `recap` does not show the question.
- Add two tools: `dialog` reads the pending dialog of a pane, `respond` answers it. `answer` in state
  `blocked` also shows the dialog.
- Mechanism: `go-ask hook` also runs on Claude's `PermissionRequest` hook. It records the dialog and
  waits for a reply that `respond` writes; the reply becomes the hook's decision. The terminal dialog
  stays visible meanwhile, and whoever answers first (the person at the Mac or the MCP caller) wins.
- Claude only.
- Design: `~/.local/state/make-task/agterm-experimental-go-ask-read-and-answer-pending-claude-di-20261205-1635/design.md`.

## Context (from discovery)

- files/components involved: `mcps/go-ask/hook.go` (`hookMain`, `hookInput`; today it handles
  `UserPromptSubmit`, `Stop`, `SessionStart` and never writes stdout), `mcps/go-ask/turns.go`
  (`stateDir`, `journalPath`, `unsafePaneID`, `writeFileAtomic`), `mcps/go-ask/main.go` (server,
  `answer`, tool registration, `hook` entry point), `mcps/go-ask/answer.go` (states; `blocked` detail),
  `mcps/go-ask/agterm.go` (`Pane`, `resolveTarget`, `checkSendable`, `agtermctl.run`),
  `mcps/go-ask/requests.go` (`newRequestID`), tests beside each (`hook_test.go` with `runHook`,
  `hookEnv`, `fixedNow`; `http_test.go` with `fakeAgtermctlTrees`, `connect`, `treeJSON`), docs
  `mcps/go-ask/README.md`, `mcps/go-ask/docs/api.md`, `mcps/go-ask/docs/usage.md`.
- related patterns: pure functions over parsed data tested with fixtures; typed MCP handlers
  (`mcp.AddTool`, In/Out structs with `jsonschema` tags), handler errors become `isError` results;
  state files 0600 in 0700 dirs written through `writeFileAtomic`; docs in plain English, no em dashes.
- dependencies: none new (standard library, the existing go-sdk).
- facts measured live on Claude Code 2.1.337 (throwaway agterm session, hooks via `--settings`):
  - `PermissionRequest` fires for `AskUserQuestion` and for permission prompts. Input keys:
    `session_id`, `prompt_id`, `cwd`, `permission_mode`, `hook_event_name`, `tool_name`, `tool_input`,
    `transcript_path`. No `tool_use_id`. AskUserQuestion's `tool_input.questions[]` has `question`,
    `header`, `options[]{label, description}`, `multiSelect`.
  - stdout `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow","updatedInput":{<tool_input>,"answers":{"Which color?":"Blue","Which pets?":"Cat, Fish","Which size?":"Medium please"}}}}}`
    answers it; the transcript shows "Allowed by PermissionRequest hook".
  - the dialog is visible in the terminal while the hook runs; the first answer wins, a later hook
    output is ignored.
  - the hook process is NOT killed when the person answers in the terminal; it gets SIGTERM when
    Claude exits.
  - `PostToolUse` has `tool_name`, `tool_input` (for AskUserQuestion with `answers` added),
    `tool_response`, `tool_use_id`. A denied permission fires neither PostToolUse nor
    PostToolUseFailure.

## Development Approach

- **testing approach**: Regular (code first, then tests, in the same task)
- complete each task fully before moving to the next
- make small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
  - tests are not optional - they are a required part of the checklist
  - write unit tests for new functions/methods
  - write unit tests for modified functions/methods
  - add new test cases for new code paths
  - update existing test cases if behavior changes
  - tests cover both success and error scenarios
- **CRITICAL: all tests must pass before starting next task** - no exceptions
- **CRITICAL: update this plan file when scope changes during implementation**
- run tests after each change: `cd mcps/go-ask && go test ./... && go vet ./...`
- maintain backward compatibility: existing hook events, `ask`, `answer` fields stay as they are

## Testing Strategy

- **unit tests**: required for every task; temp state dir, injected clock, env and poll timing; the
  fake agtermctl from `http_test.go` for the MCP tools (extend its script for `session text`)
- **live check**: Task 6, one throwaway agterm Claude session with the new hook via `--settings`
- no e2e UI tests in this project

## Progress Tracking

- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix
- document issues/blockers with ⚠️ prefix
- update plan if implementation deviates from original scope
- keep plan in sync with actual work done

## Solution Overview

- **Pending-dialog record** per waiting hook under `<state>/dialogs/<safe pane id>/<dialog_id>.json`.
- **Reply handshake and file ownership**: `respond` creates `<dialog_id>.reply.json` exclusively
  (write a temp file, then `os.Link` it to the reply name: an existing reply fails the link, so a
  second `respond` gets "already answered"; the temp is removed either way). The hook takes the reply
  with `os.Rename(reply, .<dialog_id>.claim)`, reads the claim and builds the decision, then renames
  the claim to `<dialog_id>.taken`: `.taken` exists if and only if the hook consumed the reply, and
  the hook reads only the bytes its own rename took. The hook then prints the decision and removes
  only its record. `respond` owns `.taken`: once reply and claim are both gone it reports delivered
  when it sees `.taken` and deletes it. On its timeout or cancel `respond` withdraws the reply with
  `os.Rename(reply, .<dialog_id>.withdrawn)` and deletes that; rename against rename decides who got
  it. ENOENT there means the hook took it: a claim still present is "Claude may still get it",
  otherwise `.taken` decides. A reply the hook cannot use (fails re-validation) is removed by the
  hook with one stderr line, and it keeps waiting.
- **Hook lifecycle**: the `PermissionRequest` hook writes the record and polls. It ends on a reply
  (prints the decision), on its record being removed by another event (no output), on a signal, or
  on its deadline. Since the hook outlives a terminal answer, other events close records:
  `PostToolUse`/`PostToolUseFailure` remove the oldest record of the same session with the same
  `tool_name` and input hash; `Stop` and `UserPromptSubmit` remove every record of that session;
  `SessionStart` removes the pane's records of every other session (a `/clear` or a new Claude in the
  pane). The waiting hook also ends when its parent process changes (`os.Getppid()`; Claude crashed or
  was killed). Readers drop records whose hook pid is dead.
- **Known limits, documented in the tool descriptions and api.md**: a dialog answered in the
  terminal with a deny fires no PostToolUse, so its record stays until the turn ends; if Claude then
  raises another dialog in the same turn, `dialog` lists both, oldest first, and the oldest may
  already be answered (Task 6 measures whether dialogs of one session reach the hook one at a time;
  if they do, a new PermissionRequest closes the older records of its session and this limit goes
  away). Two pending identical calls in one session (same tool, same input): the PostToolUse of the
  one the hook allowed closes the other's record too, and that dialog falls back to the terminal.
  ⚠️ After Task 6 both limits are gone: a terminal deny interrupts the turn and Claude ends the
  waiting hook, which removes its record; one agent's dialogs come one at a time, so a new
  PermissionRequest closes the older records of its session and agent (`closePrevious`); records
  carry `agent_id` and `closeMatching` matches it, so identical calls of two subagents no longer
  close each other's record. The remaining limit: a background subagent's dialog loses its record
  when the main turn's Stop or a new main-session prompt (a subagent's result arrives as one) closes
  the session's records; then only the terminal can answer it.
- **Visibility rule**: `dialog` and `answer` show records only while the pane's agterm status is
  `blocked`, so a record left by a denied permission (which fires no PostToolUse) never shows on an
  idle pane. Blocked with no live record → the last ~40 screen lines instead (read-only fallback).
- **Answers**: one entry per question, in order, each a list of strings; a string equal to an option
  label picks it; else a 1-based option number within range picks that option; anything else is free
  text. Questions with the same text in one dialog are refused (`answers` is keyed by question text). Single-select takes
  exactly one string, multiSelect one or more, joined ", ". `respond` validates before writing.
- **Permissions**: `allow` (with `updatedInput` = stored input only for `ExitPlanMode`) or `deny` with
  a message. No "always allow" rules.

## Technical Details

- `dialogRecord`: `ID` (12 lowercase hex, `newRequestID`), `Session`, ➕ `AgentID` (the input's
  `agent_id`, empty for the main thread; added in Task 6), `PromptID`, `ToolName`,
  `ToolInput json.RawMessage`, `InputHash` (sha256 hex of the tool_input re-marshalled from
  `map[string]any` with key `answers` deleted: Go sorts map keys, so this is canonical), `T` (ms),
  `PID` (hook pid). `InputHash` decodes with `json.Decoder.UseNumber`.
- listing: only names matching `^[0-9a-f]{12}\.json$` are records; a record with an empty `ID`, an
  `ID` that differs from its file name or `PID <= 0` is invalid and removed.
- dir: `dialogsDir(dir, paneID) = <dir>/dialogs/<unsafePaneID-replaced pane id>`; files 0600, dir 0700,
  all writes through `writeFileAtomic`.
- `dialogReply` (the reply file): `{"answers": [[...], ...]}` or `{"decision": "allow"|"deny",
  "message": "..."}`, already validated; the hook still re-checks it against the record and ignores
  (removes) a reply it cannot use.
- hook output (PermissionRequest only): `{"hookSpecificOutput":{"hookEventName":"PermissionRequest",
  "decision":{"behavior":"allow","updatedInput":{...}}}}` or `{"behavior":"deny","message":"..."}`.
- hook timing: poll every 250 ms; deadline 23 h (the docs configure the hook `timeout` as 86400 s);
  both injectable for tests, as is `ppid func() int`. Signals SIGTERM, SIGHUP, SIGINT end the wait and remove the record.
- `hookMain` gains a stdout `io.Writer` parameter (only the PermissionRequest decision goes there).
- MCP:
  - `dialog(session_id?)` → `{target, name, status, dialogs: [{dialog_id, kind: question|permission,
    tool_name, questions?: [{question, header, multi_select, options: [{number, label, description}]}],
    tool_input?: <raw JSON for permissions>, created_at}], screen?, detail?}`. Target resolution as
    `ask` (`focused` default), but the caller's own pane is allowed; a bare shell is refused.
  - `respond(session_id?, dialog_id, answers?, decision?, message?)` → `{delivered, target, name,
    dialog_id, detail?}`; waits up to 5 s (injectable) for `.taken`.
  - `answer`: when `state` is `blocked`, adds `dialogs` (same shape) and changes the blocked detail to
    point at `dialog`/`respond`.
  - `checkSendable`'s blocked error points at `dialog` and `respond`.
- screen fallback: `agtermctl session text --pane-id <paneID> --lines 40` (through `agtermctl.run`,
  which adds `--json`; read the text field of the result; check the field name against a real
  `agtermctl session text --json` call first).
  ⚠️ checked live: the result is `{"text": "...", "pane": "left"}`; `--pane-id` alone fails with
  "unknown pane id" for a pane outside the active session (it resolves only within `--target`), so
  the call is `session text --target <session> --pane <left|right> --lines 40 --pane-id <paneID>`.
- version 0.7.0.

## What Goes Where

- **Implementation Steps**: code, tests, docs in `mcps/go-ask/`.
- **Post-Completion**: install the hook into `~/.claude/settings.json`, rebuild and restart the daemon
  (`local/go-ask-daemon.sh build`), restart Claude sessions that should be answerable.

## Implementation Steps

### Task 1: Pending-dialog store

**Files:**
- Create: `mcps/go-ask/dialogs.go`
- Create: `mcps/go-ask/dialogs_test.go`

- [x] add `dialogRecord`, `dialogsDir`, `dialogPath`, `replyPath`, `takenPath` in `mcps/go-ask/dialogs.go`
- [x] add `inputHash(raw json.RawMessage) (string, error)` (drop `answers`, canonical re-marshal, sha256 hex)
- [x] add `writeDialog`, `removeDialog` (the record file only), `listDialogs(dir, paneID, alive func(int) bool)`: only `^[0-9a-f]{12}\.json$` names, oldest first by `T` then id; removes records that do not parse, are invalid (empty or mismatched `ID`, `PID <= 0`) or whose pid is not alive; `pidAlive` via `syscall.Kill(pid, 0)` (EPERM counts as alive)
- [x] add `closeMatching(dir, paneID, session, toolName, hash)` (oldest match only), `closeSession(dir, paneID, session)` and `closeOtherSessions(dir, paneID, session)`
- [x] write tests: write/list order, stale pid removal, unparsable record removed, a reply file, a `.taken` file and a temp file in the dir are neither listed nor removed, pid 0 and mismatched id invalid, hash ignores `answers` and key order, `closeMatching` removes only the oldest match and only in the session, `closeSession` and `closeOtherSessions` leave other sessions' records alone, missing dir is no records and no error
- [x] run tests - must pass before next task

### Task 2: Answers validation and the hook decision

**Files:**
- Create: `mcps/go-ask/dialog_reply.go`
- Create: `mcps/go-ask/dialog_reply_test.go`

- [x] add `dialogReply` and the parsed question view (`question`, `header`, `multiSelect`, options with label/description) from a record's `ToolInput`
- [x] add `validateReply(rec dialogRecord, r dialogReply) error`: answers only for `AskUserQuestion` (count equals questions, single-select exactly one non-empty string, multiSelect at least one, no empty strings, refuse a dialog whose questions repeat a text), decision only for other tools (`allow`|`deny`), message only with `deny`
- [x] add `buildDecision(rec, r) ([]byte, error)`: AskUserQuestion → `allow` + `updatedInput` = stored input with `answers` (question text → labels/free text joined ", "; a 1-based number maps to its label); other tools → `allow` (with `updatedInput` only for `ExitPlanMode`) or `deny` with message (default "Denied from go-ask.")
- [x] write tests: labels, numbers, multiSelect join order, free text, a label that looks like a number wins over the number, an out-of-range number is free text, ExitPlanMode allow, deny with and without message
- [x] write tests for every validation error (wrong count, wrong field for kind, empty string, two answers on single-select, unknown decision)
- [x] run tests - must pass before next task

### Task 3: Hook handles PermissionRequest and closes dialogs

**Files:**
- Modify: `mcps/go-ask/hook.go`
- Modify: `mcps/go-ask/main.go`
- Modify: `mcps/go-ask/hook_test.go`

- [x] extend `hookInput` with `tool_name`, `tool_input` (raw); give `hookMain` a stdout writer and an options struct (poll interval, deadline, signal channel, pid) with production defaults; update `main.go`'s `hook` entry
- [x] `PermissionRequest`: write the record, poll for the reply (claim it with `os.Rename(reply, taken)`; valid → print the decision, remove only the record, leave `.taken` for `respond`; invalid → remove the claimed file, keep waiting), end with no output when the record is gone, on a signal, at the deadline or when the parent pid changes (the last three remove the record); any store error → stderr line, exit 0, no output
- [x] `PostToolUse`/`PostToolUseFailure` → `closeMatching`; `Stop`/`UserPromptSubmit` → `closeSession` in addition to today's journal record; `SessionStart` → `closeOtherSessions` in addition to its ready record; fast exit when the pane has no dialogs dir
- [x] keep stdout empty for every event but a PermissionRequest decision; update existing hook tests for the new signature
- [x] write tests: reply delivered (decision JSON exact, `.taken` still there afterwards), invalid reply ignored then valid one taken, record removed by another event ends the wait silently, signal, deadline and parent change end it and remove the record, unwritable dialogs dir → stderr line, exit 0, empty stdout, no AGTERM_PANE_ID writes nothing
- [x] write tests: PostToolUse/Stop/UserPromptSubmit/SessionStart close as designed and still write the journal; two identical pending records, one allowed by its hook, then PostToolUse → the other record is closed too (pins the documented limit)
- [x] run tests - must pass before next task

### Task 4: `dialog` tool and the blocked `answer`

**Files:**
- Modify: `mcps/go-ask/main.go`
- Modify: `mcps/go-ask/agterm.go`
- Modify: `mcps/go-ask/answer.go`
- Modify: `mcps/go-ask/http_test.go`
- Create: `mcps/go-ask/dialog_tool_test.go`

- [x] add `agtermctl.screen(ctx, p, lines)` over `session text --pane-id … --lines …` (check the JSON shape with a real call first; record it in the test fixture)
- [x] add the `dialog` handler and registration (description says Claude only, reads only, call `respond` to answer); own pane allowed, bare shell refused
- [x] not blocked → no dialogs and a detail; blocked with live records → `dialogs` (questions with numbered options, or the permission's tool input); blocked with none → `screen` and a detail that only the terminal can answer
- [x] `answer` with state `blocked` adds `dialogs` and points its detail at `dialog`/`respond`; `checkSendable`'s blocked error names `dialog` and `respond`
- [x] extend the fake agtermctl for `session text`; write tests for each branch above and for `answer` blocked with and without records
- [x] run tests - must pass before next task

### Task 5: `respond` tool

**Files:**
- Modify: `mcps/go-ask/main.go`
- Create: `mcps/go-ask/respond_test.go`
- ➕ Create: `mcps/go-ask/respond.go` (handler; main.go only registers it, as `dialog_tool.go` does for `dialog`)

- [x] add the `respond` handler and registration: resolve target, require pane `blocked` and a live record with `dialog_id` in that pane, `validateReply`, create the reply exclusively (temp + `os.Link`; an existing reply → "already answered"), wait up to 5 s (injectable) for `.taken`
- [x] result `delivered: true` (delete `.taken`) with a detail that Claude ignores it if the person answered in the terminal first; on timeout remove the reply: removed → `delivered: false` with why (hook stopped waiting, record gone); ENOENT → the hook claimed it meanwhile → `delivered: true`
- [x] write tests: delivered (a goroutine plays the hook: renames the reply to `.taken`), timeout not delivered and the reply removed, claim right at the timeout (reply gone, `.taken` present) → delivered, second respond → already answered, unknown/stale dialog_id, pane not blocked, validation errors pass through, dialog_id from another pane refused
- [x] write an end-to-end unit test: `hookMain` in a goroutine on PermissionRequest + `respond` through the MCP client → the hook prints the expected decision
- [x] run tests - must pass before next task

### Task 6: Live check against a real Claude

**Files:**
- Modify: `docs/plans/20261205-go-ask-dialogs.md` (findings only)
- ➕ Modify: `mcps/go-ask/dialogs.go`, `mcps/go-ask/hook.go`, `mcps/go-ask/main.go`, `mcps/go-ask/dialog_tool.go` and the tests `mcps/go-ask/dialogs_test.go`, `mcps/go-ask/hook_test.go` (the findings' fixes)

- [x] build go-ask into a temp path; start a throwaway agterm session (`agtermctl session new --no-select --command …`) running `claude --model haiku --settings <tmp settings>` whose hooks run the temp binary with `GO_ASK_STATE_DIR` set to a temp dir (PermissionRequest timeout 86400; PostToolUse, PostToolUseFailure, Stop, UserPromptSubmit)
- [x] make it call AskUserQuestion with 3 questions (single, multiSelect, free text); read it through the `dialog` handler (an MCP client over the temp state dir, or a small test harness) and answer through `respond`; confirm the transcript shows the answers and the record is gone
- [x] check the agterm status: `blocked` while the hook waits, for a question and for a permission, and no longer `blocked` after a `respond` allow and a `respond` deny
- [x] make it ask a Bash permission in default mode (`--permission-mode default`), deny it through `respond` with a message; confirm Claude got the message and the hook removed its record
- [x] answer one dialog in the terminal while the hook waits (allow); confirm PostToolUse removed the record and the hook exited; compare `input_hash` of PermissionRequest and PostToolUse for a Bash call
- [x] deny one permission in the terminal; record whether the turn goes on, whether Stop fires and when the hook exits
- [x] make it run two permission-needing Bash calls in parallel in one message; record whether both PermissionRequest hooks run at the same time or one by one, and whether a hook decision for the dialog not on screen applies; if one by one, add "a new PermissionRequest closes the older records of its session" (code + test) and drop that limit from the docs
- [x] record whether a subagent's PermissionRequest input carries `agent_id`; if a subagent dialog can outlive the main turn's Stop, note it as a limit
- [x] close the throwaway session; note every finding that differs from this plan with ⚠️ here and fix the code with tests
- [x] run tests - must pass before next task

Findings (Claude Code 2.1.337, Haiku, `go-ask -http` on a temp state dir, hooks through a logging wrapper):
- AskUserQuestion with 3 questions: `dialog` listed them with numbered options; `respond` with
  `[["Blue"],["1","3"],["Medium please"]]` was delivered; the transcript shows "Which color? → Blue,
  Which pets? → Cat, Fish, Which size? → Medium please" and "Allowed by PermissionRequest hook";
  the record was gone and PostToolUse fired.
- Status: `blocked` while the hook waited, for the question and for Bash permissions. After a
  `respond` allow it went to `completed` at the turn's end; after a `respond` deny it stayed
  `blocked` about 1.5 s until the Stop, then `completed`.
- Bash deny through `respond` with a message: Claude shows "Error: <message>" and "Denied by
  PermissionRequest hook" and quoted the message; no PostToolUse or PostToolUseFailure; record gone.
- Terminal allow: PostToolUse removed the record and the hook exited about 100 ms later (one poll).
  PermissionRequest and PostToolUse carry the same `tool_input`, so the same `input_hash`.
  PermissionRequest also has `permission_suggestions`, `effort`, `scratchpad_dir`; PostToolUse
  also has `duration_ms`.
- ⚠️ Terminal deny ("No"): the turn is interrupted ("Interrupted · What should Claude do
  instead?"), no Stop fires, and Claude ends the waiting hook within 1 s (the wrapper never logged
  its own end); the record was removed at once. The limit "a permission denied in the terminal
  stays listed until the turn ends" does not happen; dropped from the `dialog`/`respond` descriptions.
- ⚠️ Two parallel Bash calls of the main thread: the PermissionRequest hooks run one by one; the
  second starts about 100 ms after the first dialog is answered, so no hook runs for the dialog not
  on screen. The same holds for two parallel calls inside one subagent. Added `closePrevious`
  (a new PermissionRequest closes the older records of its session and agent) with tests.
- ⚠️ Subagents: PermissionRequest and PostToolUse of a subagent's tool carry `agent_id` (and
  `agent_type`). Two subagents' dialogs run their hooks at the same time (the terminal shows
  "1 of 2"), and a hook decision for the dialog not on screen applies (its file was created). So
  records now store `agent_id`; `closePrevious` and `closeMatching` match on it (the plan's
  session-wide rule would close a concurrent subagent's dialog). Two identical pending calls can
  only come from two agents, so the identical-calls limit is gone; test rewritten.
- ⚠️ Limit (noted, not fixed, as this task says): Agent subagents ran in the background even when
  asked for `run_in_background: false`; the main turn's Stop fires right after the launch, and each
  subagent's result reaches the main thread as a UserPromptSubmit followed by a Stop. Both close
  every record of the session, so a subagent dialog pending at that moment loses its record (its
  hook ends with no output) and only the terminal can answer it. A possible fix: Stop and
  UserPromptSubmit close only main-thread records (no `agent_id`) and a SubagentStop hook closes
  that agent's records. The tool descriptions state this limit.
- A background subagent's permission prompt was not always drawn on the main screen (the pane was
  `blocked`, the screen showed the main view with "↓ to manage"), so the screen fallback can miss it.

### Task 7: Verify acceptance criteria

- [x] verify all requirements from Overview are implemented
- [x] verify edge cases are handled (stale records, denied permissions, terminal answer first, concurrent identical calls)
- [x] run full test suite: `cd mcps/go-ask && go test ./... && go vet ./...`
- [x] verify test coverage of the new files is comparable to the rest of the package (`go test -cover`)

Verification: `go test -count=1 ./...` and `go vet ./...` pass. Package statement coverage 90.8%;
new files `dialog_reply.go` 95.1%, `dialog_tool.go` 91.1%, `dialogs.go` 88.1%, `respond.go` 87.1%,
`hook.go` 83.2% (existing files range 67.2% to 100%). Edge cases are pinned by
`TestListDialogsRemovesStaleAndInvalid` (stale pid, invalid records), `TestDialogNotBlocked` (a left-over
record of a denied permission never shows on an idle pane), `TestHookPostToolUseClosesMatching` and
`TestHookRecordClosedByStop` (terminal answer first ends the hook), `TestHookIdenticalPendingDialogs`
and `TestClosePrevious` (identical calls of two agents keep separate records).

### Task 8: [Final] Update documentation

- [x] `mcps/go-ask/README.md`: tool table rows for `dialog` and `respond`, the blocked note under `ask`, hook requirement
- [x] `mcps/go-ask/docs/api.md`: tool schemas, the dialogs state files, hook events and decision shapes, visibility rule, errors
- [x] `mcps/go-ask/docs/usage.md`: hook install with `PermissionRequest` (`"timeout": 86400`, matcher `*`), `PostToolUse` and `PostToolUseFailure` (matcher `*`); replace "The hook prints nothing, never fails a turn" (it now prints a PermissionRequest decision); restart running sessions; usage examples from Claude
- [x] the `ask` and `answer` tool descriptions name `dialog` and `respond`; `dialog`/`respond` descriptions state the known limits
- [x] bump `version` to 0.7.0 in `mcps/go-ask/main.go`; update the package comment's tool list
- [x] move this plan to `docs/plans/completed/` (skipped - the harness moves the plan after all phases)

## Post-Completion

*Items requiring manual intervention or external systems - no checkboxes, informational only*

- Add the new hook entries to `~/.claude/settings.json` (after the user's OK) and rebuild/restart the
  daemon with `local/go-ask-daemon.sh build`.
- Restart the Claude sessions that should be answerable; sessions started earlier only get the
  screen fallback.
