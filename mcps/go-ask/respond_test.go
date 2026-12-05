package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const respondPane = "PANE-D5-LEFT" // the blocked pane of dialogTreeJSON

// respondServer is a server over dialogTreeJSON with a short respond timeout.
func respondServer(t *testing.T, timeout time.Duration) *server {
	t.Helper()
	ctl, _ := fakeAgtermctlTree(t, dialogTreeJSON)
	return &server{ctl: ctl, dir: t.TempDir(), respondTimeout: timeout}
}

// playHook claims the reply of dialog id the way the hook does: rename it to .taken once it
// appears. keep false removes the claimed file instead (a reply the hook cannot use).
func playHook(t *testing.T, dir, paneID, id string, keep bool) chan struct{} {
	done := make(chan struct{})
	go func() {
		defer close(done)
		reply := replyPath(dir, paneID, id)
		for end := time.Now().Add(5 * time.Second); time.Now().Before(end); time.Sleep(time.Millisecond) {
			if !exists(reply) {
				continue
			}
			taken := takenPath(dir, paneID, id)
			if err := os.Rename(reply, taken); err != nil {
				t.Error(err)
				return
			}
			if !keep {
				os.Remove(taken)
			}
			return
		}
		t.Error("no reply appeared")
	}()
	return done
}

// dialogFiles lists the names in the pane's dialogs dir.
func dialogFiles(t *testing.T, dir, paneID string) []string {
	t.Helper()
	entries, err := os.ReadDir(dialogsDir(dir, paneID))
	if err != nil {
		t.Fatal(err)
	}
	var names []string
	for _, e := range entries {
		names = append(names, e.Name())
	}
	return names
}

func TestRespondDelivered(t *testing.T) {
	s := respondServer(t, 5*time.Second)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", askUserQuestionTool, questionInput, 10)
	hook := playHook(t, s.dir, respondPane, "aaaaaaaaaaaa", true)
	_, out, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Answers: [][]string{{"2"}, {"Cat", "Fish"}}})
	<-hook
	if err != nil {
		t.Fatal(err)
	}
	if !out.Delivered || out.Target != "DDDD5555-0000" || out.Name != "waiting" || out.DialogID != "aaaaaaaaaaaa" ||
		!strings.Contains(out.Detail, "answered in the terminal first") {
		t.Errorf("respond = %+v", out)
	}
	// .taken is deleted; the record stays (the real hook removes it), nothing else is left.
	if got := dialogFiles(t, s.dir, respondPane); len(got) != 1 || got[0] != "aaaaaaaaaaaa.json" {
		t.Errorf("files left: %v", got)
	}
}

func TestRespondReplyFile(t *testing.T) {
	s := respondServer(t, 30*time.Millisecond)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	// Read the reply before respond withdraws it.
	got := make(chan string, 1)
	go func() {
		for end := time.Now().Add(5 * time.Second); time.Now().Before(end); time.Sleep(time.Millisecond) {
			if data, err := os.ReadFile(replyPath(s.dir, respondPane, "aaaaaaaaaaaa")); err == nil {
				got <- string(data)
				return
			}
		}
		got <- ""
	}()
	if _, _, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "deny", Message: "not now"}); err != nil {
		t.Fatal(err)
	}
	if r := <-got; r != `{"decision":"deny","message":"not now"}`+"\n" {
		t.Errorf("reply file %q", r)
	}
}

func TestRespondTimeout(t *testing.T) {
	s := respondServer(t, 30*time.Millisecond)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	_, out, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "allow"})
	if err != nil {
		t.Fatal(err)
	}
	if out.Delivered || !strings.Contains(out.Detail, "did not take the reply within 30ms") || !strings.Contains(out.Detail, "removed") {
		t.Errorf("respond = %+v", out)
	}
	if got := dialogFiles(t, s.dir, respondPane); len(got) != 1 || got[0] != "aaaaaaaaaaaa.json" {
		t.Errorf("files left: %v, want the record only", got)
	}
}

func TestRespondContextCanceled(t *testing.T) {
	s := respondServer(t, 5*time.Second)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go func() { // cancel once the reply is written, while respond waits for the hook
		reply := replyPath(s.dir, respondPane, "aaaaaaaaaaaa")
		for end := time.Now().Add(5 * time.Second); time.Now().Before(end) && !exists(reply); time.Sleep(time.Millisecond) {
		}
		cancel()
	}()
	start := time.Now()
	_, out, err := s.respond(ctx, nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "allow"})
	if err != nil || out.Delivered || time.Since(start) > 2*time.Second {
		t.Errorf("respond = %+v, %v after %s", out, err, time.Since(start))
	}
	if exists(replyPath(s.dir, respondPane, "aaaaaaaaaaaa")) {
		t.Error("reply left behind")
	}
}

