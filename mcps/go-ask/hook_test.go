package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"testing/iotest"
	"time"
)

const hookPaneID = "8F2C1A90-77AB-4C1D-9E21-0B5F3D6A1C44"

func hookEnv(paneID string) func(string) string {
	return func(k string) string {
		if k == "AGTERM_PANE_ID" {
			return paneID
		}
		return ""
	}
}

func fixedNow(ms int64) func() time.Time {
	return func() time.Time { return time.UnixMilli(ms) }
}

// runHook runs hookMain with stdin and the pane id, and fails the test unless it returns 0 with
// nothing on stdout.
func runHook(t *testing.T, dir, paneID, stdin string, ms int64) string {
	t.Helper()
	var stdout, stderr bytes.Buffer
	if code := hookMain(strings.NewReader(stdin), &stdout, &stderr, hookEnv(paneID), dir, fixedNow(ms), hookOptions{}); code != 0 {
		t.Fatalf("hookMain returned %d", code)
	}
	if stdout.Len() != 0 {
		t.Errorf("stdout: %q", stdout.String())
	}
	return stderr.String()
}

func TestHookPromptAndStop(t *testing.T) {
	dir := t.TempDir()
	prompt := "review this\n\tfunc main() {}  \r\n"
	in := []string{
		`{"hook_event_name":"UserPromptSubmit","session_id":"s-1","prompt_id":"p-1","prompt":` + jsonString(prompt) + `,"cwd":"/x"}`,
		`{"hook_event_name":"Stop","session_id":"s-1","prompt_id":"p-1","last_assistant_message":"Draft.","stop_hook_active":false}`,
		`{"hook_event_name":"Stop","session_id":"s-1","prompt_id":"p-1","last_assistant_message":"Done.\nAll good.","stop_hook_active":true}`,
	}
	for i, stdin := range in {
		if stderr := runHook(t, dir, hookPaneID, stdin, int64(1000+i)); stderr != "" {
			t.Errorf("stderr: %q", stderr)
		}
	}
	got, err := readTurns(filepath.Join(dir, "turns", hookPaneID+".jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	want := []turnRecord{
		{Event: "prompt", T: 1000, Session: "s-1", PromptID: "p-1", Hash: promptHash("review this\n    func main() {}")},
		{Event: "stop", T: 1001, Session: "s-1", PromptID: "p-1", Reply: strp("Draft.")},
		{Event: "stop", T: 1002, Session: "s-1", PromptID: "p-1", Reply: strp("Done.\nAll good."), StopHookActive: true},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("journal\n got %+v\nwant %+v", got, want)
	}
	if got[0].Hash != promptHash(prompt) {
		t.Error("prompt record hash is not promptHash of the prompt")
	}
}

func TestHookStopWithoutMessage(t *testing.T) {
	dir := t.TempDir()
	runHook(t, dir, hookPaneID, `{"hook_event_name":"Stop","session_id":"s-1"}`, 5)
	got, err := readTurns(journalPath(dir, hookPaneID))
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 || got[0].Event != "stop" || got[0].Reply == nil || *got[0].Reply != "" ||
		got[0].PromptID != "" || got[0].StopHookActive {
		t.Fatalf("want one stop record with an empty reply and no prompt id, got %+v", got)
	}
}

func TestHookSessionStart(t *testing.T) {
	dir := t.TempDir()
	stderr := runHook(t, dir, hookPaneID, `{"hook_event_name":"SessionStart","session_id":"S1","source":"startup"}`, 1000)
	if stderr != "" {
		t.Errorf("stderr: %q", stderr)
	}
	got, err := readTurns(journalPath(dir, hookPaneID))
	if err != nil {
		t.Fatal(err)
	}
	want := []turnRecord{{Event: "ready", T: 1000, Session: "S1"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("journal\n got %+v\nwant %+v", got, want)
	}
}

func TestHookSanitizesPaneID(t *testing.T) {
	dir := t.TempDir()
	runHook(t, dir, "AB:12/../x", `{"hook_event_name":"UserPromptSubmit","session_id":"s","prompt":"hi"}`, 1)
	if _, err := os.Stat(filepath.Join(dir, "turns", "AB-12----x.jsonl")); err != nil {
		t.Errorf("journal not at the sanitized path: %v", err)
	}
}

func TestHookWritesNothing(t *testing.T) {
	tests := []struct {
		name, paneID, stdin string
	}{
		{"unknown event", hookPaneID, `{"hook_event_name":"PreToolUse","session_id":"s","tool_name":"Bash"}`},
		{"no event name", hookPaneID, `{"session_id":"s","prompt":"hi"}`},
		{"no AGTERM_PANE_ID", "", `{"hook_event_name":"UserPromptSubmit","session_id":"s","prompt":"hi"}`},
		{"no AGTERM_PANE_ID, malformed input", "", `not json`},
		{"permission request without AGTERM_PANE_ID", "", `{"hook_event_name":"PermissionRequest","session_id":"s","tool_name":"Bash","tool_input":{"command":"ls"}}`},
		{"post tool use without dialogs", hookPaneID, `{"hook_event_name":"PostToolUse","session_id":"s","tool_name":"Bash","tool_input":{"command":"ls"}}`},
		{"post tool use failure without dialogs", hookPaneID, `{"hook_event_name":"PostToolUseFailure","session_id":"s","tool_name":"Bash","tool_input":{"command":"ls"}}`},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			if stderr := runHook(t, dir, tc.paneID, tc.stdin, 1); stderr != "" {
				t.Errorf("stderr: %q", stderr)
			}
			for _, sub := range []string{"turns", "dialogs"} {
				if _, err := os.Stat(filepath.Join(dir, sub)); !errors.Is(err, os.ErrNotExist) {
					t.Errorf("%s dir created: %v", sub, err)
				}
			}
		})
	}
}

