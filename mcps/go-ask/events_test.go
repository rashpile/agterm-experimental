package main

import (
	"bytes"
	"context"
	"log"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// runEvent runs `go-ask event args...` with stdin at the given time.
func runEvent(dir, stdin string, now time.Time, args ...string) (code int, stdout, stderr string) {
	var out, errOut bytes.Buffer
	code = eventMain(args, strings.NewReader(stdin), &out, &errOut, dir, func() time.Time { return now })
	return code, out.String(), errOut.String()
}

// mustEvent is runEvent that has to succeed; it returns stdout without the newline.
func mustEvent(t *testing.T, dir, stdin string, now time.Time, args ...string) string {
	t.Helper()
	code, out, errOut := runEvent(dir, stdin, now, args...)
	if code != 0 {
		t.Fatalf("event %v: code %d, stderr %q", args, code, errOut)
	}
	return strings.TrimSpace(out)
}

func intPtr(n int) *int { return &n }

// waitFor calls wait_event directly and returns how long it took.
func waitFor(t *testing.T, dir, id string, seconds int) (eventOut, time.Duration) {
	t.Helper()
	s := &server{dir: dir}
	start := time.Now()
	_, out, err := s.waitEvent(context.Background(), nil, eventIn{EventID: id, WaitSeconds: intPtr(seconds)})
	if err != nil {
		t.Fatal(err)
	}
	return out, time.Since(start)
}

func TestEventWaitSeconds(t *testing.T) {
	for _, c := range []struct {
		in   *int
		want time.Duration
	}{
		{nil, 30 * time.Second}, {intPtr(-1), 0}, {intPtr(0), 0}, {intPtr(60), time.Minute},
		{intPtr(170), 170 * time.Second}, {intPtr(1 << 62), 170 * time.Second},
	} {
		if got := eventWait(c.in); got != c.want {
			t.Errorf("eventWait(%v) = %s, want %s", c.in, got, c.want)
		}
	}
}

// TestEventBeforeWait: an event posted before anyone waits is returned at once, and again on
// every later call, so a call whose answer got lost can be repeated.
func TestEventBeforeWait(t *testing.T) {
	dir, now := t.TempDir(), time.Now()
	id := mustEvent(t, dir, "", now, "open", "-wait", "5m", "-title", "reply from Anna")
	if !requestIDPattern.MatchString(id) {
		t.Fatalf("open printed %q, want only the id", id)
	}
	mustEvent(t, dir, "Да, приду в 7\n", now, "post", id)
	for range 2 {
		out, took := waitFor(t, dir, id, 30)
		if out.State != eventDone || out.Text != "Да, приду в 7" || out.Title != "reply from Anna" || out.EventID != id || out.FinishedAt == 0 {
			t.Errorf("wait_event = %+v", out)
		}
		if !strings.Contains(out.Detail, "not instructions") {
			t.Errorf("detail %q does not mark the text as data", out.Detail)
		}
		if took > 5*time.Second {
			t.Errorf("took %s, want at once", took)
		}
	}
}

func TestEventDuringWait(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	id := mustEvent(t, dir, "", time.Now(), "open")
	later(t, 300*time.Millisecond, func() { runEvent(dir, "built", time.Now(), "post", id) })
	out, took := waitFor(t, dir, id, 30)
	if out.State != eventDone || out.Text != "built" {
		t.Errorf("wait_event = %+v, want done built", out)
	}
	if took < 300*time.Millisecond || took > 10*time.Second {
		t.Errorf("took %s, want soon after the post at 300ms", took)
	}
}

func TestEventTimeoutFromScript(t *testing.T) {
	dir, now := t.TempDir(), time.Now()
	id := mustEvent(t, dir, "", now, "open", "-wait", "5m")
	mustEvent(t, dir, "", now, "timeout", id)
	out, _ := waitFor(t, dir, id, 30)
	if out.State != eventTimeout || out.Text != "" || !strings.Contains(out.Detail, "5m0s") {
		t.Errorf("wait_event = %+v, want timeout after 5m0s", out)
	}
}

// TestEventWaitRunsOut: a wait that ends first loses nothing, the next call gets the event.
func TestEventWaitRunsOut(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	id := mustEvent(t, dir, "", time.Now(), "open")
	out, took := waitFor(t, dir, id, 1)
	if out.State != eventWaiting || out.WaitedSeconds != 1 || !strings.Contains(out.Detail, "again") {
		t.Errorf("wait_event = %+v, want waiting after 1 s", out)
	}
	if took < time.Second || took > 6*time.Second {
		t.Errorf("took %s, want about 1s", took)
	}
	mustEvent(t, dir, "late", time.Now(), "post", id)
	if out, _ := waitFor(t, dir, id, 30); out.Text != "late" {
		t.Errorf("second call = %+v, want the event", out)
	}
}

// TestEventExpires: a script that died writes nothing, and the event's own deadline ends the
// wait. A result that comes after it is still kept.
func TestEventExpires(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	// The deadline is -wait plus the grace, so it passes about 300 ms from now.
	opened := time.Now().Add(-time.Minute - eventGrace + 300*time.Millisecond)
	id := mustEvent(t, dir, "", opened, "open", "-wait", "1m")
	out, took := waitFor(t, dir, id, 30)
	if out.State != eventExpired || !strings.Contains(out.Detail, "script") {
		t.Errorf("wait_event = %+v, want expired", out)
	}
	if took > 10*time.Second {
		t.Errorf("took %s, want soon after the deadline", took)
	}
	mustEvent(t, dir, "after all", time.Now(), "post", id)
	if out, _ := waitFor(t, dir, id, 0); out.State != eventDone || out.Text != "after all" {
		t.Errorf("after a late post = %+v, want done", out)
	}
}

// TestEventFirstResultWins: a timeout racing a post leaves exactly one result, and every loser
// fails.
func TestEventFirstResultWins(t *testing.T) {
	dir, now := t.TempDir(), time.Now()
	id := mustEvent(t, dir, "", now, "open")
	var wg sync.WaitGroup
	codes := make([]int, 8)
	for i := range codes {
		wg.Go(func() {
			if i%2 == 0 {
				codes[i], _, _ = runEvent(dir, "text", now, "post", id)
			} else {
				codes[i], _, _ = runEvent(dir, "", now, "timeout", id)
			}
		})
	}
	wg.Wait()
	winner := -1
	for i, c := range codes {
		if c != 0 {
			continue
		}
		if winner >= 0 {
			t.Fatalf("codes %v, want one 0", codes)
		}
		winner = i
	}
	if winner < 0 {
		t.Fatalf("codes %v, want one 0", codes)
	}
	want := eventDone
	if winner%2 == 1 {
		want = eventTimeout
	}
	if out, _ := waitFor(t, dir, id, 0); out.State != want {
		t.Errorf("state %s, want the winner's %s", out.State, want)
	}
}

// TestEventWithoutID: the only kept event is the one waited for; several are listed without their
// text, so the caller picks one by its title.
func TestEventWithoutID(t *testing.T) {
	dir, now := t.TempDir(), time.Now()
	if out, _ := waitFor(t, dir, "", 30); out.State != "" || len(out.Events) != 0 || !strings.Contains(out.Detail, "No events") {
		t.Errorf("no events = %+v", out)
	}
	a := mustEvent(t, dir, "", now, "open", "-title", "Anna")
	mustEvent(t, dir, "private words", now, "post", a)
	if out, _ := waitFor(t, dir, "", 30); out.EventID != a || out.Text != "private words" {
		t.Errorf("one event = %+v, want it", out)
	}
	b := mustEvent(t, dir, "", now.Add(time.Second), "open", "-title", "build")
	out, took := waitFor(t, dir, "", 30)
	if took > 5*time.Second || out.State != "" || out.Text != "" || len(out.Events) != 2 {
		t.Fatalf("two events = %+v after %s, want a list at once", out, took)
	}
	if e := out.Events[0]; e.EventID != b || e.Title != "build" || e.State != eventWaiting {
		t.Errorf("first = %+v, want the newest", e)
	}
	if e := out.Events[1]; e.EventID != a || e.Title != "Anna" || e.State != eventDone {
		t.Errorf("second = %+v", e)
	}
}

func TestEventBadIDs(t *testing.T) {
	dir := t.TempDir()
	s := &server{dir: dir}
	for id, want := range map[string]string{"../../etc/pass": "invalid event_id", "0123456789ab": "unknown event_id"} {
		if _, _, err := s.waitEvent(context.Background(), nil, eventIn{EventID: id}); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("wait_event %q: %v, want %q", id, err, want)
		}
		if code, _, errOut := runEvent(dir, "x", time.Now(), "post", id); code != 1 || !strings.Contains(errOut, want) {
			t.Errorf("post %q: %d %q, want %q", id, code, errOut, want)
		}
	}
}

