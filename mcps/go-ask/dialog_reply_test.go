package main

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

const testQuestionsInput = `{"questions":[
 {"question":"Which color?","header":"Color","multiSelect":false,"options":[
  {"label":"Red","description":"warm"},{"label":"Blue","description":"cool"},{"label":"Green","description":""}]},
 {"question":"Which pets?","header":"Pets","multiSelect":true,"options":[
  {"label":"Cat","description":""},{"label":"Dog","description":""},{"label":"Fish","description":""}]},
 {"question":"Which size?","header":"Size","multiSelect":false,"options":[
  {"label":"3","description":"a label that looks like a number"},{"label":"Small","description":""},{"label":"Large","description":""}]}
],"extra":1.50}`

func questionRecord(input string) dialogRecord {
	return dialogRecord{ID: "0123456789ab", Session: "s1", ToolName: askUserQuestionTool, ToolInput: json.RawMessage(input), PID: 1}
}

func permissionRecord(tool, input string) dialogRecord {
	return dialogRecord{ID: "0123456789ab", Session: "s1", ToolName: tool, ToolInput: json.RawMessage(input), PID: 1}
}

// decodeDecision parses buildDecision output into its event name and decision, with
// updatedInput decoded as a generic value (nil when absent).
func decodeDecision(t *testing.T, out []byte) (string, string, string, map[string]any) {
	t.Helper()
	var v struct {
		HookSpecificOutput struct {
			HookEventName string `json:"hookEventName"`
			Decision      struct {
				Behavior     string         `json:"behavior"`
				UpdatedInput map[string]any `json:"updatedInput"`
				Message      string         `json:"message"`
			} `json:"decision"`
		} `json:"hookSpecificOutput"`
	}
	if err := json.Unmarshal(out, &v); err != nil {
		t.Fatalf("decision %s: %v", out, err)
	}
	d := v.HookSpecificOutput.Decision
	return v.HookSpecificOutput.HookEventName, d.Behavior, d.Message, d.UpdatedInput
}

func TestParseQuestions(t *testing.T) {
	qs, err := parseQuestions(json.RawMessage(testQuestionsInput))
	if err != nil {
		t.Fatal(err)
	}
	if len(qs) != 3 {
		t.Fatalf("got %d questions", len(qs))
	}
	want := dialogQuestion{Question: "Which color?", Header: "Color", Options: []dialogOption{
		{Label: "Red", Description: "warm"}, {Label: "Blue", Description: "cool"}, {Label: "Green"},
	}}
	if !reflect.DeepEqual(qs[0], want) {
		t.Errorf("question 0 = %+v, want %+v", qs[0], want)
	}
	if !qs[1].MultiSelect || qs[2].MultiSelect {
		t.Errorf("multiSelect = %v %v", qs[1].MultiSelect, qs[2].MultiSelect)
	}
	for _, in := range []string{``, `null`, `{}`, `{"questions":[]}`, `[1]`} {
		if _, err := parseQuestions(json.RawMessage(in)); err == nil {
			t.Errorf("parseQuestions(%q) = nil error", in)
		}
	}
}

