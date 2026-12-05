package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"testing"
)

const testDialogPane = "PANE:A1/right"

func testDialog(id, session string, t int64) dialogRecord {
	input := json.RawMessage(`{"command":"ls"}`)
	h, err := inputHash(input)
	if err != nil {
		panic(err)
	}
	return dialogRecord{
		ID:        id,
		Session:   session,
		PromptID:  "prompt-1",
		ToolName:  "Bash",
		ToolInput: input,
		InputHash: h,
		T:         t,
		PID:       os.Getpid(),
	}
}

func allAlive(int) bool { return true }

func listIDs(t *testing.T, dir string) []string {
	t.Helper()
	recs, err := listDialogs(dir, testDialogPane, allAlive)
	if err != nil {
		t.Fatal(err)
	}
	ids := []string{}
	for _, r := range recs {
		ids = append(ids, r.ID)
	}
	return ids
}

func mustWriteDialog(t *testing.T, dir string, rec dialogRecord) {
	t.Helper()
	if err := writeDialog(dir, testDialogPane, rec); err != nil {
		t.Fatal(err)
	}
}

func dirNames(t *testing.T, dir string) []string {
	t.Helper()
	entries, err := os.ReadDir(dialogsDir(dir, testDialogPane))
	if err != nil {
		t.Fatal(err)
	}
	var names []string
	for _, e := range entries {
		names = append(names, e.Name())
	}
	sort.Strings(names)
	return names
}

func TestDialogPaths(t *testing.T) {
	dir := "/state"
	if got, want := dialogsDir(dir, testDialogPane), "/state/dialogs/PANE-A1-right"; got != want {
		t.Errorf("dialogsDir = %q, want %q", got, want)
	}
	id := "0123456789ab"
	for got, want := range map[string]string{
		dialogPath(dir, testDialogPane, id): "/state/dialogs/PANE-A1-right/0123456789ab.json",
		replyPath(dir, testDialogPane, id):  "/state/dialogs/PANE-A1-right/0123456789ab.reply.json",
		takenPath(dir, testDialogPane, id):  "/state/dialogs/PANE-A1-right/0123456789ab.taken",
	} {
		if got != want {
			t.Errorf("path = %q, want %q", got, want)
		}
	}
}

func TestWriteDialogRoundTripAndOrder(t *testing.T) {
	dir := t.TempDir()
	// Written out of order: listing sorts by T, then id.
	mustWriteDialog(t, dir, testDialog("cccccccccccc", "s1", 300))
	mustWriteDialog(t, dir, testDialog("bbbbbbbbbbbb", "s1", 100))
	mustWriteDialog(t, dir, testDialog("aaaaaaaaaaaa", "s1", 300))

	recs, err := listDialogs(dir, testDialogPane, allAlive)
	if err != nil {
		t.Fatal(err)
	}
	var ids []string
	for _, r := range recs {
		ids = append(ids, r.ID)
	}
	if want := []string{"bbbbbbbbbbbb", "aaaaaaaaaaaa", "cccccccccccc"}; !reflect.DeepEqual(ids, want) {
		t.Errorf("order = %v, want %v", ids, want)
	}
	if want := testDialog("bbbbbbbbbbbb", "s1", 100); !reflect.DeepEqual(recs[0], want) {
		t.Errorf("round trip\n got %+v\nwant %+v", recs[0], want)
	}

	fi, err := os.Stat(dialogsDir(dir, testDialogPane))
	if err != nil {
		t.Fatal(err)
	}
	if fi.Mode().Perm() != 0o700 {
		t.Errorf("dir mode %v, want 0700", fi.Mode().Perm())
	}
	fi, err = os.Stat(dialogPath(dir, testDialogPane, "aaaaaaaaaaaa"))
	if err != nil {
		t.Fatal(err)
	}
	if fi.Mode().Perm() != 0o600 {
		t.Errorf("file mode %v, want 0600", fi.Mode().Perm())
	}
}

func TestWriteDialogRefusesBadID(t *testing.T) {
	dir := t.TempDir()
	if err := writeDialog(dir, testDialogPane, testDialog("../escape", "s1", 1)); err == nil {
		t.Error("writeDialog accepted id ../escape")
	}
	if err := removeDialog(dir, testDialogPane, "../escape"); err == nil {
		t.Error("removeDialog accepted id ../escape")
	}
}

