package main

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFocus(t *testing.T) {
	tests := []struct {
		name, target string
		wantFocus    string // the session focus call, "" for none
		want         focusOut
	}{
		{"right split pane", "BBBB2222-0000:right", "session focus right --target BBBB2222-0000",
			focusOut{Target: "BBBB2222-0000:right", Name: "sh:kobo", Workspace: "ops", Pane: "right"}},
		{"left pane of a split session", "sh:kobo", "session focus left --target BBBB2222-0000",
			focusOut{Target: "BBBB2222-0000", Name: "sh:kobo", Workspace: "ops", Pane: "left"}},
		{"session without a split", "AAAA1111", "",
			focusOut{Target: "AAAA1111-0000", Name: "agent", Workspace: "ops", Pane: "left"}},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			ctl, calls := fakeAgtermctlTree(t, treeJSON)
			s := &server{ctl: ctl, dir: t.TempDir()}
			_, out, err := s.focus(context.Background(), nil, focusIn{SessionID: tc.target})
			if err != nil {
				t.Fatal(err)
			}
			if out != tc.want {
				t.Errorf("focus = %+v, want %+v", out, tc.want)
			}
			log := calls()
			sel := strings.Index(log, "session select --target "+strings.SplitN(tc.want.Target, ":", 2)[0])
			if sel < 0 {
				t.Fatalf("no session select:\n%s", log)
			}
			if tc.wantFocus == "" {
				if strings.Contains(log, "session focus") {
					t.Errorf("session focus on a session without a split:\n%s", log)
				}
			} else if f := strings.Index(log, tc.wantFocus); f < sel {
				t.Errorf("want %q after session select:\n%s", tc.wantFocus, log)
			}
			if strings.Contains(log, "session type") {
				t.Errorf("focus typed into the pane:\n%s", log)
			}
		})
	}
}

// focus has none of ask's refusals: it types nothing.
func TestFocusNoRefusals(t *testing.T) {
	ctl, _ := fakeAgtermctlTree(t, treeJSON)
	s := &server{ctl: ctl, dir: t.TempDir(), self: selfAddr{SessionID: "AAAA1111-0000", Pane: "left"}}
	for _, target := range []string{"AAAA1111-0000", "shell"} { // own pane, bare shell
		if _, _, err := s.focus(context.Background(), nil, focusIn{SessionID: target}); err != nil {
			t.Errorf("focus %s: %v", target, err)
		}
	}
	ctl, _ = fakeAgtermctlTree(t, blockedTreeJSON)
	s = &server{ctl: ctl, dir: t.TempDir()}
	if _, _, err := s.focus(context.Background(), nil, focusIn{SessionID: "waiting"}); err != nil {
		t.Errorf("focus a blocked pane: %v", err)
	}
}

func TestFocusErrors(t *testing.T) {
	for _, target := range []string{"", "  ", "focused", "FOCUSED", "nope", "agent"} {
		ctl, calls := fakeAgtermctlTree(t, treeJSON)
		s := &server{ctl: ctl, dir: t.TempDir()}
		if _, _, err := s.focus(context.Background(), nil, focusIn{SessionID: target}); err == nil {
			t.Errorf("focus %q: want an error", target)
		}
		if strings.Contains(calls(), "session select") {
			t.Errorf("focus %q selected a session:\n%s", target, calls())
		}
	}
}

func TestFocusAgtermError(t *testing.T) {
	dir := t.TempDir()
	tree := filepath.Join(dir, "tree.json")
	if err := os.WriteFile(tree, []byte(`{"result":{"tree":`+treeJSON+`}}`), 0o600); err != nil {
		t.Fatal(err)
	}
	script := "#!/bin/sh\ncase \"$1 $2\" in\n tree*) cat '" + tree + "' ;;\n" +
		" 'session select') echo '{\"ok\":false,\"error\":\"boom\"}' ;;\n *) echo '{\"ok\":true,\"result\":{}}' ;;\nesac\n"
	bin := filepath.Join(dir, "agtermctl")
	if err := os.WriteFile(bin, []byte(script), 0o700); err != nil {
		t.Fatal(err)
	}
	s := &server{ctl: agtermctl{bin: bin}, dir: t.TempDir()}
	if _, _, err := s.focus(context.Background(), nil, focusIn{SessionID: "AAAA1111"}); err == nil || !strings.Contains(err.Error(), "boom") {
		t.Errorf("focus with agterm refusing: %v, want boom", err)
	}
}