func TestBuildDecisionQuestions(t *testing.T) {
	rec := questionRecord(testQuestionsInput)
	cases := []struct {
		name    string
		answers [][]string
		want    map[string]any
	}{
		{"labels", [][]string{{"Blue"}, {"Cat", "Fish"}, {"Small"}},
			map[string]any{"Which color?": "Blue", "Which pets?": "Cat, Fish", "Which size?": "Small"}},
		{"numbers", [][]string{{"2"}, {"3", "1"}, {"2"}},
			map[string]any{"Which color?": "Blue", "Which pets?": "Fish, Cat", "Which size?": "Small"}},
		{"multiSelect keeps the order given, mixed with free text", [][]string{{"Red"}, {"Dog", "a hamster", "1"}, {"Large"}},
			map[string]any{"Which color?": "Red", "Which pets?": "Dog, a hamster, Cat", "Which size?": "Large"}},
		{"free text", [][]string{{"Purple, please"}, {"none"}, {"Medium please"}},
			map[string]any{"Which color?": "Purple, please", "Which pets?": "none", "Which size?": "Medium please"}},
		{"a label that looks like a number wins over the number", [][]string{{"1"}, {"2"}, {"3"}},
			map[string]any{"Which color?": "Red", "Which pets?": "Dog", "Which size?": "3"}},
		{"an out-of-range number is free text", [][]string{{"4"}, {"0", "2"}, {"7"}},
			map[string]any{"Which color?": "4", "Which pets?": "0, Dog", "Which size?": "7"}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			out, err := buildDecision(rec, dialogReply{Answers: c.answers})
			if err != nil {
				t.Fatal(err)
			}
			event, behavior, msg, updated := decodeDecision(t, out)
			if event != "PermissionRequest" || behavior != "allow" || msg != "" {
				t.Errorf("event %q behavior %q message %q", event, behavior, msg)
			}
			if !reflect.DeepEqual(updated["answers"], c.want) {
				t.Errorf("answers = %v, want %v", updated["answers"], c.want)
			}
			// The stored input is carried over as is.
			if qs, ok := updated["questions"].([]any); !ok || len(qs) != 3 {
				t.Errorf("questions not carried over: %v", updated["questions"])
			}
			if updated["extra"] != 1.5 {
				t.Errorf("extra = %v", updated["extra"])
			}
		})
	}
}

func TestBuildDecisionQuestionExactJSON(t *testing.T) {
	rec := questionRecord(`{"questions":[{"question":"Go?","header":"Go","multiSelect":false,"options":[{"label":"Yes","description":""},{"label":"No","description":""}]}],"answers":{"Go?":"stale"}}`)
	out, err := buildDecision(rec, dialogReply{Answers: [][]string{{"1"}}})
	if err != nil {
		t.Fatal(err)
	}
	want := `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow","updatedInput":{"answers":{"Go?":"Yes"},"questions":[{"question":"Go?","header":"Go","multiSelect":false,"options":[{"label":"Yes","description":""},{"label":"No","description":""}]}]}}}}`
	if string(out) != want {
		t.Errorf("decision\n got %s\nwant %s", out, want)
	}
}

func TestBuildDecisionPermissions(t *testing.T) {
	cases := []struct {
		name  string
		rec   dialogRecord
		reply dialogReply
		want  string
	}{
		{"allow", permissionRecord("Bash", `{"command":"rm -rf build"}`), dialogReply{Decision: "allow"},
			`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}`},
		{"ExitPlanMode allow carries the input", permissionRecord(exitPlanModeTool, `{"plan": "do it"}`), dialogReply{Decision: "allow"},
			`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow","updatedInput":{"plan":"do it"}}}}`},
		{"ExitPlanMode allow without input", permissionRecord(exitPlanModeTool, ``), dialogReply{Decision: "allow"},
			`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow","updatedInput":{}}}}`},
		{"deny with message", permissionRecord("Bash", `{"command":"ls"}`), dialogReply{Decision: "deny", Message: "not now"},
			`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"not now"}}}`},
		{"deny without message", permissionRecord("Bash", `{"command":"ls"}`), dialogReply{Decision: "deny"},
			`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"Denied from go-ask."}}}`},
		{"ExitPlanMode deny has no input", permissionRecord(exitPlanModeTool, `{"plan":"x"}`), dialogReply{Decision: "deny", Message: "revise"},
			`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"revise"}}}`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			out, err := buildDecision(c.rec, c.reply)
			if err != nil {
				t.Fatal(err)
			}
			if string(out) != c.want {
				t.Errorf("decision\n got %s\nwant %s", out, c.want)
			}
		})
	}
}

