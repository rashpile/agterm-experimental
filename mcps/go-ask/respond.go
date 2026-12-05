package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"strings"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// defaultRespondTimeout is how long respond waits for the hook to take its reply.
const defaultRespondTimeout = 5 * time.Second

// respondPoll is how often respond looks for the hook's .taken file.
const respondPoll = 20 * time.Millisecond

type respondIn struct {
	SessionID string     `json:"session_id,omitempty" jsonschema:"the pane the dialog is in, as for dialog: focused, a session id, unique id prefix or exact session name, with :right appended for the split pane. Omitted: the focused pane"`
	DialogID  string     `json:"dialog_id" jsonschema:"the dialog_id dialog or answer returned"`
	Answers   [][]string `json:"answers,omitempty" jsonschema:"for a question dialog: one entry per question, in order, each a list of strings. A string equal to an option label picks it, else an option number (1-based) picks that option, else it is free text. Single-select questions take exactly one string, multi-select one or more"`
	Decision  string     `json:"decision,omitempty" jsonschema:"for a permission dialog: allow or deny"`
	Message   string     `json:"message,omitempty" jsonschema:"with decision deny: what Claude reads as the reason"`
}

type respondOut struct {
	Delivered bool   `json:"delivered" jsonschema:"true when the waiting hook took the reply and passed it to Claude"`
	Target    string `json:"target"`
	Name      string `json:"name"`
	DialogID  string `json:"dialog_id"`
	Detail    string `json:"detail,omitempty"`
}

func (s *server) respondWait() time.Duration {
	if s.respondTimeout > 0 {
		return s.respondTimeout
	}
	return defaultRespondTimeout
}

// respond answers a pending dialog: it checks the pane is blocked and the dialog is recorded
// there, validates the reply, creates the reply file exclusively and waits for the hook to take
// it (see awaitTaken; a .taken file means the hook used it, and respond deletes it). The caller's own pane is
// refused: an agent must not approve its own permission prompts.
func (s *server) respond(ctx context.Context, _ *mcp.CallToolRequest, in respondIn) (*mcp.CallToolResult, respondOut, error) {
	id := strings.TrimSpace(in.DialogID)
	if !requestIDPattern.MatchString(id) {
		return nil, respondOut{}, fmt.Errorf("invalid dialog_id %q: pass the dialog_id dialog returned", in.DialogID)
	}
	target := strings.TrimSpace(in.SessionID)
	if target == "" {
		target = "focused"
	}
	panes, err := s.ctl.panes(ctx, s.self)
	if err != nil {
		return nil, respondOut{}, err
	}
	p, err := resolveTarget(panes, target)
	if err != nil {
		return nil, respondOut{}, err
	}
	if p.Self {
		return nil, respondOut{}, fmt.Errorf("%s is your own pane: an agent cannot answer its own dialogs", p.Target)
	}
	if p.Foreground == "" {
		return nil, respondOut{}, fmt.Errorf("%s (%s) is at a bare shell: no agent there waits on a dialog", p.Target, p.Name)
	}
	if p.Status != "blocked" {
		status := p.Status
		if status == "" {
			status = "unknown"
		}
		return nil, respondOut{}, fmt.Errorf("%s (%s) is not blocked (status %s): no dialog is waiting. Nothing was sent", p.Target, p.Name, status)
	}
	if p.paneID == "" {
		return nil, respondOut{}, fmt.Errorf("%s (%s) has no agterm pane id, so go-ask cannot find its dialogs", p.Target, p.Name)
	}
	recs, err := listDialogs(s.dir, p.paneID, pidAlive)
	if err != nil {
		return nil, respondOut{}, fmt.Errorf("read the pending dialogs of %s: %w", p.Target, err)
	}
	var rec *dialogRecord
	for i := range recs {
		if recs[i].ID == id {
			rec = &recs[i]
			break
		}
	}
	if rec == nil {
		return nil, respondOut{}, fmt.Errorf("no pending dialog %s in %s (%s): it was answered, its turn ended or its hook stopped waiting. Call dialog to see what is pending", id, p.Target, p.Name)
	}
	reply := dialogReply{Answers: in.Answers, Decision: strings.TrimSpace(in.Decision), Message: in.Message}
	if err := validateReply(*rec, reply); err != nil {
		return nil, respondOut{}, err
	}
	data, err := json.Marshal(reply)
	if err != nil {
		return nil, respondOut{}, err
	}
	if err := createReply(s.dir, p.paneID, id, data); err != nil {
		return nil, respondOut{}, err
	}
	out := respondOut{Target: p.Target, Name: p.Name, DialogID: id}
	out.Delivered, out.Detail = awaitTaken(ctx, s.dir, p.paneID, id, s.respondWait())
	return nil, out, nil
}