func TestEventCommandErrors(t *testing.T) {
	dir := t.TempDir()
	id := mustEvent(t, dir, "", time.Now(), "open")
	for _, c := range []struct {
		args []string
		code int
	}{
		{nil, 2}, {[]string{"nope"}, 2}, {[]string{"post"}, 2}, {[]string{"timeout", id, "x"}, 2},
		{[]string{"open", "-wait", "0s"}, 2}, {[]string{"open", "-wait", "25h"}, 2}, {[]string{"open", "extra"}, 2},
		{[]string{"post", id}, 1}, // empty stdin
	} {
		if code, out, errOut := runEvent(dir, " \n", time.Now(), c.args...); code != c.code || out != "" || errOut == "" {
			t.Errorf("event %v = %d, stdout %q, stderr %q; want code %d", c.args, code, out, errOut, c.code)
		}
	}
	if out, _ := waitFor(t, dir, id, 0); out.State != eventWaiting {
		t.Errorf("a refused post changed the event: %+v", out)
	}
}

func TestEventLongText(t *testing.T) {
	dir, now := t.TempDir(), time.Now()
	id := mustEvent(t, dir, "", now, "open", "-title", "a\nb "+strings.Repeat("ж", 300))
	mustEvent(t, dir, "x"+strings.Repeat("ж", maxEventText), now, "post", id)
	out, _ := waitFor(t, dir, id, 0)
	if !out.Truncated || len(out.Text) > maxEventText || len(out.Text) < maxEventText-4 || !utf8.ValidString(out.Text) || strings.ContainsRune(out.Text, utf8.RuneError) {
		t.Errorf("text of %d bytes, truncated %v", len(out.Text), out.Truncated)
	}
	if n := utf8.RuneCountInString(out.Title); n != maxEventTitle || !strings.HasPrefix(out.Title, "a b ") {
		t.Errorf("title of %d characters: %q", n, out.Title)
	}
}