func TestRemoveDialogOnlyRecord(t *testing.T) {
	dir := t.TempDir()
	id := "0123456789ab"
	mustWriteDialog(t, dir, testDialog(id, "s1", 1))
	for _, p := range []string{replyPath(dir, testDialogPane, id), takenPath(dir, testDialogPane, id)} {
		if err := os.WriteFile(p, []byte("{}"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if err := removeDialog(dir, testDialogPane, id); err != nil {
		t.Fatal(err)
	}
	if err := removeDialog(dir, testDialogPane, id); err != nil {
		t.Errorf("second remove: %v, want nil", err)
	}
	if got, want := dirNames(t, dir), []string{"0123456789ab.reply.json", "0123456789ab.taken"}; !reflect.DeepEqual(got, want) {
		t.Errorf("dir holds %v, want %v", got, want)
	}
}

func TestListDialogsMissingDir(t *testing.T) {
	recs, err := listDialogs(t.TempDir(), testDialogPane, allAlive)
	if err != nil || recs != nil {
		t.Errorf("missing dir: %v, %v; want no records and no error", recs, err)
	}
}

func TestListDialogsRemovesStaleAndInvalid(t *testing.T) {
	dir := t.TempDir()
	mustWriteDialog(t, dir, testDialog("aaaaaaaaaaaa", "s1", 1))

	dead := testDialog("bbbbbbbbbbbb", "s1", 2)
	dead.PID = 999999
	mustWriteDialog(t, dir, dead)

	pidZero := testDialog("cccccccccccc", "s1", 3)
	pidZero.PID = 0
	mustWriteDialog(t, dir, pidZero)

	// The file name says dddddddddddd, the record says eeeeeeeeeeee.
	mismatched, err := json.Marshal(testDialog("eeeeeeeeeeee", "s1", 4))
	if err != nil {
		t.Fatal(err)
	}
	d := dialogsDir(dir, testDialogPane)
	writes := map[string]string{
		"dddddddddddd.json":       string(mismatched),
		"ffffffffffff.json":       "not json",
		"111111111111.json":       `{"session":"s1","pid":1}`, // empty id
		"aaaaaaaaaaaa.reply.json": `{"answers":[["x"]]}`,
		"aaaaaaaaaaaa.taken":      `{"answers":[["x"]]}`,
		".aaaaaaaaaaaa.json.1234": "temp",
		"notes.txt":               "other",
	}
	for name, body := range writes {
		if err := os.WriteFile(filepath.Join(d, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}

	alive := func(pid int) bool { return pid != 999999 }
	recs, err := listDialogs(dir, testDialogPane, alive)
	if err != nil {
		t.Fatal(err)
	}
	if len(recs) != 1 || recs[0].ID != "aaaaaaaaaaaa" {
		t.Errorf("listed %+v, want only aaaaaaaaaaaa", recs)
	}
	want := []string{
		".aaaaaaaaaaaa.json.1234",
		"aaaaaaaaaaaa.json",
		"aaaaaaaaaaaa.reply.json",
		"aaaaaaaaaaaa.taken",
		"notes.txt",
	}
	if got := dirNames(t, dir); !reflect.DeepEqual(got, want) {
		t.Errorf("dir holds %v, want %v", got, want)
	}
}

func TestPidAlive(t *testing.T) {
	if !pidAlive(os.Getpid()) {
		t.Error("own pid not alive")
	}
	if pidAlive(0) || pidAlive(-1) {
		t.Error("pid <= 0 alive")
	}
	if pidAlive(999999) {
		t.Error("pid 999999 alive")
	}
	if !pidAlive(1) { // launchd/init: EPERM counts as alive
		t.Error("pid 1 not alive")
	}
}

func TestInputHash(t *testing.T) {
	base, err := inputHash(json.RawMessage(`{"questions":[{"question":"Q?","multiSelect":false}],"n":1.50}`))
	if err != nil {
		t.Fatal(err)
	}
	same := []string{
		`{"n":1.50,"questions":[{"multiSelect":false,"question":"Q?"}]}`,
		` { "questions" : [ {"question":"Q?","multiSelect":false} ], "n":1.50, "answers":{"Q?":"A"} } `,
	}
	for _, s := range same {
		h, err := inputHash(json.RawMessage(s))
		if err != nil {
			t.Fatal(err)
		}
		if h != base {
			t.Errorf("inputHash(%s) = %s, want %s", s, h, base)
		}
	}
	different := []string{
		`{"questions":[{"question":"Q?","multiSelect":true}],"n":1.50}`,
		`{"questions":[{"question":"Q?","multiSelect":false}],"n":1.5}`,
		`{"questions":[{"question":"Q?","multiSelect":false,"answers":"x"}],"n":1.50}`, // only the top-level key is dropped
	}
	for _, s := range different {
		h, err := inputHash(json.RawMessage(s))
		if err != nil {
			t.Fatal(err)
		}
		if h == base {
			t.Errorf("inputHash(%s) equals the base hash", s)
		}
	}
	if len(base) != 64 {
		t.Errorf("hash %q is not 64 hex chars", base)
	}
	empty, err := inputHash(nil)
	if err != nil {
		t.Fatal(err)
	}
	null, err := inputHash(json.RawMessage("null"))
	if err != nil || empty != null {
		t.Errorf("empty input hash %s, null %s (%v)", empty, null, err)
	}
	if _, err := inputHash(json.RawMessage("{")); err == nil {
		t.Error("inputHash accepted broken JSON")
	}
}

func TestCloseMatching(t *testing.T) {
	dir := t.TempDir()
	mustWriteDialog(t, dir, testDialog("aaaaaaaaaaaa", "s1", 1))
	mustWriteDialog(t, dir, testDialog("bbbbbbbbbbbb", "s1", 2))
	mustWriteDialog(t, dir, testDialog("cccccccccccc", "s2", 0)) // older, other session
	other := testDialog("dddddddddddd", "s1", 0)                 // older, other tool
	other.ToolName = "Write"
	mustWriteDialog(t, dir, other)
	diffInput := testDialog("eeeeeeeeeeee", "s1", 0) // older, other input
	diffInput.InputHash = "x"
	mustWriteDialog(t, dir, diffInput)
	sub := testDialog("ffffffffffff", "s1", 0) // older, same call from a subagent
	sub.AgentID = "a1"
	mustWriteDialog(t, dir, sub)

	h := testDialog("", "", 0).InputHash
	if err := closeMatching(dir, testDialogPane, "s1", "", "Bash", h); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"cccccccccccc", "dddddddddddd", "eeeeeeeeeeee", "ffffffffffff", "bbbbbbbbbbbb"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after first close: %v, want %v", got, want)
	}
	if err := closeMatching(dir, testDialogPane, "s1", "", "Bash", h); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"cccccccccccc", "dddddddddddd", "eeeeeeeeeeee", "ffffffffffff"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after second close: %v, want %v", got, want)
	}
	// No match left: nothing changes, no error.
	if err := closeMatching(dir, testDialogPane, "s1", "", "Bash", h); err != nil {
		t.Fatal(err)
	}
	if got := listIDs(t, dir); len(got) != 4 {
		t.Errorf("after a close with no match: %v", got)
	}
	// The subagent's PostToolUse closes only its own record.
	if err := closeMatching(dir, testDialogPane, "s1", "a1", "Bash", h); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"cccccccccccc", "dddddddddddd", "eeeeeeeeeeee"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after the subagent's close: %v, want %v", got, want)
	}
}

func TestClosePrevious(t *testing.T) {
	dir := t.TempDir()
	mustWriteDialog(t, dir, testDialog("aaaaaaaaaaaa", "s1", 1))
	mustWriteDialog(t, dir, testDialog("bbbbbbbbbbbb", "s2", 2)) // other session
	sub := testDialog("cccccccccccc", "s1", 3)                   // a subagent of the same session
	sub.AgentID = "a1"
	mustWriteDialog(t, dir, sub)
	mustWriteDialog(t, dir, testDialog("dddddddddddd", "s1", 4))
	newest := testDialog("eeeeeeeeeeee", "s1", 5)
	mustWriteDialog(t, dir, newest)

	if err := closePrevious(dir, testDialogPane, newest); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"bbbbbbbbbbbb", "cccccccccccc", "eeeeeeeeeeee"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after the main thread's dialog: %v, want %v", got, want)
	}
	sub2 := testDialog("ffffffffffff", "s1", 6)
	sub2.AgentID = "a1"
	mustWriteDialog(t, dir, sub2)
	if err := closePrevious(dir, testDialogPane, sub2); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"bbbbbbbbbbbb", "eeeeeeeeeeee", "ffffffffffff"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after the subagent's dialog: %v, want %v", got, want)
	}
}

