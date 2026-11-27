package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// startTreeJSON has the session start opens, with Claude loaded in its left pane.
const startTreeJSON = `{"workspaces":[{"name":"w","active":true,"sessions":[
 {"id":"NEW00000-0000","name":"go-ask","cwd":"/x","status":"idle","foreground":["claude"],
  "surfaces":[{"kind":"left","active":true,"paneID":"NEWPANE-1"}]}
]}]}`

// startBlockedTreeJSON is startTreeJSON with Claude waiting on a prompt.
const startBlockedTreeJSON = `{"workspaces":[{"name":"w","active":true,"sessions":[
 {"id":"NEW00000-0000","name":"go-ask","cwd":"/x","status":"blocked","foreground":["claude"],
  "surfaces":[{"kind":"left","active":true,"paneID":"NEWPANE-1"}]}
]}]}`

// startShellTreeJSON is startTreeJSON before Claude shows up in the foreground.
const startShellTreeJSON = `{"workspaces":[{"name":"w","active":true,"sessions":[
 {"id":"NEW00000-0000","name":"go-ask","cwd":"/x","status":null,"foreground":null,
  "surfaces":[{"kind":"left","active":true,"paneID":"NEWPANE-1"}]}
]}]}`

// startEnv is a config with projects go-ask (claude) and pk (codex) in real folders, and a
// server around the fake agtermctl.
type startEnv struct {
	s       *server
	calls   func() string
	setTree func(string)
	dir     string // the state dir
	defDir  string
	goAsk   string // project go-ask's folder
	pk      string // project pk's folder
}

// newStartEnv writes the config with extra appended (top-level keys) and returns the env.
func newStartEnv(t *testing.T, tree, extra string) startEnv {
	t.Helper()
	root := t.TempDir()
	e := startEnv{dir: t.TempDir(), defDir: filepath.Join(root, "repos"), goAsk: filepath.Join(root, "repos", "go-ask"), pk: filepath.Join(root, "pk")}
	for _, d := range []string{e.goAsk, e.pk} {
		if err := os.MkdirAll(d, 0o700); err != nil {
			t.Fatal(err)
		}
	}
	cfg := "default_dir: " + e.defDir + "\ndefault_agent: claude\nagents:\n  claude: claude\n  codex: codex\n  wrapped: zsh -lc claude\n" +
		"projects:\n  - name: go-ask\n    dir: " + e.goAsk + "\n  - name: pk\n    dir: " + e.pk + "\n    agent: codex\n" + extra
	ctl, calls, setTree := fakeAgtermctlTrees(t, tree)
	e.s = &server{ctl: ctl, dir: e.dir, configPath: writeConfig(t, cfg), readyTimeout: 500 * time.Millisecond}
	e.calls, e.setTree = calls, setTree
	return e
}

// sessionNew returns the session new line of the calls log.
func (e startEnv) sessionNew(t *testing.T) string {
	t.Helper()
	for _, l := range strings.Split(e.calls(), "\n") {
		if strings.HasPrefix(l, "session new ") {
			return l
		}
	}
	t.Fatalf("no session new:\n%s", e.calls())
	return ""
}

func (e startEnv) ready(t *testing.T, at int64) {
	t.Helper()
	if err := appendTurn(journalPath(e.dir, "NEWPANE-1"), turnRecord{Event: "ready", T: at, Session: mainSID}); err != nil {
		t.Fatal(err)
	}
}

func TestStartNoText(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "disallowed_tools: []\n")
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask"})
	if err != nil {
		t.Fatal(err)
	}
	if want := "session new --cwd " + e.goAsk + " --command claude --name go-ask --workspace-name go-ask --create-workspace --no-select --json"; e.sessionNew(t) != want {
		t.Errorf("session new:\n got %s\nwant %s", e.sessionNew(t), want)
	}
	want := startOut{Target: "NEW00000-0000", Name: "go-ask", Dir: e.goAsk, Project: "go-ask", Agent: "claude", Workspace: "go-ask"}
	if out != want {
		t.Errorf("start = %+v, want %+v", out, want)
	}
	if strings.Contains(e.calls(), "tree") {
		t.Errorf("start without text read the tree:\n%s", e.calls())
	}
}

