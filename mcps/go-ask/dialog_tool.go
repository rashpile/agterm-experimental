package main

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// screenLines is how many lines of the terminal dialog shows when no hook recorded the dialog.
const screenLines = 40

type dialogIn struct {
	SessionID string `json:"session_id,omitempty" jsonschema:"focused for the pane the user has focus on in agterm; or a session id, unique id prefix or exact session name, with :right appended for the split pane. Omitted: the focused pane"`
}

// dialogOptionView is one option of a question, numbered from 1 as Claude shows it.
type dialogOptionView struct {
	Number      int    `json:"number" jsonschema:"1-based option number; respond accepts it in place of the label"`
	Label       string `json:"label"`
	Description string `json:"description,omitempty"`
}

type dialogQuestionView struct {
	Question    string             `json:"question"`
	Header      string             `json:"header,omitempty"`
	MultiSelect bool               `json:"multi_select" jsonschema:"true when one or more options may be picked"`
	Options     []dialogOptionView `json:"options"`
}

// dialogView is one pending dialog as dialog and answer show it.
type dialogView struct {
	DialogID  string               `json:"dialog_id" jsonschema:"pass to respond to answer this dialog"`
	Kind      string               `json:"kind" jsonschema:"question for an AskUserQuestion, permission for a permission prompt"`
	ToolName  string               `json:"tool_name"`
	Questions []dialogQuestionView `json:"questions,omitempty" jsonschema:"the questions of a question dialog, in order"`
	ToolInput any                  `json:"tool_input,omitempty" jsonschema:"the tool input a permission prompt asks about"`
	CreatedAt int64                `json:"created_at" jsonschema:"when the dialog was raised, Unix milliseconds"`
}

type dialogOut struct {
	Target  string       `json:"target"`
	Name    string       `json:"name"`
	Status  string       `json:"status,omitempty" jsonschema:"agterm agent status of the pane"`
	Dialogs []dialogView `json:"dialogs" jsonschema:"the pending dialogs, oldest first; empty when none is recorded"`
	Screen  string       `json:"screen,omitempty" jsonschema:"the last lines of the terminal, when the pane is blocked and no dialog is recorded"`
	Detail  string       `json:"detail,omitempty"`
}

// viewDialog turns a stored record into what the tools show. A question whose input does not
// parse is shown with its raw input, like a permission.
func viewDialog(rec dialogRecord) dialogView {
	v := dialogView{DialogID: rec.ID, Kind: "permission", ToolName: rec.ToolName, CreatedAt: rec.T}
	if rec.ToolName == askUserQuestionTool {
		v.Kind = "question"
		if qs, err := parseQuestions(rec.ToolInput); err == nil {
			for _, q := range qs {
				qv := dialogQuestionView{Question: q.Question, Header: q.Header, MultiSelect: q.MultiSelect, Options: []dialogOptionView{}}
				for i, o := range q.Options {
					qv.Options = append(qv.Options, dialogOptionView{Number: i + 1, Label: o.Label, Description: o.Description})
				}
				v.Questions = append(v.Questions, qv)
			}
			return v
		}
	}
	var in any
	if len(rec.ToolInput) > 0 && json.Unmarshal(rec.ToolInput, &in) == nil {
		v.ToolInput = in
	}
	return v
}

// paneDialogs returns the live recorded dialogs of the pane with agterm pane id paneID, oldest
// first. A pane without an id has none.
func (s *server) paneDialogs(paneID string) ([]dialogView, error) {
	views := []dialogView{}
	if paneID == "" {
		return views, nil
	}
	recs, err := listDialogs(s.dir, paneID, pidAlive)
	if err != nil {
		return nil, err
	}
	for _, r := range recs {
		views = append(views, viewDialog(r))
	}
	return views, nil
}

// dialog reads the pending dialog of a pane. It types nothing, so the caller's own pane is
// allowed; a bare shell has no agent to wait on and is refused. Records show only while agterm
// says the pane is blocked: a record of a permission denied in the terminal (which fires no
// PostToolUse) must not show on an idle pane.
func (s *server) dialog(ctx context.Context, _ *mcp.CallToolRequest, in dialogIn) (*mcp.CallToolResult, dialogOut, error) {
	target := strings.TrimSpace(in.SessionID)
	if target == "" {
		target = "focused"
	}
	panes, err := s.ctl.panes(ctx, s.self)
	if err != nil {
		return nil, dialogOut{}, err
	}
	p, err := resolveTarget(panes, target)
	if err != nil {
		return nil, dialogOut{}, err
	}
	if p.Foreground == "" {
		return nil, dialogOut{}, fmt.Errorf("%s (%s) is at a bare shell: no agent there can wait on a dialog", p.Target, p.Name)
	}
	out := dialogOut{Target: p.Target, Name: p.Name, Status: p.Status, Dialogs: []dialogView{}}
	if p.Status != "blocked" {
		status := p.Status
		if status == "" {
			status = "unknown"
		}
		out.Detail = fmt.Sprintf("The pane is not blocked (status %s), so no dialog is waiting.", status)
		return nil, out, nil
	}
	views, err := s.paneDialogs(p.paneID)
	if err != nil {
		return nil, dialogOut{}, fmt.Errorf("read the pending dialogs of %s: %w", p.Target, err)
	}
	if len(views) > 0 {
		out.Dialogs = views
		out.Detail = "Answer a dialog with respond and its dialog_id. The person at the Mac can answer it in the terminal too; the first answer wins."
		if len(views) > 1 {
			out.Detail += " Several dialogs are listed, oldest first: subagents raise theirs at once, the terminal shows one at a time, and respond answers any of them."
		}
		return nil, out, nil
	}
	out.Detail = "The pane is blocked, but no dialog is recorded: the go-ask hook records Claude dialogs only, " +
		"and only in sessions started after the PermissionRequest hook was installed. Only the terminal can answer it; " +
		"screen holds the last lines of the pane."
	screen, err := s.ctl.screen(ctx, p, screenLines)
	if err != nil {
		out.Detail += " Reading the screen failed: " + err.Error()
	}
	out.Screen = screen
	return nil, out, nil
}
