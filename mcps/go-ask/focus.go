package main

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type focusIn struct {
	SessionID string `json:"session_id" jsonschema:"the session to show: a session id, a unique id prefix or an exact session name, with :right appended for the split pane; take it from sessions"`
}

type focusOut struct {
	Target    string `json:"target"`
	Name      string `json:"name"`
	Workspace string `json:"workspace"`
	Pane      string `json:"pane" jsonschema:"left or right"`
}

// focus shows a session in agterm: it selects it, which also switches agterm to its workspace,
// and focuses the named pane when the session is split. It types nothing, so none of ask's
// refusals apply: the caller's own pane, a bare shell and a blocked agent can all be shown.
func (s *server) focus(ctx context.Context, _ *mcp.CallToolRequest, in focusIn) (*mcp.CallToolResult, focusOut, error) {
	target := strings.TrimSpace(in.SessionID)
	if target == "" {
		return nil, focusOut{}, errors.New("session_id is empty; take a target from sessions")
	}
	if strings.EqualFold(target, "focused") {
		return nil, focusOut{}, errors.New(`session_id "focused" names the pane that already has focus; pass a target from sessions`)
	}
	panes, err := s.ctl.panes(ctx, s.self)
	if err != nil {
		return nil, focusOut{}, err
	}
	p, err := resolveTarget(panes, target)
	if err != nil {
		return nil, focusOut{}, err
	}
	if err := s.ctl.focus(ctx, p, hasSplit(panes, p.sessionID)); err != nil {
		return nil, focusOut{}, fmt.Errorf("focus %s: %w", p.Target, err)
	}
	return nil, focusOut{Target: p.Target, Name: p.Name, Workspace: p.Workspace, Pane: p.Pane}, nil
}