func TestStartRemoteSetup(t *testing.T) {
	const extra = "prompt: \"P\"\n"
	check := func(t *testing.T, line string) {
		t.Helper()
		if !strings.Contains(line, "--command claude --append-system-prompt-file ") ||
			!strings.Contains(line, "/prompts/") || !strings.Contains(line, " --disallowedTools AskUserQuestion --name go-ask") {
			t.Errorf("session new without the remote setup: %s", line)
		}
	}
	t.Run("stdio", func(t *testing.T) {
		e := newStartEnv(t, startTreeJSON, extra)
		if _, _, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask"}); err != nil {
			t.Fatal(err)
		}
		check(t, e.sessionNew(t))
	})
	t.Run("http", func(t *testing.T) {
		e := newStartEnv(t, startTreeJSON, extra)
		ts := httptest.NewServer(httpHandler(e.s.ctl, "", e.dir, e.s.configPath, recapDeps{}))
		t.Cleanup(ts.Close)
		var out startOut
		callTool(t, connect(t, ts.URL+"/mcp", nil), "start", map[string]any{"project": "go-ask"}, &out)
		check(t, e.sessionNew(t))
		if out.Target != "NEW00000-0000" {
			t.Errorf("start over HTTP = %+v", out)
		}
	})
	t.Run("codex", func(t *testing.T) {
		e := newStartEnv(t, startTreeJSON, extra)
		_, out, err := e.s.start(context.Background(), nil, startIn{Project: "pk"})
		if err != nil {
			t.Fatal(err)
		}
		if want := "session new --cwd " + e.pk + " --command codex --name pk --workspace-name go-ask --create-workspace --no-select --json"; e.sessionNew(t) != want {
			t.Errorf("session new:\n got %s\nwant %s", e.sessionNew(t), want)
		}
		if !strings.Contains(out.Detail, "Claude only") || out.Agent != "codex" {
			t.Errorf("start codex = %+v", out)
		}
		if _, err := os.Stat(filepath.Join(e.dir, "prompts")); err == nil {
			t.Error("a prompt file was written for codex")
		}
	})
}

func TestStartFocusDefault(t *testing.T) {
	for _, c := range []struct {
		name   string
		remote bool
		focus  *bool
		noSel  bool
	}{
		{"remote default", true, nil, false},
		{"remote off", true, boolPtr(false), true},
		{"local on", false, boolPtr(true), false},
		{"local default", false, nil, true},
	} {
		t.Run(c.name, func(t *testing.T) {
			e := newStartEnv(t, startTreeJSON, "")
			e.s.remote = c.remote
			if _, _, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Focus: c.focus}); err != nil {
				t.Fatal(err)
			}
			if got := strings.Contains(e.sessionNew(t), "--no-select"); got != c.noSel {
				t.Errorf("--no-select = %v, want %v: %s", got, c.noSel, e.sessionNew(t))
			}
			// session new without --no-select already selected it: no second focus call.
			if log := e.calls(); strings.Contains(log, "session select") || strings.Contains(log, "session focus") {
				t.Errorf("start focused after creating:\n%s", log)
			}
		})
	}
}

func TestStartDefaultDir(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	if err := os.MkdirAll(e.defDir, 0o700); err != nil {
		t.Fatal(err)
	}
	_, out, err := e.s.start(context.Background(), nil, startIn{})
	if err != nil {
		t.Fatal(err)
	}
	line := e.sessionNew(t)
	if !strings.HasPrefix(line, "session new --cwd "+e.defDir+" --command claude ") || strings.Contains(line, "--name") {
		t.Errorf("session new: %s", line)
	}
	if out.Name != filepath.Base(e.defDir) || out.Project != "" || out.Dir != e.defDir {
		t.Errorf("start = %+v", out)
	}
}

