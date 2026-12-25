package main

import (
	"context"
	"errors"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// waitEnv is a server whose request 0123456789ab (testRequest) is saved, with a tree the test can
// change while a call waits.
type waitEnv struct {
	s       *server
	journal string
	calls   func() string
	setTree func(string)
}

const waitReqID = "0123456789ab"

func newWaitEnv(t *testing.T, status string, recs ...turnRecord) waitEnv {
	t.Helper()
	ctl, calls, setTree := fakeAgtermctlTrees(t, answerTree(status, "PANE-A1-RIGHT"))
	dir := t.TempDir()
	r := testRequest(waitReqID)
	if err := saveRequest(dir, r); err != nil {
		t.Fatal(err)
	}
	e := waitEnv{s: &server{ctl: ctl, dir: dir}, journal: journalPath(dir, r.PaneID), calls: calls, setTree: setTree}
	writeTurns(t, e.journal, recs...)
	return e
}

// answer calls answer for the saved request and returns how long the call took.
func (e waitEnv) answer(t *testing.T, ctx context.Context, wait int) (answerOut, time.Duration, error) {
	t.Helper()
	start := time.Now()
	_, out, err := e.s.answer(ctx, nil, answerIn{RequestID: waitReqID, WaitSeconds: wait})
	return out, time.Since(start), err
}

// later runs f after d, and the test waits for it to end.
func later(t *testing.T, d time.Duration, f func()) {
	t.Helper()
	done := make(chan struct{})
	go func() {
		defer close(done)
		time.Sleep(d)
		f()
	}()
	t.Cleanup(func() { <-done })
}

// typed counts the writes ask made to a pane: 2 for one message, the paste and the Enter.
func typed(calls string) int { return strings.Count(calls, "session type") }

// onSent runs f once the paste and the Enter of an ask are both out.
func onSent(t *testing.T, calls func() string, f func()) {
	t.Helper()
	later(t, 0, func() {
		for end := time.Now().Add(10 * time.Second); time.Now().Before(end); time.Sleep(10 * time.Millisecond) {
			if typed(calls()) == 2 {
				f()
				return
			}
		}
		t.Error("ask sent nothing in 10s")
	})
}

func TestWaitDuration(t *testing.T) {
	for in, want := range map[int]time.Duration{
		-5: 0, 0: 0, 1: time.Second, 30: 30 * time.Second, 31: 30 * time.Second, 1 << 62: 30 * time.Second,
	} {
		if got := waitDuration(in); got != want {
			t.Errorf("waitDuration(%d) = %s, want %s", in, got, want)
		}
	}
}

// TestAskDeadline: the wait starts after the send, but the whole call stays within the 30 s limit.
func TestAskDeadline(t *testing.T) {
	start := time.Now()
	sent := start.Add(2 * time.Second)
	for _, c := range []struct{ wait, want time.Duration }{
		{5 * time.Second, 7 * time.Second},
		{28 * time.Second, 30 * time.Second},
		{30 * time.Second, 30 * time.Second},
	} {
		if got := askDeadline(start, sent, c.wait).Sub(start); got != c.want {
			t.Errorf("wait %s ends %s after the call started, want %s", c.wait, got, c.want)
		}
	}
}

// TestSettled: which results end a wait, and which can still turn into another one by themselves.
func TestSettled(t *testing.T) {
	const now = sentAt + 100_000
	for _, c := range []struct {
		name   string
		res    requestResult
		sentAt int64
		want   bool
	}{
		{"pending", requestResult{State: statePending}, now - 50_000, false},
		{"running", requestResult{State: stateRunning}, now - 50_000, false},
		{"blocked", requestResult{State: stateBlocked}, now, true},
		{"done", requestResult{State: stateDone, FinishedAt: now}, now, true},
		{"interrupted", requestResult{State: stateInterrupted, FinishedAt: now}, now, true},
		{"unsupported", requestResult{State: stateUnsupported, Final: true}, now, true},
		// The running turn stopped during the send; the message's own prompt record may be next.
		{"lost right after the send", requestResult{State: stateLost}, now - 1000, false},
		{"lost for a while", requestResult{State: stateLost}, now - 5000, true},
		// The reply is that of the turn the message was queued into; its own turn may be next.
		{"host turn just stopped", requestResult{State: stateDone, FinishedAt: now - 100, HostTurn: true}, now - 50_000, false},
		{"host turn stopped a while ago", requestResult{State: stateDone, FinishedAt: now - 5000, HostTurn: true}, now - 50_000, true},
	} {
		if got := settled(c.res, c.sentAt, now); got != c.want {
			t.Errorf("%s: settled = %v, want %v", c.name, got, c.want)
		}
	}
}

func TestAnswerWithoutWaitReturnsAtOnce(t *testing.T) {
	t.Parallel()
	e := newWaitEnv(t, "active", promptRec(at(10), mainSID, "p1", "say ALPHA"))
	out, _, err := e.answer(t, context.Background(), 0)
	if err != nil || out.State != stateRunning {
		t.Fatalf("answer = %+v, %v; want running", out, err)
	}
	if n := strings.Count(e.calls(), "tree"); n != 1 {
		t.Errorf("read the tree %d times, want one check", n)
	}
}

func TestAnswerWaitReturnsReplyEarly(t *testing.T) {
	t.Parallel()
	e := newWaitEnv(t, "active", promptRec(at(10), mainSID, "p1", "say ALPHA"))
	later(t, 300*time.Millisecond, func() { writeTurns(t, e.journal, stopRec(at(20), mainSID, "p1", "ALPHA")) })
	out, took, err := e.answer(t, context.Background(), 30)
	if err != nil || out.State != stateDone || out.Reply != "ALPHA" {
		t.Fatalf("answer = %+v, %v; want done ALPHA", out, err)
	}
	if took < 300*time.Millisecond || took > 10*time.Second {
		t.Errorf("took %s, want soon after the reply at 300ms", took)
	}
}

func TestAnswerWaitExpires(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		recs  []turnRecord
		state string
	}{
		"running": {recs(promptRec(at(10), mainSID, "p1", "say ALPHA")), stateRunning},
		"pending": {nil, statePending},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			e := newWaitEnv(t, "active", c.recs...)
			out, took, err := e.answer(t, context.Background(), 1)
			if err != nil {
				t.Fatalf("an expired wait is not an error: %v", err)
			}
			if out.State != c.state || out.RequestID != waitReqID || out.Final {
				t.Errorf("answer = %+v, want %s for %s", out, c.state, waitReqID)
			}
			if strings.Contains(out.Detail, "unavailable") {
				t.Errorf("detail %q blames the tree for the end of the wait", out.Detail)
			}
			if took < time.Second || took > 6*time.Second {
				t.Errorf("took %s, want about 1s", took)
			}
		})
	}
}

