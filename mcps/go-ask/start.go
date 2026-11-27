package main

import (
	"context"
	"fmt"
	"log"
	"path/filepath"
	"strings"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type startIn struct {
	Project string `json:"project,omitempty" jsonschema:"a project name from the go-ask config, as projects lists it. Omitted: the config's default folder"`
	Agent   string `json:"agent,omitempty" jsonschema:"an agent name from the config's agents. Omitted: the project's agent, else the config's default agent"`
	Text    string `json:"text,omitempty" jsonschema:"the first message, sent like ask once the agent is ready. Claude only"`
	Focus   *bool  `json:"focus,omitempty" jsonschema:"select the new session in agterm. Default: true for a remote client (HTTP without an agterm session header), false for local ones"`
}

type startOut struct {
	Target    string `json:"target" jsonschema:"the new session's id; pass it to ask, recap and sessions"`
	Name      string `json:"name"`
	Dir       string `json:"dir"`
	Project   string `json:"project,omitempty"`
	Agent     string `json:"agent"`
	Workspace string `json:"workspace" jsonschema:"the agterm workspace the session opened in"`
	Sent      bool   `json:"sent" jsonschema:"true when text was typed into the new session"`
	RequestID string `json:"request_id,omitempty" jsonschema:"pass to answer to get the reply to text"`
	Status    string `json:"status,omitempty" jsonschema:"why text was not sent: timeout, error (the journal read or the send failed), or the pane's agent status such as blocked"`
	Detail    string `json:"detail,omitempty" jsonschema:"what was not done and why"`
}

// defaultReadyTimeout bounds start's wait for Claude to load; readyPoll is how often it looks.
// Text goes out the moment Claude shows up in the tree after its ready record: a paste sent
// right after SessionStart arrives whole.
const (
	defaultReadyTimeout = 30 * time.Second
	readyPoll           = 200 * time.Millisecond
)

func (s *server) readyWait() time.Duration {
	if s.readyTimeout > 0 {
		return s.readyTimeout
	}
	return defaultReadyTimeout
}

// The stages of waitReady, named in the detail when one of them times out.
const (
	stageNoPane  = "no pane"
	stageNoReady = "no ready"
	stageNoAgent = "no agent"
)

// start opens a session running an agent in a configured folder and, for Claude, sends the
// first message once Claude has loaded. A session that is open but did not get the text is a
// result, not an error: the caller still needs its target.
func (s *server) start(ctx context.Context, _ *mcp.CallToolRequest, in startIn) (*mcp.CallToolResult, startOut, error) {
	c, err := loadConfig(s.configPath)
	if err != nil {
		return nil, startOut{}, err
	}
	l, err := c.resolveStart(in.Project, in.Agent)
	if err != nil {
		return nil, startOut{}, err
	}
	cmd, _, err := remoteCommand(l, s.dir)
	if err != nil {
		return nil, startOut{}, err
	}
	claude := isClaudeCommand(l.Command)
	// A command that runs claude inside a wrapper, such as zsh -lc 'claude', gets no flags and no
	// first message: go-ask cannot reach into the wrapper.
	wrapped := !claude && agentName(commandWords(l.Command)) == "claude"

	since := time.Now().UnixMilli()
	id, err := s.ctl.newSession(ctx, newSessionOpts{Cwd: l.Dir, Command: cmd, Name: l.Project, Workspace: l.Workspace, Select: s.focusOn(in.Focus)})
	if err != nil {
		return nil, startOut{}, err
	}
	name := l.Project
	if name == "" {
		name = filepath.Base(l.Dir) // agterm's own default name
	}
	out := startOut{Target: id, Name: name, Dir: l.Dir, Project: l.Project, Agent: l.Agent, Workspace: l.Workspace}

	var details []string
	if !claude && (l.Prompt != "" || len(l.DisallowedTools) > 0) {
		if wrapped {
			details = append(details, "This agent runs Claude through a wrapper, so it got neither the remote prompt nor the "+
				"disallowed tools: agent commands must start with the claude binary.")
		} else {
			details = append(details, "The remote prompt and disallowed tools apply to Claude only; this agent got neither.")
		}
	}
	finish := func() (*mcp.CallToolResult, startOut, error) {
		out.Detail = strings.Join(details, " ")
		return nil, out, nil
	}
	if strings.TrimSpace(in.Text) == "" {
		return finish()
	}
	if !claude {
		if wrapped {
			details = append(details, "The first message was not sent: go-ask cannot tell when a wrapped Claude is ready, and "+
				"agent commands must start with the binary. Send it with ask once the agent is ready.")
		} else {
			details = append(details, "The first message works for Claude only for now; send it with ask once the agent is ready.")
		}
		return finish()
	}

	p, stage, err := s.waitReady(ctx, id, since)
	if err != nil {
		log.Printf("start: session %s stays open: %v", id, err)
		if ctx.Err() != nil {
			return nil, startOut{}, ctx.Err()
		}
		out.Status = "error"
		details = append(details, "The session is open, but waiting for Claude failed: "+err.Error()+". Nothing was sent.")
		return finish()
	}
	wait := s.readyWait()
	switch stage {
	case stageNoPane:
		out.Status = "timeout"
		details = append(details, fmt.Sprintf("The new session had no pane in agterm's tree after %s (%s). Nothing was sent.", wait, stage))
		return finish()
	case stageNoReady:
		out.Status = "timeout"
		details = append(details, fmt.Sprintf("No ready signal from Claude in %s: is go-ask hook installed for SessionStart, "+
			"or is a trust dialog open? Nothing was sent; send it with ask once Claude is ready.", wait))
		return finish()
	case stageNoAgent:
		out.Status = "timeout"
		details = append(details, fmt.Sprintf("Claude signalled ready, but agterm showed no agent in the pane's foreground "+
			"after %s (%s). Nothing was sent; check the session, then send it with ask.", wait, stage))
		return finish()
	}
	// sendRequest runs the same check and would fail with an error; checking here first makes a
	// pane that cannot take text (here only blocked can happen) a status in the result, since the
	// session exists either way.
	if err := checkSendable(p); err != nil {
		out.Status = p.Status
		details = append(details, err.Error())
		return finish()
	}
	reqID, err := s.sendRequest(ctx, p, in.Text)
	if err != nil {
		if ctx.Err() != nil {
			log.Printf("start: session %s stays open: %v", id, ctx.Err())
			return nil, startOut{}, ctx.Err()
		}
		out.Status = "error"
		details = append(details, "The session is open, but sending the first message failed: "+err.Error())
		return finish()
	}
	out.Sent, out.RequestID = true, reqID
	return finish()
}

// waitReady waits for the new session sessionID to take text, within one deadline of
// readyWait for three stages polled every readyPoll: (1) the session's left pane with a pane id
// in the tree; (2) a ready record at or after since in that pane's journal; (3) the tree shows
// claude in that pane's foreground, or the pane is blocked. Claude's foreground can show up
// about a second after its SessionStart hook ran. It returns the last pane read and "" when
// stage 3 passed, else the stage that timed out. The error is the context's when it is
// cancelled, or a turn journal that exists but cannot be read.
func (s *server) waitReady(ctx context.Context, sessionID string, since int64) (Pane, string, error) {
	deadline := time.Now().Add(s.readyWait())
	// next waits one poll and reports false once the deadline has passed.
	next := func() (bool, error) {
		left := time.Until(deadline)
		if left <= 0 {
			return false, nil
		}
		t := time.NewTimer(min(readyPoll, left))
		defer t.Stop()
		select {
		case <-ctx.Done():
			return false, ctx.Err()
		case <-t.C:
			return true, nil
		}
	}

	var p Pane
	for {
		// A failing tree read is retried until the deadline: agterm may be busy creating the session.
		if panes, err := s.ctl.panes(ctx, s.self); err == nil {
			if found, ok := findSessionPane(panes, sessionID, "left"); ok && found.paneID != "" {
				p = found
				break
			}
		}
		if more, err := next(); err != nil {
			return Pane{}, "", err
		} else if !more {
			return Pane{}, stageNoPane, nil
		}
	}

	journal := journalPath(s.dir, p.paneID)
	for {
		recs, err := readTurns(journal)
		if err != nil {
			return p, "", fmt.Errorf("read the turn journal of %s: %w", sessionID, err)
		}
		if hasReady(recs, since) {
			break
		}
		if more, err := next(); err != nil {
			return Pane{}, "", err
		} else if !more {
			return p, stageNoReady, nil
		}
	}

	for {
		if panes, err := s.ctl.panes(ctx, s.self); err == nil {
			if found, ok := findPaneByID(panes, p.paneID); ok {
				p = found
				if p.Agent == "claude" || p.Status == "blocked" {
					return p, "", nil
				}
			}
		}
		if more, err := next(); err != nil {
			return Pane{}, "", err
		} else if !more {
			return p, stageNoAgent, nil
		}
	}
}

// findSessionPane returns the given side (left or right) of the session with id sessionID.
func findSessionPane(panes []Pane, sessionID, side string) (Pane, bool) {
	for _, p := range panes {
		if p.sessionID == sessionID && p.Pane == side {
			return p, true
		}
	}
	return Pane{}, false
}

// hasReady reports whether recs hold a ready record written at or after since.
func hasReady(recs []turnRecord, since int64) bool {
	for _, r := range recs {
		if r.Event == "ready" && r.T >= since {
			return true
		}
	}
	return false
}