func TestHookErrors(t *testing.T) {
	fileDir := filepath.Join(t.TempDir(), "state")
	// A file where the state dir should be: the turns dir cannot be created.
	if err := os.WriteFile(fileDir, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	prompt := `{"hook_event_name":"UserPromptSubmit","session_id":"s","prompt":"hi"}`
	tests := []struct {
		name, dir, stdin string
	}{
		{name: "malformed stdin", stdin: `{"hook_event_name":"Stop",`},
		{name: "not an object", stdin: `["Stop"]`},
		{name: "empty stdin", stdin: ""},
		{name: "unwritable state dir", dir: fileDir, stdin: prompt},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			dir := tc.dir
			if dir == "" {
				dir = t.TempDir()
			}
			var stdout, stderr bytes.Buffer
			if code := hookMain(strings.NewReader(tc.stdin), &stdout, &stderr, hookEnv(hookPaneID), dir, fixedNow(1), hookOptions{}); code != 0 {
				t.Errorf("result %d, want 0", code)
			}
			if stdout.Len() != 0 {
				t.Errorf("stdout: %q", stdout.String())
			}
			assertOneHookLine(t, stderr.String())
			if tc.dir == "" {
				if _, err := os.Stat(filepath.Join(dir, "turns")); !errors.Is(err, os.ErrNotExist) {
					t.Errorf("turns dir created: %v", err)
				}
			}
		})
	}
}

func TestHookStdinReadError(t *testing.T) {
	dir := t.TempDir()
	var stdout, stderr bytes.Buffer
	stdin := iotest.ErrReader(errors.New("broken\npipe"))
	if code := hookMain(stdin, &stdout, &stderr, hookEnv(hookPaneID), dir, fixedNow(1), hookOptions{}); code != 0 {
		t.Errorf("result %d, want 0", code)
	}
	assertOneHookLine(t, stderr.String())
	if _, err := os.Stat(filepath.Join(dir, "turns")); !errors.Is(err, os.ErrNotExist) {
		t.Errorf("turns dir created: %v", err)
	}
}

func assertOneHookLine(t *testing.T, stderr string) {
	t.Helper()
	if !strings.HasPrefix(stderr, "go-ask hook: ") || !strings.HasSuffix(stderr, "\n") || strings.Count(stderr, "\n") != 1 {
		t.Errorf("want one \"go-ask hook: ...\" line on stderr, got %q", stderr)
	}
}