// TestAnswerWaitHungTree: an agtermctl that hangs during the wait does not hold the call past its
// limit; the last state read is returned.
func TestAnswerWaitHungTree(t *testing.T) {
	t.Parallel()
	e := newWaitEnv(t, "active", promptRec(at(10), mainSID, "p1", "say ALPHA"))
	dir := t.TempDir()
	bin := filepath.Join(dir, "agtermctl")
	script := "#!/bin/sh\nif [ -e '" + dir + "/seen' ]; then exec sleep 12; fi\ntouch '" + dir + "/seen'\nexec '" + e.s.ctl.bin + "' \"$@\"\n"
	if err := os.WriteFile(bin, []byte(script), 0o700); err != nil {
		t.Fatal(err)
	}
	e.s.ctl = agtermctl{bin: bin}
	out, took, err := e.answer(t, context.Background(), 1)
	if err != nil || out.State != stateRunning || out.Detail != "" {
		t.Errorf("answer = %+v, %v; want the running state read before the hang", out, err)
	}
	if took > 6*time.Second {
		t.Errorf("took %s, want about 1s", took)
	}
}

// TestAnswerWaitSettledAtOnce: a state that waiting does not change comes back from the first check.
func TestAnswerWaitSettledAtOnce(t *testing.T) {
	t.Parallel()
	prompt := promptRec(at(10), mainSID, "p1", "say ALPHA")
	stop := stopRec(at(20), mainSID, "p1", "ALPHA")
	for _, c := range []struct {
		name   string
		status string
		recs   []turnRecord
		agent  string
		state  string
		final  bool
	}{
		{"blocked", "blocked", recs(prompt), "claude", stateBlocked, false},
		{"done, not final", "completed", recs(prompt, stop), "claude", stateDone, false},
		{"done, final", "completed", recs(prompt, stop, promptRec(at(30), mainSID, "p2", "next")), "claude", stateDone, true},
		{"interrupted", "active", recs(prompt, promptRec(at(30), mainSID, "p2", "next")), "claude", stateInterrupted, false},
		{"lost", "completed", recs(stop), "claude", stateLost, false},
		{"unsupported", "active", nil, "codex", stateUnsupported, true},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			e := newWaitEnv(t, c.status, c.recs...)
			r := testRequest(waitReqID)
			r.Agent = c.agent
			if err := saveRequest(e.s.dir, r); err != nil {
				t.Fatal(err)
			}
			if c.state == stateBlocked {
				paneDialog(t, e.s.dir, "PANE-A1-RIGHT", "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
			}
			out, _, err := e.answer(t, context.Background(), 3)
			if err != nil || out.State != c.state || out.Final != c.final {
				t.Fatalf("answer = %+v, %v; want %s, final %v", out, err, c.state, c.final)
			}
			if c.state == stateBlocked && (len(out.Dialogs) != 1 || out.Dialogs[0].DialogID != "aaaaaaaaaaaa") {
				t.Errorf("dialogs %+v, want the pending one", out.Dialogs)
			}
			if n := strings.Count(e.calls(), "tree"); n > 1 {
				t.Errorf("checked %d times, want once", n)
			}
		})
	}
}