func TestStartSendsAfterReady(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	e.s.readyTimeout = 3 * time.Second
	// The ready record goes in once session new ran, so its time is after start's since. The
	// goroutine reports with t.Error: t.Fatal must not run outside the test's goroutine.
	done := make(chan struct{})
	go func() {
		defer close(done)
		for !strings.Contains(e.calls(), "session new") {
			time.Sleep(10 * time.Millisecond)
		}
		rec := turnRecord{Event: "ready", T: time.Now().UnixMilli(), Session: mainSID}
		if err := appendTurn(journalPath(e.dir, "NEWPANE-1"), rec); err != nil {
			t.Error(err)
		}
	}()
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hello"})
	<-done
	if err != nil {
		t.Fatal(err)
	}
	if !out.Sent || out.RequestID == "" || out.Status != "" {
		t.Fatalf("start = %+v, want sent", out)
	}
	r, err := loadRequest(e.dir, out.RequestID)
	if err != nil {
		t.Fatal(err)
	}
	if r.Target != "NEW00000-0000" || r.PaneID != "NEWPANE-1" || r.Agent != "claude" || r.Hash != promptHash("hello") {
		t.Errorf("saved request %+v", r)
	}
	if e.s.lastRequest() != out.RequestID {
		t.Errorf("last request %q, want %q", e.s.lastRequest(), out.RequestID)
	}
	if !strings.Contains(e.calls(), "session type --stdin --target NEW00000-0000") {
		t.Errorf("nothing typed:\n%s", e.calls())
	}
}

func TestStartIgnoresOldReady(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	e.ready(t, time.Now().Add(-time.Minute).UnixMilli())
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hello"})
	if err != nil {
		t.Fatal(err)
	}
	if out.Sent || out.Status != "timeout" || !strings.Contains(out.Detail, "SessionStart") {
		t.Errorf("start = %+v, want a no ready timeout", out)
	}
	if strings.Contains(e.calls(), "session type") {
		t.Errorf("typed without a ready record:\n%s", e.calls())
	}
}

func TestStartWaitsForForeground(t *testing.T) {
	e := newStartEnv(t, startShellTreeJSON, "")
	e.s.readyTimeout = 3 * time.Second
	e.ready(t, time.Now().Add(time.Second).UnixMilli()) // written after start began
	go func() {
		time.Sleep(300 * time.Millisecond)
		e.setTree(startTreeJSON)
	}()
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hello"})
	if err != nil {
		t.Fatal(err)
	}
	if !out.Sent {
		t.Fatalf("start = %+v, want sent once claude showed up", out)
	}
	if r, err := loadRequest(e.dir, out.RequestID); err != nil || r.Agent != "claude" {
		t.Errorf("saved request %+v, %v", r, err)
	}
}

func TestStartNotSendable(t *testing.T) {
	t.Run("blocked", func(t *testing.T) {
		e := newStartEnv(t, startBlockedTreeJSON, "")
		e.ready(t, time.Now().Add(time.Second).UnixMilli())
		_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "yes"})
		if err != nil {
			t.Fatal(err)
		}
		if out.Sent || out.Status != "blocked" || !strings.Contains(out.Detail, "is blocked") {
			t.Errorf("start = %+v, want blocked", out)
		}
		if strings.Contains(e.calls(), "session type") {
			t.Errorf("typed into a blocked pane:\n%s", e.calls())
		}
	})
	t.Run("bare shell", func(t *testing.T) {
		e := newStartEnv(t, startShellTreeJSON, "")
		e.ready(t, time.Now().Add(time.Second).UnixMilli())
		_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "ls"})
		if err != nil {
			t.Fatal(err)
		}
		if out.Sent || out.Status != "timeout" || !strings.Contains(out.Detail, "no agent") {
			t.Errorf("start = %+v, want a no agent timeout", out)
		}
		if strings.Contains(e.calls(), "session type") {
			t.Errorf("typed into a bare shell:\n%s", e.calls())
		}
	})
}

