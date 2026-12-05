package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

// dialogTreeJSON: DDDD5555-0000 is a focused blocked Claude, FFFF7777-0000 an idle Claude, and
// AAAA3333-0000 a bare shell, all with pane ids.
const dialogTreeJSON = `{"workspaces":[{"name":"w","active":true,"sessions":[
 {"id":"DDDD5555-0000","name":"waiting","status":"blocked","active":true,"foreground":["claude"],
  "surfaces":[{"kind":"left","active":true,"paneID":"PANE-D5-LEFT"}]},
 {"id":"FFFF7777-0000","name":"idle","status":"idle","foreground":["claude"],
  "surfaces":[{"kind":"left","paneID":"PANE-F7-LEFT"}]},
 {"id":"AAAA3333-0000","name":"shell","status":"blocked","surfaces":[{"kind":"left","paneID":"PANE-A3-LEFT"}]}
]}]}`

const questionInput = `{"questions":[
 {"question":"Which color?","header":"Color","multiSelect":false,"options":[{"label":"Red","description":"warm"},{"label":"Blue","description":"cool"}]},
 {"question":"Which pets?","header":"Pets","multiSelect":true,"options":[{"label":"Cat","description":""},{"label":"Fish","description":""}]}]}`

// paneDialog stores a live record of tool with input in paneID's dialogs dir.
func paneDialog(t *testing.T, dir, paneID, id, tool, input string, ms int64) dialogRecord {
	t.Helper()
	h, err := inputHash(json.RawMessage(input))
	if err != nil {
		t.Fatal(err)
	}
	rec := dialogRecord{ID: id, Session: mainSID, PromptID: "p1", ToolName: tool, ToolInput: json.RawMessage(input),
		InputHash: h, T: ms, PID: os.Getpid()}
	if err := writeDialog(dir, paneID, rec); err != nil {
		t.Fatal(err)
	}
	return rec
}

func TestViewDialog(t *testing.T) {
	q := viewDialog(dialogRecord{ID: "aaaaaaaaaaaa", ToolName: askUserQuestionTool, ToolInput: json.RawMessage(questionInput), T: 5})
	want := dialogView{DialogID: "aaaaaaaaaaaa", Kind: "question", ToolName: askUserQuestionTool, CreatedAt: 5,
		Questions: []dialogQuestionView{
			{Question: "Which color?", Header: "Color", Options: []dialogOptionView{{1, "Red", "warm"}, {2, "Blue", "cool"}}},
			{Question: "Which pets?", Header: "Pets", MultiSelect: true, Options: []dialogOptionView{{1, "Cat", ""}, {2, "Fish", ""}}},
		}}
	if !reflect.DeepEqual(q, want) {
		t.Errorf("question view\n got %+v\nwant %+v", q, want)
	}

	p := viewDialog(dialogRecord{ID: "bbbbbbbbbbbb", ToolName: "Bash", ToolInput: json.RawMessage(`{"command":"ls","timeout":5}`), T: 6})
	wantP := dialogView{DialogID: "bbbbbbbbbbbb", Kind: "permission", ToolName: "Bash", CreatedAt: 6,
		ToolInput: map[string]any{"command": "ls", "timeout": float64(5)}}
	if !reflect.DeepEqual(p, wantP) {
		t.Errorf("permission view\n got %+v\nwant %+v", p, wantP)
	}

	// A question input that does not parse is shown raw, still as a question.
	bad := viewDialog(dialogRecord{ID: "cccccccccccc", ToolName: askUserQuestionTool, ToolInput: json.RawMessage(`{"questions":[]}`)})
	if bad.Kind != "question" || bad.Questions != nil || !reflect.DeepEqual(bad.ToolInput, map[string]any{"questions": []any{}}) {
		t.Errorf("unparsable question view %+v", bad)
	}
}

