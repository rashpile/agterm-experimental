package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"syscall"
)

// dialogRecord is one pending Claude dialog (an AskUserQuestion or a permission prompt), written
// by the PermissionRequest hook while it waits for a reply. It lives in
// dialogs/<pane>/<id>.json under the state dir until the hook ends or another hook event closes it.
type dialogRecord struct {
	ID        string          `json:"id"` // 12 lowercase hex, newRequestID
	Session   string          `json:"session"`
	AgentID   string          `json:"agent_id,omitempty"` // the subagent that raised it; empty for the main thread
	PromptID  string          `json:"prompt_id,omitempty"`
	ToolName  string          `json:"tool_name"`
	ToolInput json.RawMessage `json:"tool_input,omitempty"`
	InputHash string          `json:"input_hash"` // inputHash of ToolInput
	T         int64           `json:"t"`          // Unix milliseconds
	PID       int             `json:"pid"`        // the waiting hook's pid
}

var dialogRecordName = regexp.MustCompile(`^[0-9a-f]{12}\.json$`)

// dialogsDir is dialogs/<pane_id> under dir, with every character of the pane id outside
// [A-Za-z0-9-] replaced by '-'.
func dialogsDir(dir, paneID string) string {
	return filepath.Join(dir, "dialogs", unsafePaneID.ReplaceAllString(paneID, "-"))
}

// dialogPath is the record file of dialog id. Callers check id first, so it cannot leave the dir.
func dialogPath(dir, paneID, id string) string {
	return filepath.Join(dialogsDir(dir, paneID), id+".json")
}

// replyPath is the file respond creates with the answer for dialog id.
func replyPath(dir, paneID, id string) string {
	return filepath.Join(dialogsDir(dir, paneID), id+".reply.json")
}

// claimPath is the hook's own name for a reply it took and has not used yet: it renames the reply
// here before it reads it.
func claimPath(dir, paneID, id string) string {
	return filepath.Join(dialogsDir(dir, paneID), "."+id+".claim")
}

// takenPath is where the hook renames a claimed reply it used; respond deletes it.
func takenPath(dir, paneID, id string) string {
	return filepath.Join(dialogsDir(dir, paneID), id+".taken")
}

// withdrawnPath is where respond renames a reply the hook did not take in time, before deleting it.
func withdrawnPath(dir, paneID, id string) string {
	return filepath.Join(dialogsDir(dir, paneID), "."+id+".withdrawn")
}

// inputHash is the lowercase hex sha256 of a tool input with its top-level "answers" key removed,
// re-marshalled so key order and spacing do not matter (Go sorts map keys). PermissionRequest
// sends the input without answers and PostToolUse with them; both hash the same. Numbers keep
// their literal text (UseNumber). An empty input hashes as null.
func inputHash(raw json.RawMessage) (string, error) {
	if len(bytes.TrimSpace(raw)) == 0 {
		raw = json.RawMessage("null")
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return "", fmt.Errorf("parse tool input: %w", err)
	}
	if m, ok := v.(map[string]any); ok {
		delete(m, "answers")
	}
	data, err := json.Marshal(v)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:]), nil
}

// writeDialog stores rec under its pane's dialogs dir (dir 0700, file 0600) through
// writeFileAtomic, so a reader never sees half a record.
func writeDialog(dir, paneID string, rec dialogRecord) error {
	if !requestIDPattern.MatchString(rec.ID) {
		return fmt.Errorf("invalid dialog id %q", rec.ID)
	}
	data, err := json.Marshal(rec)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(dialogsDir(dir, paneID), 0o700); err != nil {
		return err
	}
	return writeFileAtomic(dialogPath(dir, paneID, rec.ID), append(data, '\n'))
}

// removeDialog removes the record file of dialog id and nothing else. A record already gone is
// not an error.
func removeDialog(dir, paneID, id string) error {
	if !requestIDPattern.MatchString(id) {
		return fmt.Errorf("invalid dialog id %q", id)
	}
	if err := os.Remove(dialogPath(dir, paneID, id)); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return nil
}

// listDialogs returns the pane's pending records, oldest first (by T, then id). Only files named
// <12 hex>.json are records; replies, claims, .taken files and temp files are left alone. A record that
// does not parse, is invalid (empty or mismatched ID, PID <= 0) or whose hook pid is not alive is
// removed and not returned. A missing dir is no records and no error.
func listDialogs(dir, paneID string, alive func(int) bool) ([]dialogRecord, error) {
	d := dialogsDir(dir, paneID)
	entries, err := os.ReadDir(d)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var recs []dialogRecord
	for _, e := range entries {
		name := e.Name()
		if !e.Type().IsRegular() || !dialogRecordName.MatchString(name) {
			continue
		}
		path := filepath.Join(d, name)
		data, err := os.ReadFile(path)
		if errors.Is(err, fs.ErrNotExist) {
			continue // removed meanwhile
		}
		if err != nil {
			return nil, err
		}
		var r dialogRecord
		if json.Unmarshal(data, &r) != nil || r.ID == "" || r.ID+".json" != name || r.PID <= 0 || !alive(r.PID) {
			if err := os.Remove(path); err != nil && !errors.Is(err, fs.ErrNotExist) {
				return nil, err
			}
			continue
		}
		recs = append(recs, r)
	}
	sort.Slice(recs, func(i, j int) bool {
		if recs[i].T != recs[j].T {
			return recs[i].T < recs[j].T
		}
		return recs[i].ID < recs[j].ID
	})
	return recs, nil
}

// pidAlive reports whether a process with pid exists. EPERM (it exists, owned by someone else)
// counts as alive.
func pidAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	err := syscall.Kill(pid, 0)
	return err == nil || errors.Is(err, syscall.EPERM)
}

// closeMatching removes the oldest record of session and agent (empty for the main thread) with
// the same tool name and input hash: the dialog a PostToolUse or PostToolUseFailure belongs to.
// Other records stay.
func closeMatching(dir, paneID, session, agentID, toolName, hash string) error {
	recs, err := listDialogs(dir, paneID, pidAlive)
	if err != nil {
		return err
	}
	for _, r := range recs {
		if r.Session == session && r.AgentID == agentID && r.ToolName == toolName && r.InputHash == hash {
			return removeDialog(dir, paneID, r.ID)
		}
	}
	return nil
}

// closePrevious removes every record of rec's session and agent but rec itself. Claude raises the
// dialogs of one agent (the main thread or one subagent) one at a time, so a new one means the
// older ones were answered; subagents raise theirs concurrently, so other agents' records stay.
func closePrevious(dir, paneID string, rec dialogRecord) error {
	return closeWhere(dir, paneID, func(r dialogRecord) bool {
		return r.Session == rec.Session && r.AgentID == rec.AgentID && r.ID != rec.ID
	})
}

// closeSession removes every record of session (its turn ended or a new prompt started).
func closeSession(dir, paneID, session string) error {
	return closeWhere(dir, paneID, func(r dialogRecord) bool { return r.Session == session })
}

// closeOtherSessions removes the pane's records of every session but session (a /clear or a new
// Claude in the pane).
func closeOtherSessions(dir, paneID, session string) error {
	return closeWhere(dir, paneID, func(r dialogRecord) bool { return r.Session != session })
}

func closeWhere(dir, paneID string, match func(dialogRecord) bool) error {
	recs, err := listDialogs(dir, paneID, pidAlive)
	if err != nil {
		return err
	}
	for _, r := range recs {
		if match(r) {
			if err := removeDialog(dir, paneID, r.ID); err != nil {
				return err
			}
		}
	}
	return nil
}