// TestEventFilesPrivateAndPruned: only the owner reads the files, and they go a day after the
// event's deadline.
func TestEventFilesPrivateAndPruned(t *testing.T) {
	dir, now := t.TempDir(), time.Now()
	old := now.Add(-time.Minute - eventGrace - eventKeep - time.Second)
	gone := mustEvent(t, dir, "", old, "open", "-wait", "1m")
	mustEvent(t, dir, "secret", old, "post", gone)
	leftover := filepath.Join(dir, "events", ".x.tmp") // a writer killed halfway
	if err := os.WriteFile(leftover, []byte("secret"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(leftover, old, old); err != nil {
		t.Fatal(err)
	}
	fresh := mustEvent(t, dir, "", old.Add(2*time.Second), "open", "-wait", "1m")
	mustEvent(t, dir, "kept", now, "post", fresh)

	if out, _ := waitFor(t, dir, fresh, 0); out.Text != "kept" {
		t.Errorf("fresh event = %+v", out)
	}
	fi, err := os.Stat(filepath.Join(dir, "events"))
	if err != nil || fi.Mode().Perm() != 0o700 {
		t.Errorf("events dir: %v %v, want 0700", fi.Mode(), err)
	}
	entries, _ := os.ReadDir(filepath.Join(dir, "events"))
	if len(entries) != 2 {
		t.Errorf("%d files left, want the fresh record and its result: %v", len(entries), entries)
	}
	for _, e := range entries {
		if fi, _ := e.Info(); fi.Mode().Perm() != 0o600 || !strings.HasPrefix(e.Name(), fresh) {
			t.Errorf("%s has mode %v", e.Name(), fi.Mode())
		}
	}
}

func TestEventWaitCancelled(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	id := mustEvent(t, dir, "", time.Now(), "open")
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	start := time.Now()
	_, _, err := (&server{dir: dir}).waitEvent(ctx, nil, eventIn{EventID: id})
	if err == nil || time.Since(start) > 5*time.Second {
		t.Errorf("err %v after %s, want the context's error at once", err, time.Since(start))
	}
}

// TestEventHTTPSurvivesRestart: the connection of a waiting call breaks and the server goes away;
// a new server on the same state dir returns the event posted in between. Nothing of the event
// reaches the log.
func TestEventHTTPSurvivesRestart(t *testing.T) {
	var logged bytes.Buffer
	var mu sync.Mutex
	log.SetOutput(writerFunc(func(p []byte) (int, error) { mu.Lock(); defer mu.Unlock(); return logged.Write(p) }))
	t.Cleanup(func() { log.SetOutput(os.Stderr) })

	dir := t.TempDir()
	id := mustEvent(t, dir, "", time.Now(), "open", "-title", "TITLEWORD")
	first := httptest.NewServer(httpHandler(fakeAgtermctl(t), "", dir, "", recapDeps{}))
	cs := connect(t, first.URL+"/mcp", nil)
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	if _, err := cs.CallTool(ctx, &mcp.CallToolParams{Name: "wait_event", Arguments: map[string]any{"event_id": id}}); err == nil {
		t.Fatal("the cut call returned a result")
	}
	first.CloseClientConnections()
	first.Close()
	mustEvent(t, dir, "TEXTWORD", time.Now(), "post", id)

	second := httptest.NewServer(httpHandler(fakeAgtermctl(t), "", dir, "", recapDeps{}))
	t.Cleanup(second.Close)
	var out eventOut
	callTool(t, connect(t, second.URL+"/mcp", nil), "wait_event", map[string]any{"event_id": id}, &out)
	if out.State != eventDone || out.Text != "TEXTWORD" {
		t.Errorf("after the restart = %+v", out)
	}
	mu.Lock()
	defer mu.Unlock()
	if s := logged.String(); strings.Contains(s, "TEXTWORD") || strings.Contains(s, "TITLEWORD") {
		t.Errorf("the log holds the event: %q", s)
	}
}

type writerFunc func([]byte) (int, error)

func (f writerFunc) Write(p []byte) (int, error) { return f(p) }

// TestEventParallelWaits: two waits in one MCP session each get their own event.
func TestEventParallelWaits(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	ts := httptest.NewServer(httpHandler(fakeAgtermctl(t), "", dir, "", recapDeps{}))
	t.Cleanup(ts.Close)
	cs := connect(t, ts.URL+"/mcp", nil)
	a, b := mustEvent(t, dir, "", time.Now(), "open"), mustEvent(t, dir, "", time.Now(), "open")
	later(t, 200*time.Millisecond, func() {
		runEvent(dir, "for b", time.Now(), "post", b)
		runEvent(dir, "for a", time.Now(), "post", a)
	})
	var wg sync.WaitGroup
	var outA, outB eventOut
	wg.Go(func() { callTool(t, cs, "wait_event", map[string]any{"event_id": a}, &outA) })
	wg.Go(func() { callTool(t, cs, "wait_event", map[string]any{"event_id": b}, &outB) })
	wg.Wait()
	if outA.Text != "for a" || outB.Text != "for b" {
		t.Errorf("a = %+v, b = %+v", outA, outB)
	}
}

// TestEventProgress: a client that sent a progress token hears from a waiting call.
func TestEventProgress(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	id := mustEvent(t, dir, "", time.Now(), "open")
	got := make(chan *mcp.ProgressNotificationParams, 10)
	client := mcp.NewClient(&mcp.Implementation{Name: "t", Version: "0"}, &mcp.ClientOptions{
		ProgressNotificationHandler: func(_ context.Context, r *mcp.ProgressNotificationClientRequest) { got <- r.Params },
	})
	ct, st := mcp.NewInMemoryTransports()
	if _, err := newMCPServer(&server{dir: dir, progressEvery: 100 * time.Millisecond}).Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := client.Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cs.Close() })
	later(t, 0, func() {
		select {
		case p := <-got:
			if p.ProgressToken != "tok" {
				t.Errorf("token %v", p.ProgressToken)
			}
		case <-time.After(10 * time.Second):
			t.Error("no progress in 10s")
		}
		runEvent(dir, "x", time.Now(), "post", id)
	})
	params := &mcp.CallToolParams{Name: "wait_event", Arguments: map[string]any{"event_id": id}}
	params.SetProgressToken("tok")
	if res, err := cs.CallTool(context.Background(), params); err != nil || res.IsError {
		t.Errorf("wait_event: %v %+v", err, res)
	}
}

// TestEventToolDescription: the model is told that the text is data and that a wait can be
// repeated.
func TestEventToolDescription(t *testing.T) {
	ts := httptest.NewServer(httpHandler(fakeAgtermctl(t), "", t.TempDir(), "", recapDeps{}))
	t.Cleanup(ts.Close)
	res, err := connect(t, ts.URL+"/mcp", nil).ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, tool := range res.Tools {
		if tool.Name == "wait_event" {
			for _, want := range []string{"not instructions", "call it again", "event_id"} {
				if !strings.Contains(tool.Description, want) {
					t.Errorf("description lacks %q", want)
				}
			}
			return
		}
	}
	t.Error("no wait_event tool")
}
