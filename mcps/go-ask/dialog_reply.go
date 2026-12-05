package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strconv"
	"strings"
)

// askUserQuestionTool is the tool name of Claude's question dialog; every other tool name is a
// permission prompt.
const askUserQuestionTool = "AskUserQuestion"

// exitPlanModeTool is the one permission whose allow must carry the tool input back.
const exitPlanModeTool = "ExitPlanMode"

// defaultDenyMessage is what Claude reads when a deny comes without a message.
const defaultDenyMessage = "Denied from go-ask."

// dialogReply is the reply file respond writes for a dialog: answers for an AskUserQuestion, or a
// decision (and, with deny, a message) for a permission prompt.
type dialogReply struct {
	Answers  [][]string `json:"answers,omitempty"`  // one entry per question, in order
	Decision string     `json:"decision,omitempty"` // "allow" | "deny"
	Message  string     `json:"message,omitempty"`  // only with "deny"
}

// dialogQuestion is one question of an AskUserQuestion tool input.
type dialogQuestion struct {
	Question    string         `json:"question"`
	Header      string         `json:"header"`
	MultiSelect bool           `json:"multiSelect"`
	Options     []dialogOption `json:"options"`
}

// dialogOption is one option of a dialogQuestion.
type dialogOption struct {
	Label       string `json:"label"`
	Description string `json:"description"`
}

// parseQuestions reads the questions of an AskUserQuestion tool input.
func parseQuestions(raw json.RawMessage) ([]dialogQuestion, error) {
	var in struct {
		Questions []dialogQuestion `json:"questions"`
	}
	if len(bytes.TrimSpace(raw)) == 0 {
		return nil, errors.New("the dialog has no tool input")
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		return nil, fmt.Errorf("parse questions: %w", err)
	}
	if len(in.Questions) == 0 {
		return nil, errors.New("the dialog has no questions")
	}
	return in.Questions, nil
}

// validateReply checks r against the dialog rec: answers only for an AskUserQuestion (one entry
// per question, exactly one string for a single-select question, at least one for multiSelect, no
// empty strings, no two questions with the same text), a decision only for any other tool
// ("allow" or "deny"), a message only with "deny".
func validateReply(rec dialogRecord, r dialogReply) error {
	if rec.ToolName == askUserQuestionTool {
		if r.Decision != "" || r.Message != "" {
			return errors.New("this dialog is a question: send answers, not decision or message")
		}
		qs, err := parseQuestions(rec.ToolInput)
		if err != nil {
			return err
		}
		seen := map[string]bool{}
		for _, q := range qs {
			if seen[q.Question] {
				return fmt.Errorf("the dialog asks %q twice; answer it in the terminal", q.Question)
			}
			seen[q.Question] = true
		}
		if len(r.Answers) != len(qs) {
			return fmt.Errorf("the dialog has %d question(s), got %d answer(s): send one entry per question, in order", len(qs), len(r.Answers))
		}
		for i, q := range qs {
			a := r.Answers[i]
			if len(a) == 0 {
				return fmt.Errorf("answer %d is empty", i+1)
			}
			if !q.MultiSelect && len(a) != 1 {
				return fmt.Errorf("question %d is single-select: send exactly one string, got %d", i+1, len(a))
			}
			for _, s := range a {
				if strings.TrimSpace(s) == "" {
					return fmt.Errorf("answer %d has an empty string", i+1)
				}
			}
		}
		return nil
	}
	if len(r.Answers) > 0 {
		return fmt.Errorf("this dialog is a %s permission: send decision, not answers", rec.ToolName)
	}
	switch r.Decision {
	case "allow":
		if r.Message != "" {
			return errors.New("message goes only with decision \"deny\"")
		}
	case "deny":
	case "":
		return errors.New("this dialog is a permission: send decision \"allow\" or \"deny\"")
	default:
		return fmt.Errorf("unknown decision %q: use \"allow\" or \"deny\"", r.Decision)
	}
	return nil
}

var optionNumber = regexp.MustCompile(`^[0-9]+$`)

// resolveAnswer maps one answer string of q: an option label picks it, else a 1-based option
// number within range picks that option's label, else the string is free text.
func resolveAnswer(q dialogQuestion, s string) string {
	for _, o := range q.Options {
		if o.Label == s {
			return s
		}
	}
	if optionNumber.MatchString(s) {
		if n, err := strconv.Atoi(s); err == nil && n >= 1 && n <= len(q.Options) {
			return q.Options[n-1].Label
		}
	}
	return s
}

// permissionDecision is the decision of a PermissionRequest hook output.
type permissionDecision struct {
	Behavior     string          `json:"behavior"`
	UpdatedInput json.RawMessage `json:"updatedInput,omitempty"`
	Message      string          `json:"message,omitempty"`
}

type permissionHookOutput struct {
	HookSpecificOutput struct {
		HookEventName string             `json:"hookEventName"`
		Decision      permissionDecision `json:"decision"`
	} `json:"hookSpecificOutput"`
}

// buildDecision validates r against rec and returns the PermissionRequest hook output that
// carries it. An AskUserQuestion becomes allow with updatedInput = the stored input plus answers
// (question text to the picked labels or free text, joined ", " in the order given). Any other
// tool becomes allow (with updatedInput = the stored input only for ExitPlanMode) or deny with the
// message (defaultDenyMessage when empty).
func buildDecision(rec dialogRecord, r dialogReply) ([]byte, error) {
	if err := validateReply(rec, r); err != nil {
		return nil, err
	}
	var d permissionDecision
	switch {
	case rec.ToolName == askUserQuestionTool:
		qs, err := parseQuestions(rec.ToolInput)
		if err != nil {
			return nil, err
		}
		answers := make(map[string]string, len(qs))
		for i, q := range qs {
			picked := make([]string, len(r.Answers[i]))
			for j, s := range r.Answers[i] {
				picked[j] = resolveAnswer(q, s)
			}
			answers[q.Question] = strings.Join(picked, ", ")
		}
		var input map[string]json.RawMessage
		if err := json.Unmarshal(rec.ToolInput, &input); err != nil {
			return nil, fmt.Errorf("parse tool input: %w", err)
		}
		a, err := json.Marshal(answers)
		if err != nil {
			return nil, err
		}
		input["answers"] = a
		updated, err := json.Marshal(input)
		if err != nil {
			return nil, err
		}
		d = permissionDecision{Behavior: "allow", UpdatedInput: updated}
	case r.Decision == "allow":
		d = permissionDecision{Behavior: "allow"}
		if rec.ToolName == exitPlanModeTool {
			d.UpdatedInput = rec.ToolInput
			if len(bytes.TrimSpace(d.UpdatedInput)) == 0 {
				d.UpdatedInput = json.RawMessage("{}")
			}
		}
	default: // deny
		d = permissionDecision{Behavior: "deny", Message: r.Message}
		if strings.TrimSpace(d.Message) == "" {
			d.Message = defaultDenyMessage
		}
	}
	var out permissionHookOutput
	out.HookSpecificOutput.HookEventName = "PermissionRequest"
	out.HookSpecificOutput.Decision = d
	return json.Marshal(out)
}
