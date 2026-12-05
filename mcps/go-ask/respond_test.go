package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"syscall"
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

// playHook runs the hook's own claimReply against rec until the reply is claimed or refused, and
// sends the decision it got (nil for a refused reply). A rec that differs from the stored record
// plays a hook that cannot use the reply.
func playHook(t *testing.T, dir, paneID string, rec dialogRecord) chan []byte {
	got := make(chan []byte, 1)
	go func() {
		reply := replyPath(dir, paneID, rec.ID)
		for end := time.Now().Add(5 * time.Second); time.Now().Before(end); time.Sleep(time.Millisecond) {
			if !exists(reply) {
				continue
			}
			decision, ok, err := claimReply(dir, paneID, rec)
			if err != nil {
				t.Error(err)
			}
			if ok || !exists(reply) {
				got <- decision
				return
			}
		}
		t.Error("no reply appeared")
		got <- nil
	}()
	return got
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
	rec := paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", askUserQuestionTool, questionInput, 10)
	hook := playHook(t, s.dir, respondPane, rec)
	_, out, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Answers: [][]string{{"2"}, {"Cat", "Fish"}}})
	decision := <-hook
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(decision), `"answers":{"Which color?":"Blue","Which pets?":"Cat, Fish"}`) {
		t.Errorf("hook decision %s", decision)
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
	rec := paneDialog(t, s.dir, respondPane, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	// The hook's record is a question, so a decision reply fails its buildDecision.
	rec.ToolName, rec.ToolInput = askUserQuestionTool, json.RawMessage(questionInput)
	hook := playHook(t, s.dir, respondPane, rec)
	_, out, err := s.respond(context.Background(), nil, respondIn{DialogID: "aaaaaaaaaaaa", Decision: "allow"})
	if decision := <-hook; decision != nil {
		t.Errorf("hook used the reply: %s", decision)
	}
	if err != nil || out.Delivered || !strings.Contains(out.Detail, "could not use it") {
		t.Errorf("respond = %+v, %v", out, err)
	}
	if got := dialogFiles(t, s.dir, respondPane); len(got) != 1 || got[0] != "aaaaaaaaaaaa.json" {
		t.Errorf("files left: %v, want the record only", got)
	}
}

// TestClaimReply covers each reply state the hook meets: none, unparsable, failing buildDecision
// (removed, never a .taken) and usable (renamed to .taken only then).
func TestClaimReply(t *testing.T) {
	dir := t.TempDir()
	const id = "aaaaaaaaaaaa"
	rec := paneDialog(t, dir, respondPane, id, "Bash", `{"command":"ls"}`, 10)
	reply, taken := replyPath(dir, respondPane, id), takenPath(dir, respondPane, id)

	if d, ok, err := claimReply(dir, respondPane, rec); d != nil || ok || err != nil {
		t.Errorf("no reply: %s %v %v", d, ok, err)
	}
	for _, bad := range []string{"not json", `{"answers":[["1"]]}`, `{"decision":"maybe"}`, ""} {
		if err := os.WriteFile(reply, []byte(bad), 0o600); err != nil {
			t.Fatal(err)
		}
		if d, ok, err := claimReply(dir, respondPane, rec); d != nil || ok || err != nil {
			t.Errorf("reply %q: %s %v %v", bad, d, ok, err)
		}
		if exists(reply) || exists(taken) {
			t.Errorf("reply %q: reply %v, .taken %v; want both gone", bad, exists(reply), exists(taken))
		}
	}
	if err := os.WriteFile(reply, []byte(`{"decision":"allow"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	d, ok, err := claimReply(dir, respondPane, rec)
	if !ok || err != nil || string(d) != `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}` {
		t.Errorf("usable reply: %s %v %v", d, ok, err)
	}
	if exists(reply) || !exists(taken) {
		t.Errorf("usable reply: reply %v, .taken %v; want .taken only", exists(reply), exists(taken))
	}
	if err := os.Remove(taken); err != nil {
		t.Fatal(err)
	}
	// An unreadable reply is an error; it is left in place and no .taken is made.
	if err := os.Mkdir(reply, 0o700); err != nil {
		t.Fatal(err)
	}
	if d, ok, err := claimReply(dir, respondPane, rec); d != nil || ok || err == nil {
		t.Errorf("unreadable reply: %s %v %v", d, ok, err)
	}
	if !exists(reply) || exists(taken) {
		t.Errorf("unreadable reply: reply %v, .taken %v; want the reply only", exists(reply), exists(taken))
	}
}

// TestClaimReplyReadsBeforeRename makes the reply a FIFO, so the hook's read blocks until the test
// writes it: while the hook has not read the reply there must be no .taken, because respond
// reports delivered as soon as it sees one. Then an unusable reply leaves no .taken at all and a
// usable one becomes .taken.
func TestClaimReplyReadsBeforeRename(t *testing.T) {
	dir := t.TempDir()
	const id = "aaaaaaaaaaaa"
	rec := paneDialog(t, dir, respondPane, id, "Bash", `{"command":"ls"}`, 10)
	reply, taken := replyPath(dir, respondPane, id), takenPath(dir, respondPane, id)
	for _, tc := range []struct {
		reply string
		ok    bool
	}{{"not json", false}, {`{"decision":"maybe"}`, false}, {`{"decision":"deny"}`, true}} {
		if err := syscall.Mkfifo(reply, 0o600); err != nil {
			t.Fatal(err)
		}
		type result struct {
			ok  bool
			err error
		}
		done := make(chan result, 1)
		go func() {
			_, ok, err := claimReply(dir, respondPane, rec)
			done <- result{ok, err}
		}()
		time.Sleep(50 * time.Millisecond)
		if exists(taken) {
			t.Fatalf("reply %q: .taken exists before the hook read the reply", tc.reply)
		}
		w, err := os.OpenFile(reply, os.O_WRONLY, 0)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := w.WriteString(tc.reply); err != nil {
			t.Fatal(err)
		}
		w.Close()
		r := <-done
		if r.ok != tc.ok || r.err != nil {
			t.Errorf("reply %q: ok %v, err %v; want ok %v", tc.reply, r.ok, r.err, tc.ok)
		}
		if exists(reply) || exists(taken) != tc.ok {
			t.Errorf("reply %q: reply %v, .taken %v", tc.reply, exists(reply), exists(taken))
		}
		os.Remove(taken)
	}
}

// TestRespondClaimRace races the real claimReply against respond: half the runs report the moment
// the reply is gone, half withdraw it after a few microseconds. respond reports delivered exactly when
// the hook got a decision.
func TestRespondClaimRace(t *testing.T) {
	dir := t.TempDir()
	const id = "aaaaaaaaaaaa"
	for i := range 300 {
		rec := paneDialog(t, dir, respondPane, id, "Bash", `{"command":"ls"}`, 10)
		stop := make(chan struct{})
		got := make(chan bool, 1)
		go func() {
			for {
				select {
				case <-stop:
					got <- false
					return
				default:
				}
				_, ok, err := claimReply(dir, respondPane, rec)
				if err != nil {
					t.Error(err)
				}
				if ok {
					got <- true
					return
				}
			}
		}()
		if err := createReply(dir, respondPane, id, []byte(`{"decision":"allow"}`)); err != nil {
			t.Fatal(err)
		}
		var delivered bool
		var detail string
		if i%2 == 0 {
			// awaitTaken's own check without its 20 ms tick: report as soon as the reply is gone.
			for exists(replyPath(dir, respondPane, id)) {
			}
			delivered, detail = replyClaimed(dir, respondPane, id)
		} else {
			// A timeout short enough that the withdraw meets the claim.
			delivered, detail = awaitTaken(context.Background(), dir, respondPane, id, time.Duration(i%20)*10*time.Microsecond)
		}
		close(stop)
		if hookGot := <-got; hookGot != delivered {
			t.Fatalf("run %d: respond delivered %v (%s), hook got a decision %v", i, delivered, detail, hookGot)
		}
		for _, p := range []string{replyPath(dir, respondPane, id), takenPath(dir, respondPane, id)} {
			if exists(p) {
				t.Fatalf("run %d: %s left", i, p)
			}
		}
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