// --- PermissionRequest and dialog closing -------------------------------------------

const (
	hookBashInput     = `{"command":"ls -la","description":"List files"}`
	hookQuestionInput = `{"questions":[{"question":"Go?","header":"Go","multiSelect":false,"options":[{"label":"Yes","description":""},{"label":"No","description":""}]}]}`
)

func permissionRequestInput(session, tool, input string) string {
	return `{"hook_event_name":"PermissionRequest","session_id":"` + session + `","prompt_id":"p1","cwd":"/x",` +
		`"permission_mode":"default","tool_name":"` + tool + `","tool_input":` + input + `}`
}

func postToolInput(event, session, tool, input string) string {
	return `{"hook_event_name":"` + event + `","session_id":"` + session + `","tool_name":"` + tool +
		`","tool_input":` + input + `,"tool_use_id":"toolu_1","tool_response":{}}`
}

// fastHook polls every 2 ms; the other options keep their production defaults.
var fastHook = hookOptions{Poll: 2 * time.Millisecond}

// hookRun is a hookMain running in a goroutine; done closes when it returns.
type hookRun struct {
	stdout, stderr bytes.Buffer
	code           int
	done           chan struct{}
}

func startHook(dir, stdin string, opts hookOptions) *hookRun {
	r := &hookRun{done: make(chan struct{})}
	go func() {
		defer close(r.done)
		r.code = hookMain(strings.NewReader(stdin), &r.stdout, &r.stderr, hookEnv(hookPaneID), dir, fixedNow(2000), opts)
	}()
	return r
}

// wait fails the test unless the hook returns 0 within 5 s.
func (r *hookRun) wait(t *testing.T) {
	t.Helper()
	select {
	case <-r.done:
	case <-time.After(5 * time.Second):
		t.Fatal("hook still waiting")
	}
	if r.code != 0 {
		t.Errorf("hookMain returned %d", r.code)
	}
}

func (r *hookRun) finished() bool {
	select {
	case <-r.done:
		return true
	default:
		return false
	}
}

func waitUntil(t *testing.T, what string, cond func() bool) {
	t.Helper()
	for end := time.Now().Add(5 * time.Second); time.Now().Before(end); time.Sleep(time.Millisecond) {
		if cond() {
			return
		}
	}
	t.Fatalf("timed out waiting for %s", what)
}

func hookRecords(t *testing.T, dir string) []dialogRecord {
	t.Helper()
	recs, err := listDialogs(dir, hookPaneID, allAlive)
	if err != nil {
		t.Fatal(err)
	}
	return recs
}