// errAlreadyAnswered is returned while an earlier reply for the dialog still waits for the hook,
// or in the moment between the hook using one and its respond deleting the .taken file. After a
// delivery the hook removes the record, so a later respond fails the record lookup instead.
var errAlreadyAnswered = errors.New("this dialog was already answered through respond")

// createReply writes the reply file of dialog id exclusively: a temp file linked to the reply
// name, so a second respond fails the link instead of replacing the first reply. The temp file is
// removed either way.
func createReply(dir, paneID, id string, data []byte) error {
	if fileExists(takenPath(dir, paneID, id)) {
		return errAlreadyAnswered
	}
	tmp, err := os.CreateTemp(dialogsDir(dir, paneID), "."+id+".reply.*")
	if err != nil {
		return fmt.Errorf("write the reply: %w", err)
	}
	defer os.Remove(tmp.Name())
	if _, err := tmp.Write(append(data, '\n')); err != nil {
		tmp.Close()
		return fmt.Errorf("write the reply: %w", err)
	}
	if err := tmp.Close(); err != nil {
		return fmt.Errorf("write the reply: %w", err)
	}
	if err := os.Link(tmp.Name(), replyPath(dir, paneID, id)); err != nil {
		if errors.Is(err, fs.ErrExist) {
			return errAlreadyAnswered
		}
		return fmt.Errorf("write the reply: %w", err)
	}
	return nil
}

// awaitTaken waits up to timeout for the hook to finish with the reply of dialog id. The hook
// renames the reply to its claim name, reads it and builds its decision, then renames the claim to
// .taken; a reply it cannot use it removes without a .taken. So once reply and claim are both gone,
// .taken present is delivered (respond deletes it) and .taken absent is refused by the hook. At the
// timeout, or when ctx ends, respond withdraws the reply with a rename (withdrawReply); a reply the
// hook claimed first is reported as the hook left it. A withdrawn reply is never delivered: the
// hook reads only what its own rename took.
func awaitTaken(ctx context.Context, dir, paneID, id string, timeout time.Duration) (bool, string) {
	timer := time.NewTimer(timeout)
	defer timer.Stop()
	tick := time.NewTicker(respondPoll)
	defer tick.Stop()
	for {
		// The reply, then the claim: the hook moves reply to claim and claim to .taken (or
		// removes it) one rename at a time, so both seen gone in this order means it is done.
		if !fileExists(replyPath(dir, paneID, id)) && !fileExists(claimPath(dir, paneID, id)) {
			return replyClaimed(dir, paneID, id)
		}
		select {
		case <-ctx.Done():
			return withdrawReply(dir, paneID, id, timeout)
		case <-timer.C:
			return withdrawReply(dir, paneID, id, timeout)
		case <-tick.C:
		}
	}
}

// withdrawReply removes a reply the hook did not take in time. A reply already gone was claimed
// by the hook: if the claim is still there the hook has not finished with it, else it is reported
// as the hook left it. The reply is taken away with a rename, as the hook claims it: on APFS an
// unlink racing a rename of the same name can both succeed (seen with the hard-linked reply), so
// only rename against rename decides who got it.
func withdrawReply(dir, paneID, id string, timeout time.Duration) (bool, string) {
	withdrawn := withdrawnPath(dir, paneID, id)
	if err := os.Rename(replyPath(dir, paneID, id), withdrawn); err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			if fileExists(claimPath(dir, paneID, id)) {
				return false, "The hook took the reply but had not passed it on when respond stopped waiting, so Claude may still get it. " +
					"Call dialog to see what is pending."
			}
			return replyClaimed(dir, paneID, id)
		}
		return false, "The hook did not take the reply in time and removing it failed: " + err.Error() +
			". Claude may still get it."
	}
	os.Remove(withdrawn)
	return false, fmt.Sprintf("The hook did not take the reply within %s, so it most likely stopped waiting (Claude exited, "+
		"the dialog was answered in the terminal or the turn ended). The reply was removed and Claude did not get it. "+
		"Call dialog to see what is pending.", timeout)
}

// replyClaimed reports on a reply the hook claimed: .taken present means the hook used it
// (respond deletes .taken); .taken gone means the hook could not use it and removed it.
func replyClaimed(dir, paneID, id string) (bool, string) {
	taken := takenPath(dir, paneID, id)
	if fileExists(taken) {
		os.Remove(taken)
		return true, "Claude got the reply. If the person at the Mac answered in the terminal first, Claude ignores it."
	}
	return false, "The hook took the reply but could not use it, so Claude did not get it. Call dialog to see what is pending."
}

func fileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}