func TestRespondHookRefusesReply(t *testing.T) {
	s := respondServer(t, 5*time.Second)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	hook := playHook(t, s.dir, respondPane, "aaaaaaaaaaaa", false)
	_, out, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "allow"})
	<-hook
	if err != nil || out.Delivered || !strings.Contains(out.Detail, "could not use it") {
		t.Errorf("respond = %+v, %v", out, err)
	}
}

// TestWithdrawReply covers the timeout paths: the reply still there is removed (not delivered);
// the reply claimed right at the timeout (gone, .taken present) is delivered and .taken deleted;
// gone with no .taken is a reply the hook could not use.
func TestWithdrawReply(t *testing.T) {
	dir := t.TempDir()
	const id = "aaaaaaaaaaaa"
	if err := os.MkdirAll(dialogsDir(dir, respondPane), 0o700); err != nil {
		t.Fatal(err)
	}
	write := func(path string) {
		if err := os.WriteFile(path, []byte("{}"), 0o600); err != nil {
			t.Fatal(err)
		}
	}

	write(replyPath(dir, respondPane, id))
	if ok, detail := withdrawReply(dir, respondPane, id, time.Second); ok || !strings.Contains(detail, "within 1s") || exists(replyPath(dir, respondPane, id)) {
		t.Errorf("reply still there: %v %q", ok, detail)
	}

	write(takenPath(dir, respondPane, id))
	if ok, detail := withdrawReply(dir, respondPane, id, time.Second); !ok || !strings.Contains(detail, "Claude got the reply") || exists(takenPath(dir, respondPane, id)) {
		t.Errorf("claimed at the timeout: %v %q", ok, detail)
	}

	if ok, detail := withdrawReply(dir, respondPane, id, time.Second); ok || !strings.Contains(detail, "could not use it") {
		t.Errorf("claimed and refused: %v %q", ok, detail)
	}
}

func TestRespondAlreadyAnswered(t *testing.T) {
	s := respondServer(t, 5*time.Second)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	first := `{"decision":"allow"}`
	if err := os.WriteFile(replyPath(s.dir, respondPane, "aaaaaaaaaaaa"), []byte(first), 0o600); err != nil {
		t.Fatal(err)
	}
	_, _, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "deny"})
	if err == nil || !strings.Contains(err.Error(), "already answered") {
		t.Fatalf("second respond: %v", err)
	}
	if data, _ := os.ReadFile(replyPath(s.dir, respondPane, "aaaaaaaaaaaa")); string(data) != first {
		t.Errorf("first reply replaced: %q", data)
	}
	for _, name := range dialogFiles(t, s.dir, respondPane) {
		if strings.HasPrefix(name, ".") {
			t.Errorf("temp file left: %s", name)
		}
	}

	// A reply the hook took but respond has not collected yet also counts.
	os.Remove(replyPath(s.dir, respondPane, "aaaaaaaaaaaa"))
	if err := os.WriteFile(takenPath(s.dir, respondPane, "aaaaaaaaaaaa"), []byte(first), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "deny"}); err == nil || !strings.Contains(err.Error(), "already answered") {
		t.Errorf("respond after .taken: %v", err)
	}
}