// TestStartJournal: a journal that is missing or holds no ready record times out; one that
// cannot be read gives status error. Either way the session stays a result with its target.
func TestStartJournal(t *testing.T) {
	for _, c := range []struct {
		name, status, detail string
		setup                func(t *testing.T, e *startEnv)
	}{
		{"absent", "timeout", "No ready signal", func(*testing.T, *startEnv) {}},
		{"malformed", "timeout", "No ready signal", func(t *testing.T, e *startEnv) {
			path := journalPath(e.dir, "NEWPANE-1")
			if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(path, []byte("not json\n"), 0o600); err != nil {
				t.Fatal(err)
			}
		}},
		{"a directory", "error", "read the turn journal of NEW00000-0000", func(t *testing.T, e *startEnv) {
			if err := os.MkdirAll(journalPath(e.dir, "NEWPANE-1"), 0o700); err != nil {
				t.Fatal(err)
			}
		}},
		{"state dir is a file", "error", "read the turn journal of NEW00000-0000", func(t *testing.T, e *startEnv) {
			file := filepath.Join(t.TempDir(), "state")
			if err := os.WriteFile(file, nil, 0o600); err != nil {
				t.Fatal(err)
			}
			e.s.dir = file
		}},
	} {
		t.Run(c.name, func(t *testing.T) {
			e := newStartEnv(t, startTreeJSON, "")
			c.setup(t, &e)
			_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hi"})
			if err != nil {
				t.Fatalf("start returned an error, want a result: %v", err)
			}
			if out.Target != "NEW00000-0000" || out.Sent || out.Status != c.status || !strings.Contains(out.Detail, c.detail) {
				t.Errorf("start = %+v, want status %s with %q", out, c.status, c.detail)
			}
			if strings.Contains(e.calls(), "session type") {
				t.Errorf("typed without a ready record:\n%s", e.calls())
			}
		})
	}
}

// TestStartSendFails: a save or send failure after the session opened is status error, not a
// tool error.
func TestStartSendFails(t *testing.T) {
	t.Run("session type fails", func(t *testing.T) {
		e := newStartEnv(t, startTreeJSON, "")
		e.ready(t, time.Now().Add(time.Second).UnixMilli())
		wrapper := filepath.Join(t.TempDir(), "agtermctl")
		script := "#!/bin/sh\ncase \"$1 $2\" in 'session type') echo 'no such session' >&2; exit 1 ;; esac\nexec '" + e.s.ctl.bin + "' \"$@\"\n"
		if err := os.WriteFile(wrapper, []byte(script), 0o700); err != nil {
			t.Fatal(err)
		}
		e.s.ctl.bin = wrapper
		_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hi"})
		if err != nil {
			t.Fatalf("start returned an error, want a result: %v", err)
		}
		if out.Target != "NEW00000-0000" || out.Sent || out.RequestID != "" || out.Status != "error" ||
			!strings.Contains(out.Detail, "sending the first message failed: send to NEW00000-0000") {
			t.Errorf("start = %+v, want status error", out)
		}
	})
	t.Run("save request fails", func(t *testing.T) {
		e := newStartEnv(t, startTreeJSON, "")
		e.ready(t, time.Now().Add(time.Second).UnixMilli())
		if err := os.WriteFile(filepath.Join(e.dir, "requests"), nil, 0o600); err != nil {
			t.Fatal(err)
		}
		_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hi"})
		if err != nil {
			t.Fatalf("start returned an error, want a result: %v", err)
		}
		if out.Sent || out.Status != "error" || !strings.Contains(out.Detail, "save request") {
			t.Errorf("start = %+v, want status error", out)
		}
		if strings.Contains(e.calls(), "session type") {
			t.Errorf("typed without a saved request:\n%s", e.calls())
		}
	})
}

func TestStartNoPane(t *testing.T) {
	e := newStartEnv(t, treeJSON, "") // the tree never shows NEW00000-0000
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Text: "hi"})
	if err != nil {
		t.Fatal(err)
	}
	if out.Sent || out.Status != "timeout" || !strings.Contains(out.Detail, "no pane") {
		t.Errorf("start = %+v, want a no pane timeout", out)
	}
}

func TestStartWrappedClaude(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Agent: "wrapped", Text: "hi"})
	if err != nil {
		t.Fatal(err)
	}
	line := e.sessionNew(t)
	if !strings.Contains(line, "--command zsh -lc claude --name") || strings.Contains(line, "--disallowedTools") {
		t.Errorf("session new: %s", line)
	}
	if out.Sent || !strings.Contains(out.Detail, "start with the binary") || out.Agent != "wrapped" {
		t.Errorf("start = %+v", out)
	}
}