// waitRecords waits until the pane has n records and returns them.
func waitRecords(t *testing.T, dir string, n int) []dialogRecord {
	t.Helper()
	var recs []dialogRecord
	waitUntil(t, fmt.Sprintf("%d dialog record(s)", n), func() bool {
		recs = hookRecords(t, dir)
		return len(recs) == n
	})
	return recs
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

// writeReply puts a whole reply in place in one rename, as respond does, so the hook never
// claims a half-written one.
func writeReply(t *testing.T, dir, id, reply string) {
	t.Helper()
	tmp := filepath.Join(dialogsDir(dir, hookPaneID), "."+id+".test-reply")
	if err := os.WriteFile(tmp, []byte(reply), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(tmp, replyPath(dir, hookPaneID, id)); err != nil {
		t.Fatal(err)
	}
}

func hookDialog(t *testing.T, dir, id, session, tool, input string, ms int64) {
	t.Helper()
	h, err := inputHash(json.RawMessage(input))
	if err != nil {
		t.Fatal(err)
	}
	rec := dialogRecord{ID: id, Session: session, ToolName: tool, ToolInput: json.RawMessage(input), InputHash: h, T: ms, PID: os.Getpid()}
	if err := writeDialog(dir, hookPaneID, rec); err != nil {
		t.Fatal(err)
	}
}

func hookRecordIDs(t *testing.T, dir string) []string {
	t.Helper()
	ids := []string{}
	for _, r := range hookRecords(t, dir) {
		ids = append(ids, r.ID)
	}
	return ids
}

func TestHookPermissionRequestDelivers(t *testing.T) {
	dir := t.TempDir()
	run := startHook(dir, permissionRequestInput("s1", askUserQuestionTool, hookQuestionInput), fastHook)
	rec := waitRecords(t, dir, 1)[0]
	wantHash, err := inputHash(json.RawMessage(hookQuestionInput))
	if err != nil {
		t.Fatal(err)
	}
	if !requestIDPattern.MatchString(rec.ID) || rec.Session != "s1" || rec.PromptID != "p1" ||
		rec.ToolName != askUserQuestionTool || rec.InputHash != wantHash || rec.T != 2000 || rec.PID != os.Getpid() {
		t.Errorf("record %+v", rec)
	}
	if string(rec.ToolInput) != hookQuestionInput {
		t.Errorf("tool input %s", rec.ToolInput)
	}
	writeReply(t, dir, rec.ID, `{"answers":[["1"]]}`)
	run.wait(t)
	want := `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow","updatedInput":{"answers":{"Go?":"Yes"},"questions":[{"question":"Go?","header":"Go","multiSelect":false,"options":[{"label":"Yes","description":""},{"label":"No","description":""}]}]}}}}` + "\n"
	if run.stdout.String() != want {
		t.Errorf("stdout\n got %s\nwant %s", run.stdout.String(), want)
	}
	if run.stderr.Len() != 0 {
		t.Errorf("stderr: %q", run.stderr.String())
	}
	if !exists(takenPath(dir, hookPaneID, rec.ID)) {
		t.Error(".taken removed: respond owns it")
	}
	if exists(dialogPath(dir, hookPaneID, rec.ID)) || exists(replyPath(dir, hookPaneID, rec.ID)) {
		t.Error("record or reply left behind")
	}
}

func TestHookIgnoresInvalidReply(t *testing.T) {
	dir := t.TempDir()
	run := startHook(dir, permissionRequestInput("s1", "Bash", hookBashInput), fastHook)
	id := waitRecords(t, dir, 1)[0].ID
	bad := []string{`not json`, `{"answers":[["1"]]}`, `{"decision":"maybe"}`}
	for _, bad := range bad {
		writeReply(t, dir, id, bad)
		waitUntil(t, "the hook to drop reply "+bad, func() bool {
			return !exists(replyPath(dir, hookPaneID, id)) && !exists(claimPath(dir, hookPaneID, id)) &&
				!exists(takenPath(dir, hookPaneID, id))
		})
		if run.finished() {
			t.Fatalf("hook ended on reply %s", bad)
		}
		if !exists(dialogPath(dir, hookPaneID, id)) {
			t.Fatalf("record removed on reply %s", bad)
		}
	}
	writeReply(t, dir, id, `{"decision":"deny","message":"not now"}`)
	run.wait(t)
	want := `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"not now"}}}` + "\n"
	if run.stdout.String() != want {
		t.Errorf("stdout\n got %s\nwant %s", run.stdout.String(), want)
	}
	// Each skipped reply is one stderr line with the reason.
	lines := strings.Split(strings.TrimSuffix(run.stderr.String(), "\n"), "\n")
	if len(lines) != len(bad) {
		t.Fatalf("stderr: %q, want %d lines", run.stderr.String(), len(bad))
	}
	for i, reason := range []string{"invalid character", "permission: send decision", `unknown decision "maybe"`} {
		if !strings.HasPrefix(lines[i], "go-ask hook: dialogs: unusable reply: ") || !strings.Contains(lines[i], reason) {
			t.Errorf("stderr line %d %q, want the unusable-reply reason %q", i, lines[i], reason)
		}
	}
}

func TestHookRecordClosedByStop(t *testing.T) {
	dir := t.TempDir()
	run := startHook(dir, permissionRequestInput("s1", "Bash", hookBashInput), fastHook)
	waitRecords(t, dir, 1)
	if stderr := runHook(t, dir, hookPaneID, `{"hook_event_name":"Stop","session_id":"s1","last_assistant_message":"ok"}`, 3000); stderr != "" {
		t.Errorf("stop stderr: %q", stderr)
	}
	run.wait(t)
	if run.stdout.Len() != 0 || run.stderr.Len() != 0 {
		t.Errorf("stdout %q stderr %q", run.stdout.String(), run.stderr.String())
	}
	turns, err := readTurns(journalPath(dir, hookPaneID))
	if err != nil {
		t.Fatal(err)
	}
	if len(turns) != 1 || turns[0].Event != "stop" {
		t.Errorf("journal %+v", turns)
	}
}

func TestHookWaitEnds(t *testing.T) {
	tests := []struct {
		name  string
		setup func(*hookOptions) (trigger func())
	}{
		{"signal", func(o *hookOptions) func() {
			sig := make(chan os.Signal, 1)
			o.Signals = sig
			return func() { sig <- syscall.SIGTERM }
		}},
		{"deadline", func(o *hookOptions) func() {
			o.Deadline = 30 * time.Millisecond
			return func() {}
		}},
		{"parent change", func(o *hookOptions) func() {
			var ppid atomic.Int64
			ppid.Store(4242)
			o.PPID = func() int { return int(ppid.Load()) }
			return func() { ppid.Store(1) }
		}},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			opts := fastHook
			trigger := tc.setup(&opts)
			run := startHook(dir, permissionRequestInput("s1", "Bash", hookBashInput), opts)
			waitRecords(t, dir, 1)
			trigger()
			run.wait(t)
			if run.stdout.Len() != 0 || run.stderr.Len() != 0 {
				t.Errorf("stdout %q stderr %q", run.stdout.String(), run.stderr.String())
			}
			entries, err := os.ReadDir(dialogsDir(dir, hookPaneID))
			if err != nil {
				t.Fatal(err)
			}
			if len(entries) != 0 {
				t.Errorf("left in the dialogs dir: %v", entries)
			}
		})
	}
}

