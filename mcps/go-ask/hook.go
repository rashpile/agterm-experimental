package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
)

// hookInput is the part of a Claude Code hook's stdin that go-ask reads.
type hookInput struct {
	Event                string          `json:"hook_event_name"`
	SessionID            string          `json:"session_id"`
	AgentID              string          `json:"agent_id"` // set on a subagent's tool events
	PromptID             string          `json:"prompt_id"`
	Prompt               string          `json:"prompt"`
	LastAssistantMessage string          `json:"last_assistant_message"`
	StopHookActive       bool            `json:"stop_hook_active"`
	ToolName             string          `json:"tool_name"`
	ToolInput            json.RawMessage `json:"tool_input"`
}

// Production timing of a PermissionRequest hook's wait. The deadline stays under the 86400 s
// hook timeout the docs configure, so the hook always ends on its own.
const (
	defaultHookPoll     = 250 * time.Millisecond
	defaultHookDeadline = 23 * time.Hour
)

// hookOptions are the parts of a PermissionRequest hook's wait that tests replace. A zero field
// takes its production default; a nil Signals never fires.
type hookOptions struct {
	Poll     time.Duration    // how often the hook looks for a reply
	Deadline time.Duration    // when it gives up and leaves the dialog to the terminal
	Signals  <-chan os.Signal // a signal ends the wait
	PID      int              // the hook's pid, stored in the record
	PPID     func() int       // the parent pid; a change means Claude is gone
}

// productionHookOptions is what main passes: SIGTERM, SIGHUP and SIGINT end a wait.
func productionHookOptions() hookOptions {
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGHUP, syscall.SIGINT)
	return hookOptions{Signals: sig}
}

func (o hookOptions) withDefaults() hookOptions {
	if o.Poll <= 0 {
		o.Poll = defaultHookPoll
	}
	if o.Deadline <= 0 {
		o.Deadline = defaultHookDeadline
	}
	if o.PID <= 0 {
		o.PID = os.Getpid()
	}
	if o.PPID == nil {
		o.PPID = os.Getppid
	}
	return o
}

// hookMain is `go-ask hook`, run by Claude's hooks with the hook input on stdin, for the pane
// named by AGTERM_PANE_ID under dir:
//   - UserPromptSubmit and Stop append a prompt record (the prompt's hash) or a stop record (the
//     turn's final text), both with the input's prompt_id, to the pane's journal, and close every
//     pending dialog of the session;
//   - SessionStart appends a ready record (start waits for it before it types) and closes the
//     pane's dialogs of every other session;
//   - PostToolUse and PostToolUseFailure close the oldest pending dialog of the session and agent
//     with the same tool name and input;
//   - PermissionRequest records the pending dialog, closes the older ones of the same session and
//     agent, and waits for a reply from respond (see waitForReply).
//
// Any other event, or no AGTERM_PANE_ID, writes nothing. Stdout carries only a PermissionRequest
// decision, because UserPromptSubmit stdout becomes prompt context. A problem is one
// "go-ask hook: ..." line on stderr. The result is always 0, so the hook never blocks Claude.
func hookMain(stdin io.Reader, stdout, stderr io.Writer, getenv func(string) string, dir string, now func() time.Time, opts hookOptions) int {
	// Read all of stdin first, so Claude never writes into a closed pipe.
	data, err := io.ReadAll(stdin)
	if err != nil {
		hookError(stderr, "read input: %v", err)
		return 0
	}
	paneID := getenv("AGTERM_PANE_ID")
	if paneID == "" {
		return 0
	}
	var in hookInput
	if err := json.Unmarshal(data, &in); err != nil {
		hookError(stderr, "parse input: %v", err)
		return 0
	}
	rec := turnRecord{T: now().UnixMilli(), Session: in.SessionID, PromptID: in.PromptID}
	var closeDialogs func() error
	switch in.Event {
	case "UserPromptSubmit":
		rec.Event = "prompt"
		rec.Hash = promptHash(in.Prompt)
		closeDialogs = func() error { return closeSession(dir, paneID, in.SessionID) }
	case "Stop":
		reply := in.LastAssistantMessage
		rec.Event = "stop"
		rec.Reply = &reply
		rec.StopHookActive = in.StopHookActive
		closeDialogs = func() error { return closeSession(dir, paneID, in.SessionID) }
	case "SessionStart":
		rec.Event = "ready"
		closeDialogs = func() error { return closeOtherSessions(dir, paneID, in.SessionID) }
	case "PostToolUse", "PostToolUseFailure":
		if !hasDialogsDir(dir, paneID) {
			return 0
		}
		hash, err := inputHash(in.ToolInput)
		if err != nil {
			hookError(stderr, "dialogs: %v", err)
			return 0
		}
		if err := closeMatching(dir, paneID, in.SessionID, in.AgentID, in.ToolName, hash); err != nil {
			hookError(stderr, "dialogs: %v", err)
		}
		return 0
	case "PermissionRequest":
		waitForReply(stdout, stderr, dir, paneID, in, now, opts.withDefaults())
		return 0
	default:
		return 0
	}
	if err := appendTurn(journalPath(dir, paneID), rec); err != nil {
		hookError(stderr, "journal: %v", err)
	}
	if hasDialogsDir(dir, paneID) {
		if err := closeDialogs(); err != nil {
			hookError(stderr, "dialogs: %v", err)
		}
	}
	return 0
}