func TestAnswerWaitTurnsBlocked(t *testing.T) {
	t.Parallel()
	e := newWaitEnv(t, "active", promptRec(at(10), mainSID, "p1", "say ALPHA"))
	paneDialog(t, e.s.dir, "PANE-A1-RIGHT", "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 10)
	later(t, 300*time.Millisecond, func() { e.setTree(answerTree("blocked", "PANE-A1-RIGHT")) })
	out, took, err := e.answer(t, context.Background(), 30)
	if err != nil || out.State != stateBlocked || len(out.Dialogs) != 1 {
		t.Fatalf("answer = %+v, %v; want blocked with its dialog", out, err)
	}
	if took > 10*time.Second {
		t.Errorf("took %s, want soon after the pane turned blocked", took)
	}
}

func TestAnswerWaitCanceled(t *testing.T) {
	t.Parallel()
	e := newWaitEnv(t, "active", promptRec(at(10), mainSID, "p1", "say ALPHA"))
	ctx, cancel := context.WithCancel(context.Background())
	later(t, 300*time.Millisecond, cancel)
	_, took, err := e.answer(t, ctx, 30)
	if !errors.Is(err, context.Canceled) {
		t.Errorf("err %v, want context.Canceled", err)
	}
	if took > 10*time.Second {
		t.Errorf("took %s after a cancel at 300ms", took)
	}
}

func askEnv(t *testing.T) (s *server, calls func() string, journal string) {
	t.Helper()
	ctl, calls := fakeAgtermctlTree(t, treeJSON)
	dir := t.TempDir()
	return &server{ctl: ctl, dir: dir}, calls, journalPath(dir, "PANE-A1-LEFT")
}

func TestAskWithoutWait(t *testing.T) {
	t.Parallel()
	s, _, _ := askEnv(t)
	_, out, err := s.ask(context.Background(), nil, askIn{Text: "say ALPHA", SessionID: "AAAA1111-0000"})
	if err != nil || !out.Sent || out.Answer != nil {
		t.Errorf("ask = %+v, %v; want sent and no answer", out, err)
	}
}

func TestAskWaitReturnsReplyEarly(t *testing.T) {
	t.Parallel()
	s, calls, journal := askEnv(t)
	onSent(t, calls, func() {
		now := time.Now().UnixMilli()
		writeTurns(t, journal, promptRec(now, mainSID, "p1", "say ALPHA"), stopRec(now+1, mainSID, "p1", "ALPHA"))
	})
	start := time.Now()
	_, out, err := s.ask(context.Background(), nil, askIn{Text: "say ALPHA", SessionID: "AAAA1111-0000", WaitSeconds: 30})
	if err != nil || !out.Sent || out.Answer == nil {
		t.Fatalf("ask = %+v, %v; want an answer", out, err)
	}
	if a := out.Answer; a.State != stateDone || a.Reply != "ALPHA" || a.RequestID != out.RequestID {
		t.Errorf("answer = %+v, want done ALPHA for %s", a, out.RequestID)
	}
	if took := time.Since(start); took > 12*time.Second {
		t.Errorf("took %s, want soon after the reply", took)
	}
}

func TestAskWaitExpires(t *testing.T) {
	t.Parallel()
	s, calls, _ := askEnv(t)
	_, out, err := s.ask(context.Background(), nil, askIn{Text: "say ALPHA", SessionID: "AAAA1111-0000", WaitSeconds: 1})
	if err != nil || !out.Sent || out.RequestID == "" || out.Answer == nil || out.Answer.State != statePending {
		t.Fatalf("ask = %+v, %v; want sent and pending", out, err)
	}
	if n := typed(calls()); n != 2 {
		t.Errorf("%d writes to the pane, want one paste and one Enter", n)
	}
}

// TestAskWaitCanceled: a cancel during the wait ends it, and the message stays sent once, with
// its request saved, so answer still gets the reply.
func TestAskWaitCanceled(t *testing.T) {
	t.Parallel()
	s, calls, journal := askEnv(t)
	ctx, cancel := context.WithCancel(context.Background())
	onSent(t, calls, func() { time.Sleep(300 * time.Millisecond); cancel() })
	start := time.Now()
	_, out, err := s.ask(ctx, nil, askIn{Text: "say ALPHA", SessionID: "AAAA1111-0000", WaitSeconds: 30})
	if err != nil || !out.Sent || out.RequestID == "" || !strings.Contains(out.Detail, "Do not send it again") {
		t.Fatalf("ask = %+v, %v; want sent with a detail", out, err)
	}
	if took := time.Since(start); took > 12*time.Second {
		t.Errorf("took %s, want an end soon after the cancel", took)
	}
	now := time.Now().UnixMilli()
	writeTurns(t, journal, promptRec(now, mainSID, "p1", "say ALPHA"), stopRec(now+1, mainSID, "p1", "ALPHA"))
	_, ans, err := s.answer(context.Background(), nil, answerIn{})
	if err != nil || ans.RequestID != out.RequestID || ans.Reply != "ALPHA" {
		t.Errorf("answer = %+v, %v; want ALPHA for %s", ans, err, out.RequestID)
	}
	if n := typed(calls()); n != 2 {
		t.Errorf("%d writes to the pane, want one paste and one Enter", n)
	}
}

// TestAskWaitFailureStillSent: an error while waiting must not read as a failed ask, or the
// caller sends the message twice.
func TestAskWaitFailureStillSent(t *testing.T) {
	t.Parallel()
	s, _, journal := askEnv(t)
	if err := os.MkdirAll(journal, 0o700); err != nil { // a directory cannot be read as a journal
		t.Fatal(err)
	}
	_, out, err := s.ask(context.Background(), nil, askIn{Text: "hi", SessionID: "AAAA1111-0000", WaitSeconds: 5})
	if err != nil || !out.Sent || out.RequestID == "" || out.Answer != nil ||
		!strings.Contains(out.Detail, "turn journal") || !strings.Contains(out.Detail, "Do not send it again") {
		t.Errorf("ask = %+v, %v; want sent with the journal error in detail", out, err)
	}
}

// TestHTTPWaitBlocksNobody: while one call waits, the same MCP session and another one get their
// calls served, and a client's cancel ends the wait on the server.
func TestHTTPWaitBlocksNobody(t *testing.T) {
	t.Parallel()
	e := newWaitEnv(t, "active", promptRec(at(10), mainSID, "p1", "say ALPHA"))
	ts := httptest.NewServer(httpHandler(e.s.ctl, "", e.s.dir, "", recapDeps{}))
	t.Cleanup(ts.Close)
	a, b := connect(t, ts.URL+"/mcp", nil), connect(t, ts.URL+"/mcp", nil)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	ended := make(chan error, 1)
	go func() {
		_, err := a.CallTool(ctx, &mcp.CallToolParams{Name: "answer",
			Arguments: map[string]any{"request_id": waitReqID, "wait_seconds": 30}})
		ended <- err
	}()
	trees := func() int { return strings.Count(e.calls(), "tree") }
	for end := time.Now().Add(10 * time.Second); trees() < 2; time.Sleep(10 * time.Millisecond) {
		if time.Now().After(end) {
			t.Fatal("the call does not wait")
		}
	}

	for name, cs := range map[string]*mcp.ClientSession{"same session": a, "other session": b} {
		start := time.Now()
		var out answerOut
		callTool(t, cs, "answer", map[string]any{"request_id": waitReqID}, &out)
		if took := time.Since(start); out.State != stateRunning || took > 5*time.Second {
			t.Errorf("%s: %s after %s, want running at once", name, out.State, took)
		}
	}
	select {
	case err := <-ended:
		t.Fatalf("the waiting call ended early: %v", err)
	default:
	}

	cancel()
	if err := <-ended; !errors.Is(err, context.Canceled) {
		t.Errorf("canceled call: %v", err)
	}
	time.Sleep(answerPoll) // a check under way may still finish
	n := trees()
	time.Sleep(3 * answerPoll)
	if got := trees(); got != n {
		t.Errorf("the server still polls after the cancel: %d checks, then %d", n, got)
	}
}

func TestWaitToolDescriptions(t *testing.T) {
	ts := httptest.NewServer(httpHandler(fakeAgtermctl(t), "", t.TempDir(), "", recapDeps{}))
	t.Cleanup(ts.Close)
	res, err := connect(t, ts.URL+"/mcp", nil).ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, tool := range res.Tools {
		if tool.Name != "ask" && tool.Name != "answer" {
			continue
		}
		if !strings.Contains(tool.Description, "wait_seconds") || strings.Contains(tool.Description, "never waits") {
			t.Errorf("%s does not explain wait_seconds: %s", tool.Name, tool.Description)
		}
		if props := tool.InputSchema.(map[string]any)["properties"].(map[string]any); props["wait_seconds"] == nil {
			t.Errorf("%s has no wait_seconds argument", tool.Name)
		}
	}
}