func TestRespondRefusals(t *testing.T) {
	s := respondServer(t, 30*time.Millisecond)
	paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", askUserQuestionTool, questionInput, 10)
	stale := paneDialog(t, s.dir, respondPane, "bbbbbbbbbbbb", "Bash", `{"command":"ls"}`, 20)
	stale.PID = 999999 // its hook is gone
	if err := writeDialog(s.dir, respondPane, stale); err != nil {
		t.Fatal(err)
	}
	// A record in another pane is not this pane's dialog.
	paneDialog(t, s.dir, "PANE-F7-LEFT", "cccccccccccc", "Bash", `{"command":"ls"}`, 1)
	// A record on an idle pane: the pane must be blocked.
	idle := paneDialog(t, s.dir, "PANE-F7-LEFT", "dddddddddddd", "Bash", `{"command":"ls"}`, 2)

	for _, tc := range []struct {
		name string
		in   respondIn
		want string
	}{
		{"bad dialog id", respondIn{DialogID: "../x"}, "invalid dialog_id"},
		{"empty dialog id", respondIn{}, "invalid dialog_id"},
		{"unknown dialog", respondIn{DialogID: "eeeeeeeeeeee", Decision: "allow"}, "no pending dialog eeeeeeeeeeee"},
		{"stale dialog", respondIn{DialogID: "bbbbbbbbbbbb", Decision: "allow"}, "no pending dialog bbbbbbbbbbbb"},
		{"another pane's dialog", respondIn{DialogID: "cccccccccccc", Decision: "allow"}, "no pending dialog cccccccccccc"},
		{"not blocked", respondIn{SessionID: "idle", DialogID: idle.ID, Decision: "allow"}, "not blocked (status idle)"},
		{"bare shell", respondIn{SessionID: "shell", DialogID: "aaaaaaaaaaaa"}, "bare shell"},
		{"unknown session", respondIn{SessionID: "nope", DialogID: "aaaaaaaaaaaa"}, "no session matches"},
		{"wrong answer count", respondIn{DialogID: "aaaaaaaaaaaa", Answers: [][]string{{"Red"}}}, "2 question(s), got 1 answer(s)"},
		{"decision for a question", respondIn{DialogID: "aaaaaaaaaaaa", Decision: "allow"}, "send answers, not decision"},
		{"two on single-select", respondIn{DialogID: "aaaaaaaaaaaa", Answers: [][]string{{"Red", "Blue"}, {"Cat"}}}, "single-select"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, _, err := s.respond(context.Background(), nil, tc.in)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Errorf("err %v, want %q", err, tc.want)
			}
		})
	}
	if exists(replyPath(s.dir, respondPane, "aaaaaaaaaaaa")) || exists(replyPath(s.dir, "PANE-F7-LEFT", "cccccccccccc")) {
		t.Error("a refused respond wrote a reply")
	}

	// The caller's own pane is refused: an agent must not answer its own permission prompts.
	s.self = selfAddr{SessionID: "DDDD5555-0000", Pane: "left"}
	if _, _, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Answers: [][]string{{"Red"}, {"Cat"}}}); err == nil || !strings.Contains(err.Error(), "your own pane") {
		t.Errorf("own pane: %v", err)
	}
}

func TestRespondWithoutDialogsDir(t *testing.T) {
	s := respondServer(t, 30*time.Millisecond)
	_, _, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "allow"})
	if err == nil || !strings.Contains(err.Error(), "no pending dialog") {
		t.Errorf("err %v", err)
	}
	if _, err := os.Stat(filepath.Join(s.dir, "dialogs")); err == nil {
		t.Error("respond created the dialogs dir")
	}
}

// TestRespondEndToEnd runs the real hook on a PermissionRequest and answers it with respond
// through an MCP client: the hook prints the decision built from the answers.
func TestRespondEndToEnd(t *testing.T) {
	dir := t.TempDir()
	tree := strings.ReplaceAll(dialogTreeJSON, respondPane, hookPaneID)
	ctl, _ := fakeAgtermctlTree(t, tree)
	run := startHook(dir, permissionRequestInput("s1", askUserQuestionTool, hookQuestionInput), hookOptions{Poll: 5 * time.Millisecond})
	rec := waitRecords(t, dir, 1)[0]

	ts := httptest.NewServer(httpHandler(ctl, "", dir, "", recapDeps{}))
	t.Cleanup(ts.Close)
	cs := connect(t, ts.URL+"/mcp", http.Header{headerSessionID: {"FFFF7777-0000"}})

	var d dialogOut
	callTool(t, cs, "dialog", map[string]any{"session_id": "waiting"}, &d)
	if len(d.Dialogs) != 1 || d.Dialogs[0].DialogID != rec.ID || d.Dialogs[0].Questions[0].Options[1].Label != "No" {
		t.Fatalf("dialog = %+v", d)
	}
	var out respondOut
	callTool(t, cs, "respond", map[string]any{"session_id": "waiting", "dialog_id": rec.ID, "answers": [][]string{{"2"}}}, &out)
	run.wait(t)
	if !out.Delivered || out.Target != "DDDD5555-0000" {
		t.Errorf("respond = %+v", out)
	}
	want := `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow","updatedInput":{"answers":{"Go?":"No"},"questions":[{"question":"Go?","header":"Go","multiSelect":false,"options":[{"label":"Yes","description":""},{"label":"No","description":""}]}]}}}}` + "\n"
	if run.stdout.String() != want {
		t.Errorf("hook stdout\n got %s\nwant %s", run.stdout.String(), want)
	}
	if run.stderr.Len() != 0 {
		t.Errorf("hook stderr: %q", run.stderr.String())
	}
	if names := dialogFiles(t, dir, hookPaneID); len(names) != 0 {
		t.Errorf("files left: %v", names)
	}

	// Answering it again: the record is gone.
	res, err := cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "respond",
		Arguments: map[string]any{"session_id": "waiting", "dialog_id": rec.ID, "answers": [][]string{{"1"}}}})
	if err != nil || !res.IsError || !strings.Contains(res.Content[0].(*mcp.TextContent).Text, "no pending dialog") {
		t.Errorf("second respond over MCP: %v %+v", err, res)
	}
}