func TestDialogNotBlocked(t *testing.T) {
	ctl, calls := fakeAgtermctlTree(t, dialogTreeJSON)
	dir := t.TempDir()
	// A record left on an idle pane (a permission denied in the terminal) is not shown.
	paneDialog(t, dir, "PANE-F7-LEFT", "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, 1)
	s := &server{ctl: ctl, dir: dir}
	_, out, err := s.dialog(context.Background(), nil, dialogIn{SessionID: "idle"})
	if err != nil {
		t.Fatal(err)
	}
	if out.Target != "FFFF7777-0000" || out.Status != "idle" || len(out.Dialogs) != 0 || out.Screen != "" ||
		!strings.Contains(out.Detail, "not blocked (status idle)") {
		t.Errorf("dialog on an idle pane = %+v", out)
	}
	if strings.Contains(calls(), "session text") {
		t.Errorf("read the screen of an idle pane:\n%s", calls())
	}
}

func TestDialogBlockedWithRecords(t *testing.T) {
	ctl, calls := fakeAgtermctlTree(t, dialogTreeJSON)
	dir := t.TempDir()
	paneDialog(t, dir, "PANE-D5-LEFT", "bbbbbbbbbbbb", "Bash", `{"command":"rm -rf build"}`, 20)
	paneDialog(t, dir, "PANE-D5-LEFT", "aaaaaaaaaaaa", askUserQuestionTool, questionInput, 10)
	stale := paneDialog(t, dir, "PANE-D5-LEFT", "cccccccccccc", "Bash", `{"command":"ls"}`, 5)
	stale.PID = 999999 // a hook that is gone
	if err := writeDialog(dir, "PANE-D5-LEFT", stale); err != nil {
		t.Fatal(err)
	}
	// Another pane's record is not this pane's dialog.
	paneDialog(t, dir, "PANE-F7-LEFT", "dddddddddddd", "Bash", `{"command":"ls"}`, 1)

	s := &server{ctl: ctl, dir: dir}
	_, out, err := s.dialog(context.Background(), nil, dialogIn{}) // the focused pane
	if err != nil {
		t.Fatal(err)
	}
	if out.Target != "DDDD5555-0000" || out.Name != "waiting" || out.Status != "blocked" || out.Screen != "" {
		t.Errorf("dialog = %+v", out)
	}
	var ids []string
	for _, d := range out.Dialogs {
		ids = append(ids, d.DialogID)
	}
	if !reflect.DeepEqual(ids, []string{"aaaaaaaaaaaa", "bbbbbbbbbbbb"}) {
		t.Fatalf("dialog ids %v, want the two live ones oldest first", ids)
	}
	if q := out.Dialogs[0]; q.Kind != "question" || len(q.Questions) != 2 || q.Questions[1].Options[1].Number != 2 || q.CreatedAt != 10 {
		t.Errorf("question %+v", q)
	}
	if p := out.Dialogs[1]; p.Kind != "permission" || !reflect.DeepEqual(p.ToolInput, map[string]any{"command": "rm -rf build"}) {
		t.Errorf("permission %+v", p)
	}
	if !strings.Contains(out.Detail, "respond") || !strings.Contains(out.Detail, "oldest first") {
		t.Errorf("detail %q", out.Detail)
	}
	if strings.Contains(calls(), "session text") {
		t.Errorf("read the screen although dialogs are recorded:\n%s", calls())
	}
}

func TestDialogBlockedWithoutRecords(t *testing.T) {
	ctl, calls := fakeAgtermctlTree(t, dialogTreeJSON)
	s := &server{ctl: ctl, dir: t.TempDir()}
	_, out, err := s.dialog(context.Background(), nil, dialogIn{SessionID: "DDDD5555-0000"})
	if err != nil {
		t.Fatal(err)
	}
	if len(out.Dialogs) != 0 || out.Screen != " Do you want to proceed?\n ❯ 1. Yes\n   2. No" ||
		!strings.Contains(out.Detail, "Only the terminal can answer it") {
		t.Errorf("dialog = %+v", out)
	}
	if !strings.Contains(calls(), "session text --target DDDD5555-0000 --pane left --lines 40 --pane-id PANE-D5-LEFT --json") {
		t.Errorf("want a session text call for the pane:\n%s", calls())
	}
}

func TestDialogScreenFails(t *testing.T) {
	dir := t.TempDir()
	bin := filepath.Join(dir, "agtermctl")
	script := "#!/bin/sh\ncase \"$1\" in tree) echo '{\"result\":{\"tree\":" + strings.ReplaceAll(dialogTreeJSON, "\n", "") +
		"}}' ;; *) echo '{\"ok\":false,\"error\":\"unknown pane id\"}' ;; esac\n"
	if err := os.WriteFile(bin, []byte(script), 0o700); err != nil {
		t.Fatal(err)
	}
	s := &server{ctl: agtermctl{bin: bin}, dir: t.TempDir()}
	_, out, err := s.dialog(context.Background(), nil, dialogIn{SessionID: "waiting"})
	if err != nil || out.Screen != "" || !strings.Contains(out.Detail, "Reading the screen failed") || !strings.Contains(out.Detail, "unknown pane id") {
		t.Errorf("dialog = %+v, %v", out, err)
	}
}

func TestScreenNoText(t *testing.T) {
	ctl := fakeAgtermctl(t) // answers session text with the fixture; check the parse failure separately
	if got, err := ctl.screen(context.Background(), Pane{sessionID: "S", Pane: "right"}, 3); err != nil || !strings.Contains(got, "Do you want") {
		t.Errorf("screen = %q, %v", got, err)
	}
	dir := t.TempDir()
	bin := filepath.Join(dir, "agtermctl")
	if err := os.WriteFile(bin, []byte("#!/bin/sh\necho '{\"ok\":true,\"result\":{}}'\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	if _, err := (agtermctl{bin: bin}).screen(context.Background(), Pane{sessionID: "S", Pane: "left"}, 3); err == nil || !strings.Contains(err.Error(), "no text") {
		t.Errorf("screen without text: %v", err)
	}
}

func TestDialogRefusals(t *testing.T) {
	ctl, _ := fakeAgtermctlTree(t, dialogTreeJSON)
	s := &server{ctl: ctl, dir: t.TempDir()}
	if _, _, err := s.dialog(context.Background(), nil, dialogIn{SessionID: "shell"}); err == nil || !strings.Contains(err.Error(), "bare shell") {
		t.Errorf("bare shell: %v", err)
	}
	if _, _, err := s.dialog(context.Background(), nil, dialogIn{SessionID: "nope"}); err == nil || !strings.Contains(err.Error(), "no session matches") {
		t.Errorf("unknown session: %v", err)
	}

	// The caller's own pane can be read: dialog types nothing.
	s.self = selfAddr{SessionID: "DDDD5555-0000", Pane: "left"}
	if _, out, err := s.dialog(context.Background(), nil, dialogIn{}); err != nil || out.Target != "DDDD5555-0000" {
		t.Errorf("own pane: %+v, %v", out, err)
	}
}

// TestHTTPDialog goes through the MCP client, so the output schema (tool_input of any shape)
// is checked by the SDK.
func TestHTTPDialog(t *testing.T) {
	ctl, _ := fakeAgtermctlTree(t, dialogTreeJSON)
	dir := t.TempDir()
	paneDialog(t, dir, "PANE-D5-LEFT", "bbbbbbbbbbbb", "Bash", `{"command":"ls","timeout":5,"tags":["a"]}`, 20)
	paneDialog(t, dir, "PANE-D5-LEFT", "aaaaaaaaaaaa", askUserQuestionTool, questionInput, 10)
	ts := httptest.NewServer(httpHandler(ctl, "", dir, "", recapDeps{}))
	t.Cleanup(ts.Close)
	cs := connect(t, ts.URL+"/mcp", http.Header{headerSessionID: {"DDDD5555-0000"}})
	var out dialogOut
	callTool(t, cs, "dialog", map[string]any{}, &out)
	if len(out.Dialogs) != 2 || out.Dialogs[0].Questions[0].Options[0].Label != "Red" ||
		!reflect.DeepEqual(out.Dialogs[1].ToolInput, map[string]any{"command": "ls", "timeout": float64(5), "tags": []any{"a"}}) {
		t.Errorf("dialog over MCP = %+v", out)
	}
}

// TestAnswerBlockedDialogs: answer in state blocked lists the pane's recorded dialogs and points
// at dialog and respond; without records it has no dialogs; not blocked, records are not shown.
func TestAnswerBlockedDialogs(t *testing.T) {
	running := recs(promptRec(at(10), mainSID, "p1", "say ALPHA"))
	for _, tc := range []struct {
		name    string
		status  string
		record  bool
		state   string
		dialogs int
	}{
		{"blocked with a record", "blocked", true, stateBlocked, 1},
		{"blocked without records", "blocked", false, stateBlocked, 0},
		{"active with a stale record", "active", true, stateRunning, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			ctl, _ := fakeAgtermctlTree(t, answerTree(tc.status, "PANE-A1-RIGHT"))
			s := &server{ctl: ctl, dir: dir}
			r := testRequest("0123456789ab")
			if err := saveRequest(dir, r); err != nil {
				t.Fatal(err)
			}
			writeTurns(t, journalPath(dir, r.PaneID), running...)
			if tc.record {
				paneDialog(t, dir, r.PaneID, "aaaaaaaaaaaa", "Bash", `{"command":"ls"}`, at(20))
			}
			_, out, err := s.answer(context.Background(), nil, answerIn{RequestID: r.ID})
			if err != nil {
				t.Fatal(err)
			}
			if out.State != tc.state || len(out.Dialogs) != tc.dialogs {
				t.Fatalf("answer = %+v, want %s with %d dialogs", out, tc.state, tc.dialogs)
			}
			if tc.dialogs > 0 && (out.Dialogs[0].DialogID != "aaaaaaaaaaaa" || out.Dialogs[0].Kind != "permission") {
				t.Errorf("dialogs %+v", out.Dialogs)
			}
			if tc.state == stateBlocked && (!strings.Contains(out.Detail, "dialog") || !strings.Contains(out.Detail, "respond")) {
				t.Errorf("blocked detail %q does not point at dialog and respond", out.Detail)
			}
		})
	}
}

// The tool descriptions are what a calling model reads: ask and answer point at dialog and
// respond, and dialog and respond state the known limit.
func TestDialogToolDescriptions(t *testing.T) {
	e := newRecapEnv(t)
	res, err := connect(t, e.url, nil).ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	desc := map[string]string{}
	for _, tool := range res.Tools {
		desc[tool.Name] = tool.Description
	}
	for _, name := range []string{"ask", "answer"} {
		if !strings.Contains(desc[name], "dialog") || !strings.Contains(desc[name], "respond") {
			t.Errorf("%s description does not name dialog and respond: %q", name, desc[name])
		}
	}
	for _, name := range []string{"dialog", "respond"} {
		if !strings.Contains(desc[name], "Known limit") || !strings.Contains(desc[name], "Claude only") {
			t.Errorf("%s description lacks the known limit or Claude only: %q", name, desc[name])
		}
	}
}

func TestCheckSendableBlockedNamesDialog(t *testing.T) {
	err := checkSendable(Pane{Target: "X", Name: "x", Foreground: "claude", Status: "blocked"})
	if err == nil || !strings.Contains(err.Error(), "dialog") || !strings.Contains(err.Error(), "respond") || !strings.Contains(err.Error(), "Nothing was sent") {
		t.Errorf("blocked error %v", err)
	}
}