func TestHookPermissionRequestStoreError(t *testing.T) {
	dir := t.TempDir()
	// A file where the dialogs dir should be: the record cannot be written.
	if err := os.WriteFile(filepath.Join(dir, "dialogs"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	run := startHook(dir, permissionRequestInput("s1", "Bash", hookBashInput), fastHook)
	run.wait(t)
	if run.stdout.Len() != 0 {
		t.Errorf("stdout: %q", run.stdout.String())
	}
	assertOneHookLine(t, run.stderr.String())
}

func TestHookPostToolUseClosesMatching(t *testing.T) {
	dir := t.TempDir()
	hookDialog(t, dir, "aaaaaaaaaaa1", "s1", "Bash", hookBashInput, 10)
	hookDialog(t, dir, "aaaaaaaaaaa2", "s1", "Bash", hookBashInput, 20)
	hookDialog(t, dir, "aaaaaaaaaaa3", "s2", "Bash", hookBashInput, 1)
	hookDialog(t, dir, "aaaaaaaaaaa4", "s1", "Bash", `{"command":"pwd"}`, 2)
	hookDialog(t, dir, "aaaaaaaaaaa5", "s1", askUserQuestionTool, hookQuestionInput, 30)
	steps := []struct {
		stdin string
		want  []string
	}{
		// Same input, other key order and spacing: the oldest s1 Bash ls record closes.
		{postToolInput("PostToolUse", "s1", "Bash", `{ "description":"List files", "command":"ls -la" }`),
			[]string{"aaaaaaaaaaa3", "aaaaaaaaaaa4", "aaaaaaaaaaa2", "aaaaaaaaaaa5"}},
		{postToolInput("PostToolUseFailure", "s1", "Bash", hookBashInput),
			[]string{"aaaaaaaaaaa3", "aaaaaaaaaaa4", "aaaaaaaaaaa5"}},
		// PostToolUse of AskUserQuestion carries the answers; the hash ignores them.
		{postToolInput("PostToolUse", "s1", askUserQuestionTool, hookQuestionInput[:len(hookQuestionInput)-1]+`,"answers":{"Go?":"Yes"}}`),
			[]string{"aaaaaaaaaaa3", "aaaaaaaaaaa4"}},
		// Another tool name with the same input closes nothing.
		{postToolInput("PostToolUse", "s1", "Read", `{"command":"pwd"}`),
			[]string{"aaaaaaaaaaa3", "aaaaaaaaaaa4"}},
	}
	for i, st := range steps {
		if stderr := runHook(t, dir, hookPaneID, st.stdin, 100); stderr != "" {
			t.Errorf("step %d stderr: %q", i, stderr)
		}
		if got := hookRecordIDs(t, dir); !reflect.DeepEqual(got, st.want) {
			t.Errorf("step %d records %v, want %v", i, got, st.want)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "turns")); !errors.Is(err, os.ErrNotExist) {
		t.Errorf("PostToolUse wrote a journal: %v", err)
	}
}

func TestHookTurnEventsCloseSession(t *testing.T) {
	dir := t.TempDir()
	hookDialog(t, dir, "bbbbbbbbbbb1", "s1", "Bash", hookBashInput, 1)
	hookDialog(t, dir, "bbbbbbbbbbb2", "s1", askUserQuestionTool, hookQuestionInput, 2)
	hookDialog(t, dir, "bbbbbbbbbbb3", "s2", "Bash", hookBashInput, 3)
	hookDialog(t, dir, "bbbbbbbbbbb4", "s3", "Bash", hookBashInput, 4)

	runHook(t, dir, hookPaneID, `{"hook_event_name":"UserPromptSubmit","session_id":"s1","prompt_id":"p","prompt":"hi"}`, 100)
	if got, want := hookRecordIDs(t, dir), []string{"bbbbbbbbbbb3", "bbbbbbbbbbb4"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after UserPromptSubmit %v, want %v", got, want)
	}
	runHook(t, dir, hookPaneID, `{"hook_event_name":"Stop","session_id":"s2","prompt_id":"p","last_assistant_message":"done"}`, 101)
	if got, want := hookRecordIDs(t, dir), []string{"bbbbbbbbbbb4"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after Stop %v, want %v", got, want)
	}
	turns, err := readTurns(journalPath(dir, hookPaneID))
	if err != nil {
		t.Fatal(err)
	}
	if len(turns) != 2 || turns[0].Event != "prompt" || turns[0].Session != "s1" || turns[1].Event != "stop" || turns[1].Session != "s2" {
		t.Errorf("journal %+v", turns)
	}
}

func TestHookSessionStartClosesOtherSessions(t *testing.T) {
	dir := t.TempDir()
	hookDialog(t, dir, "ccccccccccc1", "s1", "Bash", hookBashInput, 1)
	hookDialog(t, dir, "ccccccccccc2", "s2", "Bash", hookBashInput, 2)
	hookDialog(t, dir, "ccccccccccc3", "s3", "Bash", hookBashInput, 3)
	runHook(t, dir, hookPaneID, `{"hook_event_name":"SessionStart","session_id":"s2","source":"clear"}`, 100)
	if got, want := hookRecordIDs(t, dir), []string{"ccccccccccc2"}; !reflect.DeepEqual(got, want) {
		t.Errorf("records %v, want %v", got, want)
	}
	turns, err := readTurns(journalPath(dir, hookPaneID))
	if err != nil {
		t.Fatal(err)
	}
	if want := []turnRecord{{Event: "ready", T: 100, Session: "s2"}}; !reflect.DeepEqual(turns, want) {
		t.Errorf("journal %+v, want %+v", turns, want)
	}
}

// fromAgent marks a hook input as a subagent's, as Claude does with agent_id.
func fromAgent(stdin, agentID string) string {
	return strings.Replace(stdin, `{"hook_event_name"`, `{"agent_id":"`+agentID+`","hook_event_name"`, 1)
}

// Claude raises the dialogs of one agent one at a time (measured live): a new PermissionRequest
// ends the wait of the older one of its session and agent, silently. Subagents raise theirs
// concurrently, so the dialogs of other agents and other sessions stay.
func TestHookPermissionRequestClosesPrevious(t *testing.T) {
	dir := t.TempDir()
	first := startHook(dir, permissionRequestInput("s1", "Bash", hookBashInput), fastHook)
	firstID := waitRecords(t, dir, 1)[0].ID
	sub := startHook(dir, fromAgent(permissionRequestInput("s1", "Bash", hookBashInput), "a1"), fastHook)
	other := startHook(dir, permissionRequestInput("s2", "Bash", hookBashInput), fastHook)
	recs := waitRecords(t, dir, 3)
	var subID string
	for _, r := range recs {
		if r.AgentID == "a1" {
			subID = r.ID
		}
	}
	if subID == "" {
		t.Fatalf("no record with agent_id a1: %+v", recs)
	}

	second := startHook(dir, permissionRequestInput("s1", askUserQuestionTool, hookQuestionInput), fastHook)
	first.wait(t)
	if first.stdout.Len() != 0 || first.stderr.Len() != 0 {
		t.Errorf("first hook: stdout %q stderr %q", first.stdout.String(), first.stderr.String())
	}
	recs = waitRecords(t, dir, 3)
	for _, r := range recs {
		if r.ID == firstID {
			t.Errorf("the older main-thread record stayed: %+v", recs)
		}
	}
	if sub.finished() || other.finished() || second.finished() {
		t.Fatal("a hook of another agent or session ended")
	}
	for _, r := range recs {
		writeReply(t, dir, r.ID, map[string]string{askUserQuestionTool: `{"answers":[["Yes"]]}`, "Bash": `{"decision":"allow"}`}[r.ToolName])
	}
	for _, r := range []*hookRun{sub, other, second} {
		r.wait(t)
		if r.stdout.Len() == 0 || r.stderr.Len() != 0 {
			t.Errorf("stdout %q stderr %q", r.stdout.String(), r.stderr.String())
		}
	}
}

// Two identical calls pending at once come from two subagents (one agent's dialogs come one at a
// time): the PostToolUse of one closes only that agent's record.
func TestHookIdenticalPendingDialogs(t *testing.T) {
	dir := t.TempDir()
	stdin := permissionRequestInput("s1", "Bash", hookBashInput)
	runs := []*hookRun{startHook(dir, fromAgent(stdin, "a1"), fastHook), startHook(dir, fromAgent(stdin, "a2"), fastHook)}
	recs := waitRecords(t, dir, 2)
	ids := map[string]string{}
	for _, r := range recs {
		ids[r.AgentID] = r.ID
	}
	writeReply(t, dir, ids["a1"], `{"decision":"allow"}`)
	waitUntil(t, "a1's hook to deliver", func() bool {
		return len(hookRecords(t, dir)) == 1 && exists(takenPath(dir, hookPaneID, ids["a1"]))
	})
	runHook(t, dir, hookPaneID, fromAgent(postToolInput("PostToolUse", "s1", "Bash", hookBashInput), "a1"), 3000)
	if got := hookRecordIDs(t, dir); !reflect.DeepEqual(got, []string{ids["a2"]}) {
		t.Errorf("records %v, want only a2's %s", got, ids["a2"])
	}
	writeReply(t, dir, ids["a2"], `{"decision":"deny","message":"no"}`)
	outputs := map[string]string{}
	for i, r := range runs {
		r.wait(t)
		if r.stderr.Len() != 0 {
			t.Errorf("stderr: %q", r.stderr.String())
		}
		outputs[[]string{"a1", "a2"}[i]] = r.stdout.String()
	}
	want := map[string]string{
		"a1": `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}` + "\n",
		"a2": `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"no"}}}` + "\n",
	}
	if !reflect.DeepEqual(outputs, want) {
		t.Errorf("outputs %q, want %q", outputs, want)
	}
}

func jsonString(s string) string {
	b, err := json.Marshal(s)
	if err != nil {
		panic(err)
	}
	return string(b)
}