// hasDialogsDir reports whether the pane has a dialogs dir: without one there is nothing to
// close, and the common events end without listing anything.
func hasDialogsDir(dir, paneID string) bool {
	fi, err := os.Stat(dialogsDir(dir, paneID))
	return err == nil && fi.IsDir()
}

// waitForReply handles a PermissionRequest: it writes the pending-dialog record, closes the older
// records of its session and agent (closePrevious), and polls for the reply respond creates. It
// takes a reply under its own claim name, reads it and builds the decision, then renames the claim
// to <id>.taken (respond deletes that file), prints the decision and removes only the record (see
// claimReply). A reply it cannot use is removed with one stderr line, and the wait goes on. The
// wait ends with no output when the record is gone (another event closed it), and removes the
// record on a signal, at the deadline or when the parent pid changes. A store error is one stderr
// line and no output: the dialog then stays with the terminal.
func waitForReply(stdout, stderr io.Writer, dir, paneID string, in hookInput, now func() time.Time, opts hookOptions) {
	hash, err := inputHash(in.ToolInput)
	if err != nil {
		hookError(stderr, "dialogs: %v", err)
		return
	}
	id, err := newRequestID()
	if err != nil {
		hookError(stderr, "dialogs: %v", err)
		return
	}
	rec := dialogRecord{
		ID:        id,
		Session:   in.SessionID,
		AgentID:   in.AgentID,
		PromptID:  in.PromptID,
		ToolName:  in.ToolName,
		ToolInput: in.ToolInput,
		InputHash: hash,
		T:         now().UnixMilli(),
		PID:       opts.PID,
	}
	if err := writeDialog(dir, paneID, rec); err != nil {
		hookError(stderr, "dialogs: %v", err)
		return
	}
	// A failure here leaves older records listed; the wait goes on.
	if err := closePrevious(dir, paneID, rec); err != nil {
		hookError(stderr, "dialogs: %v", err)
	}
	drop := func() {
		if err := removeDialog(dir, paneID, id); err != nil {
			hookError(stderr, "dialogs: %v", err)
		}
	}
	ppid := opts.PPID()
	deadline := time.NewTimer(opts.Deadline)
	defer deadline.Stop()
	tick := time.NewTicker(opts.Poll)
	defer tick.Stop()
	for {
		if _, err := os.Stat(dialogPath(dir, paneID, id)); errors.Is(err, fs.ErrNotExist) {
			return
		}
		if opts.PPID() != ppid {
			drop()
			return
		}
		decision, refused, err := claimReply(dir, paneID, rec)
		if err != nil {
			hookError(stderr, "dialogs: %v", err)
			drop()
			return
		}
		if refused != nil {
			hookError(stderr, "dialogs: unusable reply: %v", refused)
		}
		if decision != nil {
			if _, err := stdout.Write(append(decision, '\n')); err != nil {
				hookError(stderr, "write decision: %v", err)
			}
			drop()
			return
		}
		select {
		case <-opts.Signals:
			drop()
			return
		case <-deadline.C:
			drop()
			return
		case <-tick.C:
		}
	}
}

// claimReply takes the reply of rec if there is one. It first renames the reply to its own claim
// name (claimPath). respond withdraws a reply with a rename of the reply name too, and only one of
// the two renames gets the file, so the bytes the hook then reads are the reply it took: a reply
// respond withdrew, or a later reply linked to the freed name, is never mixed up with it. The hook
// reads the claim and builds the decision, and only for a usable reply renames the claim to
// .taken, so .taken exists only for a reply the hook uses.
//
// No reply (or one respond withdrew first) is all nil. A reply that does not parse or fails
// buildDecision is removed and returned as refused, with no .taken, so respond reports it was not
// delivered. A usable reply is the decision. A store error is err; the claim is removed then.
func claimReply(dir, paneID string, rec dialogRecord) (decision []byte, refused, err error) {
	claim := claimPath(dir, paneID, rec.ID)
	if err := os.Rename(replyPath(dir, paneID, rec.ID), claim); err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return nil, nil, nil
		}
		return nil, nil, err
	}
	data, err := os.ReadFile(claim)
	if err != nil {
		return nil, nil, errors.Join(err, removeClaim(claim))
	}
	var r dialogReply
	refused = json.Unmarshal(data, &r)
	if refused == nil {
		decision, refused = buildDecision(rec, r)
	}
	if refused != nil {
		return nil, refused, removeClaim(claim)
	}
	if err := os.Rename(claim, takenPath(dir, paneID, rec.ID)); err != nil {
		return nil, nil, errors.Join(err, removeClaim(claim))
	}
	return decision, nil, nil
}

// removeClaim removes the hook's claim of a reply it does not use. Only the hook uses that name.
func removeClaim(claim string) error {
	if err := os.Remove(claim); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return nil
}

// hookError writes one "go-ask hook: ..." line to stderr.
func hookError(stderr io.Writer, format string, args ...any) {
	msg := strings.ReplaceAll(fmt.Sprintf(format, args...), "\n", " ")
	fmt.Fprintln(stderr, "go-ask hook: "+msg)
}