func TestCloseSessionAndOthers(t *testing.T) {
	dir := t.TempDir()
	mustWriteDialog(t, dir, testDialog("aaaaaaaaaaaa", "s1", 1))
	mustWriteDialog(t, dir, testDialog("bbbbbbbbbbbb", "s2", 2))
	mustWriteDialog(t, dir, testDialog("cccccccccccc", "s1", 3))
	mustWriteDialog(t, dir, testDialog("dddddddddddd", "s3", 4))

	if err := closeSession(dir, testDialogPane, "s1"); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"bbbbbbbbbbbb", "dddddddddddd"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after closeSession(s1): %v, want %v", got, want)
	}

	mustWriteDialog(t, dir, testDialog("eeeeeeeeeeee", "s3", 5))
	if err := closeOtherSessions(dir, testDialogPane, "s3"); err != nil {
		t.Fatal(err)
	}
	if got, want := listIDs(t, dir), []string{"dddddddddddd", "eeeeeeeeeeee"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after closeOtherSessions(s3): %v, want %v", got, want)
	}
}

func TestCloseOnMissingDir(t *testing.T) {
	dir := t.TempDir()
	if err := closeMatching(dir, testDialogPane, "s1", "", "Bash", "h"); err != nil {
		t.Error(err)
	}
	if err := closePrevious(dir, testDialogPane, testDialog("aaaaaaaaaaaa", "s1", 1)); err != nil {
		t.Error(err)
	}
	if err := closeSession(dir, testDialogPane, "s1"); err != nil {
		t.Error(err)
	}
	if err := closeOtherSessions(dir, testDialogPane, "s1"); err != nil {
		t.Error(err)
	}
	if _, err := os.Stat(filepath.Join(dir, "dialogs")); !os.IsNotExist(err) {
		t.Errorf("close created the dialogs dir: %v", err)
	}
}