func TestValidateReplyErrors(t *testing.T) {
	q := questionRecord(testQuestionsInput)
	bash := permissionRecord("Bash", `{"command":"ls"}`)
	dup := questionRecord(`{"questions":[{"question":"Same?","options":[]},{"question":"Same?","options":[]}]}`)
	cases := []struct {
		name  string
		rec   dialogRecord
		reply dialogReply
		want  string
	}{
		{"too few answers", q, dialogReply{Answers: [][]string{{"Red"}, {"Cat"}}}, "3 question(s), got 2"},
		{"too many answers", q, dialogReply{Answers: [][]string{{"Red"}, {"Cat"}, {"3"}, {"x"}}}, "3 question(s), got 4"},
		{"no answers", q, dialogReply{}, "3 question(s), got 0"},
		{"decision on a question", q, dialogReply{Decision: "allow"}, "is a question"},
		{"message on a question", q, dialogReply{Answers: [][]string{{"Red"}, {"Cat"}, {"3"}}, Message: "hi"}, "is a question"},
		{"empty entry", q, dialogReply{Answers: [][]string{{"Red"}, {}, {"3"}}}, "answer 2 is empty"},
		{"empty string", q, dialogReply{Answers: [][]string{{"Red"}, {"Cat", ""}, {"3"}}}, "answer 2 has an empty string"},
		{"blank string", q, dialogReply{Answers: [][]string{{"  "}, {"Cat"}, {"3"}}}, "answer 1 has an empty string"},
		{"two answers on single-select", q, dialogReply{Answers: [][]string{{"Red", "Blue"}, {"Cat"}, {"3"}}}, "question 1 is single-select"},
		{"repeated question text", dup, dialogReply{Answers: [][]string{{"a"}, {"b"}}}, `asks "Same?" twice`},
		{"question without questions", questionRecord(`{}`), dialogReply{Answers: [][]string{{"a"}}}, "no questions"},
		{"answers on a permission", bash, dialogReply{Answers: [][]string{{"yes"}}}, "send decision, not answers"},
		{"answers and decision on a permission", bash, dialogReply{Answers: [][]string{{"yes"}}, Decision: "allow"}, "send decision, not answers"},
		{"no decision", bash, dialogReply{}, `send decision "allow" or "deny"`},
		{"unknown decision", bash, dialogReply{Decision: "always"}, `unknown decision "always"`},
		{"message with allow", bash, dialogReply{Decision: "allow", Message: "ok"}, `only with decision "deny"`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			err := validateReply(c.rec, c.reply)
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Fatalf("validateReply = %v, want error containing %q", err, c.want)
			}
			if out, err := buildDecision(c.rec, c.reply); err == nil {
				t.Errorf("buildDecision accepted it: %s", out)
			}
		})
	}
}

func TestValidateReplyAccepts(t *testing.T) {
	q := questionRecord(testQuestionsInput)
	bash := permissionRecord("Bash", `{"command":"ls"}`)
	for name, c := range map[string]struct {
		rec   dialogRecord
		reply dialogReply
	}{
		"question":        {q, dialogReply{Answers: [][]string{{"Red"}, {"Cat", "Dog"}, {"free"}}}},
		"allow":           {bash, dialogReply{Decision: "allow"}},
		"deny":            {bash, dialogReply{Decision: "deny"}},
		"deny with words": {bash, dialogReply{Decision: "deny", Message: "use make instead"}},
	} {
		if err := validateReply(c.rec, c.reply); err != nil {
			t.Errorf("%s: %v", name, err)
		}
	}
}

func TestDialogReplyJSON(t *testing.T) {
	var r dialogReply
	if err := json.Unmarshal([]byte(`{"answers":[["Blue"],["Cat","Fish"]]}`), &r); err != nil {
		t.Fatal(err)
	}
	if want := [][]string{{"Blue"}, {"Cat", "Fish"}}; !reflect.DeepEqual(r.Answers, want) {
		t.Errorf("answers = %v", r.Answers)
	}
	data, err := json.Marshal(dialogReply{Decision: "deny", Message: "no"})
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != `{"decision":"deny","message":"no"}` {
		t.Errorf("marshal = %s", data)
	}
}
