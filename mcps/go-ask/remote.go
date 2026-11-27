package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

// isClaudeCommand reports whether an agent command runs Claude Code directly: its first word,
// after leading VAR=value words, has basename "claude". A wrapper such as `zsh -lc 'claude'`
// is not Claude: go-ask cannot add flags to the command inside it.
func isClaudeCommand(cmd string) bool {
	for _, w := range strings.Fields(cmd) {
		if strings.Contains(w, "=") {
			continue
		}
		return filepath.Base(w) == "claude"
	}
	return false
}

// writePromptFile stores the remote prompt as <stateDir>/prompts/<sha256 hex>.md (dir 0700,
// file 0600) and returns its path. The same text maps to the same file, written only when missing.
func writePromptFile(stateDir, text string) (string, error) {
	dir := filepath.Join(stateDir, "prompts")
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return "", err
	}
	sum := sha256.Sum256([]byte(text))
	path := filepath.Join(dir, hex.EncodeToString(sum[:])+".md")
	if _, err := os.Stat(path); err == nil {
		return path, nil
	} else if !errors.Is(err, fs.ErrNotExist) {
		return "", err
	}
	// writeFileAtomic creates its temp file with os.CreateTemp, so the file ends up 0600.
	if err := writeFileAtomic(path, []byte(text)); err != nil {
		return "", err
	}
	return path, nil
}

var bareShellWord = regexp.MustCompile(`^[A-Za-z0-9_./,=-]+$`)

// shellQuote makes s one POSIX shell word: plain words stay bare, anything else is
// single-quoted, with each single quote closed, escaped and reopened.
func shellQuote(s string) string {
	if bareShellWord.MatchString(s) {
		return s
	}
	return "'" + strings.ReplaceAll(s, "'", `'\''`) + "'"
}

// remoteCommand appends the remote setup to a Claude agent command: the prompt as
// --append-system-prompt-file and the tool list as --disallowedTools. agterm runs --command
// through a shell, so both values are shell-quoted. applied is true when anything was
// appended. A command that is not Claude comes back unchanged and no prompt file is written.
func remoteCommand(l launch, stateDir string) (string, bool, error) {
	if !isClaudeCommand(l.Command) {
		return l.Command, false, nil
	}
	cmd := l.Command
	applied := false
	if l.Prompt != "" {
		path, err := writePromptFile(stateDir, l.Prompt)
		if err != nil {
			return "", false, fmt.Errorf("write the remote prompt: %w", err)
		}
		cmd += " --append-system-prompt-file " + shellQuote(path)
		applied = true
	}
	if len(l.DisallowedTools) > 0 {
		cmd += " --disallowedTools " + shellQuote(strings.Join(l.DisallowedTools, ","))
		applied = true
	}
	return cmd, applied, nil
}
