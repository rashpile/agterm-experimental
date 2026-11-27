package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func TestIsClaudeCommand(t *testing.T) {
	cases := map[string]bool{
		"claude":                    true,
		"claude --model opus":       true,
		"/opt/homebrew/bin/claude":  true,
		"FOO=1 claude":              true,
		"FOO=1 claude --model opus": true,
		"CLAUDE_CONFIG_DIR='/Users/me/Claude Work' claude": true,
		`CLAUDE_CONFIG_DIR="/Users/me/Claude Work" claude`: true,
		`A="x \" y" B='p q'r claude --model opus`:          true,
		`A=x\ y claude`: true,
		"CLAUDE_CONFIG_DIR='/a b' zsh -lc claude": false,
		"CLAUDE_CONFIG_DIR='/a b claude":          false,
		"--x=1 claude":                            false,
		"zsh -lc 'claude --model opus'":           false,
		"codex":                                   false,
		"pi":                                      false,
		"node claude-wrapper":                     false,
		"":                                        false,
	}
	for cmd, want := range cases {
		if got := isClaudeCommand(cmd); got != want {
			t.Errorf("isClaudeCommand(%q) = %v, want %v", cmd, got, want)
		}
	}
}

func TestWritePromptFile(t *testing.T) {
	dir := t.TempDir()
	p1, err := writePromptFile(dir, "hello")
	if err != nil {
		t.Fatal(err)
	}
	p2, err := writePromptFile(dir, "hello")
	if err != nil {
		t.Fatal(err)
	}
	if p1 != p2 {
		t.Errorf("same text, different paths: %q vs %q", p1, p2)
	}
	sum := sha256.Sum256([]byte("hello"))
	if want := filepath.Join(dir, "prompts", hex.EncodeToString(sum[:])+".md"); p1 != want {
		t.Errorf("path = %q, want %q", p1, want)
	}
	data, err := os.ReadFile(p1)
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != "hello" {
		t.Errorf("content = %q, want %q", data, "hello")
	}
	fi, err := os.Stat(p1)
	if err != nil {
		t.Fatal(err)
	}
	if mode := fi.Mode().Perm(); mode != 0o600 {
		t.Errorf("file mode = %o, want 600", mode)
	}
	di, err := os.Stat(filepath.Join(dir, "prompts"))
	if err != nil {
		t.Fatal(err)
	}
	if mode := di.Mode().Perm(); mode != 0o700 {
		t.Errorf("dir mode = %o, want 700", mode)
	}
	p3, err := writePromptFile(dir, "other")
	if err != nil {
		t.Fatal(err)
	}
	if p3 == p1 {
		t.Errorf("other text got the same path %q", p3)
	}
}

func TestRemoteCommand(t *testing.T) {
	dir := t.TempDir()
	cmd, applied, err := remoteCommand(launch{Command: "claude", Prompt: "P", DisallowedTools: []string{"AskUserQuestion"}}, dir)
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256([]byte("P"))
	path := filepath.Join(dir, "prompts", hex.EncodeToString(sum[:])+".md")
	if want := "claude --append-system-prompt-file " + path + " --disallowedTools AskUserQuestion"; cmd != want {
		t.Errorf("cmd = %q, want %q", cmd, want)
	}
	if !applied {
		t.Error("applied = false, want true")
	}

	cmd, applied, err = remoteCommand(launch{Command: "claude"}, dir)
	if err != nil {
		t.Fatal(err)
	}
	if cmd != "claude" || applied {
		t.Errorf("empty prompt and tools: cmd = %q, applied = %v; want claude, false", cmd, applied)
	}

	other := t.TempDir()
	cmd, applied, err = remoteCommand(launch{Command: "codex", Prompt: "P", DisallowedTools: []string{"AskUserQuestion"}}, other)
	if err != nil {
		t.Fatal(err)
	}
	if cmd != "codex" || applied {
		t.Errorf("codex: cmd = %q, applied = %v; want codex, false", cmd, applied)
	}
	if _, err := os.Stat(filepath.Join(other, "prompts")); !os.IsNotExist(err) {
		t.Errorf("codex: prompts dir exists or stat failed: %v", err)
	}
}

func TestRemoteCommandQuoting(t *testing.T) {
	stateDir := filepath.Join(t.TempDir(), "a b")
	prompt := "It's \"quoted\", costs $HOME and `date`,\nновая строка.\n"
	tools := []string{"AskUserQuestion", "ExitPlanMode"}

	fakeDir := t.TempDir()
	script := "#!/bin/sh\nprintf '%s\\0' \"$@\"\n"
	if err := os.WriteFile(filepath.Join(fakeDir, "claude"), []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", fakeDir+":"+os.Getenv("PATH"))

	cmd, applied, err := remoteCommand(launch{Command: "claude", Prompt: prompt, DisallowedTools: tools}, stateDir)
	if err != nil {
		t.Fatal(err)
	}
	if !applied {
		t.Fatal("applied = false, want true")
	}
	sum := sha256.Sum256([]byte(prompt))
	path := filepath.Join(stateDir, "prompts", hex.EncodeToString(sum[:])+".md")
	want := []string{"--append-system-prompt-file", path, "--disallowedTools", "AskUserQuestion,ExitPlanMode"}

	shells := []string{"/bin/sh"}
	if _, err := os.Stat("/bin/zsh"); err == nil {
		shells = append(shells, "/bin/zsh")
	}
	for _, sh := range shells {
		out, err := exec.Command(sh, "-c", cmd).Output()
		if err != nil {
			t.Fatalf("%s -c %q: %v", sh, cmd, err)
		}
		got := strings.Split(string(bytes.TrimSuffix(out, []byte{0})), "\x00")
		if !reflect.DeepEqual(got, want) {
			t.Errorf("%s: args = %q, want %q", sh, got, want)
		}
	}

	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != prompt {
		t.Errorf("prompt file = %q, want %q", data, prompt)
	}
}

func TestShellQuote(t *testing.T) {
	cases := map[string]string{
		"AskUserQuestion,ExitPlanMode": "AskUserQuestion,ExitPlanMode",
		"/tmp/x.md":                    "/tmp/x.md",
		"/tmp/a b/x.md":                "'/tmp/a b/x.md'",
		"it's":                         `'it'\''s'`,
		"":                             "''",
	}
	for in, want := range cases {
		if got := shellQuote(in); got != want {
			t.Errorf("shellQuote(%q) = %q, want %q", in, got, want)
		}
	}
}