func TestStartNonClaude(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	e.s.readyTimeout = 5 * time.Second
	began := time.Now()
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "pk", Text: "hi"})
	if err != nil {
		t.Fatal(err)
	}
	if took := time.Since(began); took > time.Second {
		t.Errorf("start with codex took %s; it must not wait", took)
	}
	if !strings.Contains(e.sessionNew(t), "--command codex ") {
		t.Errorf("session new: %s", e.sessionNew(t))
	}
	if out.Sent || !strings.Contains(out.Detail, "ask") || out.RequestID != "" {
		t.Errorf("start = %+v", out)
	}
	if strings.Contains(e.calls(), "session type") {
		t.Errorf("typed into codex:\n%s", e.calls())
	}
}

func TestStartContextCancel(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	e.s.readyTimeout = 5 * time.Second
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	// Cancel during the wait, 100 ms after session new returned, not while it runs.
	go func() {
		for !strings.Contains(e.calls(), "session new") {
			time.Sleep(10 * time.Millisecond)
		}
		time.Sleep(100 * time.Millisecond)
		cancel()
	}()
	began := time.Now()
	_, _, err := e.s.start(ctx, nil, startIn{Project: "go-ask", Text: "hi"})
	if !errors.Is(err, context.Canceled) {
		t.Errorf("err %v, want context.Canceled", err)
	}
	if took := time.Since(began); took > time.Second {
		t.Errorf("start took %s after the cancel", took)
	}
	if strings.Contains(e.calls(), "session close") {
		t.Errorf("the session was closed:\n%s", e.calls())
	}
}

func TestStartErrors(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	_, _, err := e.s.start(context.Background(), nil, startIn{Project: "nope"})
	if err == nil || !strings.Contains(err.Error(), "go-ask, pk") {
		t.Errorf("unknown project: %v", err)
	}
	if _, _, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask", Agent: "gpt"}); err == nil ||
		!strings.Contains(err.Error(), "claude, codex, wrapped") {
		t.Errorf("unknown agent: %v", err)
	}
	if strings.Contains(e.calls(), "session new") {
		t.Errorf("session new after a bad name:\n%s", e.calls())
	}

	missing := filepath.Join(t.TempDir(), "goask", "config.yaml")
	e.s.configPath = missing
	if _, _, err := e.s.start(context.Background(), nil, startIn{Project: "go-ask"}); err == nil || !strings.Contains(err.Error(), missing) {
		t.Errorf("missing config: %v", err)
	}
}

// TestHTTPStartRemoteSelects: a remote HTTP client's start leaves --no-select off, a local one's
// sets it.
func TestHTTPStartRemoteSelects(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	ts := httptest.NewServer(httpHandler(e.s.ctl, "", e.dir, e.s.configPath, recapDeps{}))
	t.Cleanup(ts.Close)
	var out startOut
	callTool(t, connect(t, ts.URL+"/mcp", http.Header{headerSessionID: {"CCCC4444-0000"}}), "start", map[string]any{"project": "go-ask"}, &out)
	if !strings.Contains(e.sessionNew(t), "--no-select") {
		t.Errorf("local client: %s", e.sessionNew(t))
	}
	callTool(t, connect(t, ts.URL+"/mcp", nil), "start", map[string]any{"project": "go-ask"}, &out)
	if log := e.calls(); strings.Count(log, "--no-select") != 1 {
		t.Errorf("remote client selected nothing:\n%s", log)
	}
}

func TestStartWorkspace(t *testing.T) {
	e := newStartEnv(t, startTreeJSON, "")
	cfg, err := os.ReadFile(e.s.configPath)
	if err != nil {
		t.Fatal(err)
	}
	cfg = []byte(strings.Replace(string(cfg), "    agent: codex\n", "    agent: codex\n    workspace: kobo\n", 1))
	if err := os.WriteFile(e.s.configPath, cfg, 0o600); err != nil {
		t.Fatal(err)
	}
	_, out, err := e.s.start(context.Background(), nil, startIn{Project: "pk"})
	if err != nil {
		t.Fatal(err)
	}
	if line := e.sessionNew(t); !strings.Contains(line, " --workspace-name kobo --create-workspace ") {
		t.Errorf("session new: %s", line)
	}
	if out.Workspace != "kobo" {
		t.Errorf("Workspace = %q, want kobo", out.Workspace)
	}
}
