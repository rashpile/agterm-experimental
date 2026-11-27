package main

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const specConfigYAML = `default_dir: ~/workspace/repos
default_agent: claude
agents:
  claude: claude
  codex: codex
prompt: |
  You are driven remotely.
disallowed_tools: [AskUserQuestion]
projects:
  - name: go-ask
    dir: ~/workspace/repos/agterm-experimental/mcps/go-ask
  - name: other-project
    dir: ~/workspace/repos/other-project
    agent: codex
  - name: scratch
    dir: ~/tmp/scratch
    prompt: ""
`

// writeConfig writes body to a config.yaml in a fresh temp dir and returns its path.
func writeConfig(t *testing.T, body string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "config.yaml")
	if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func mustLoadConfig(t *testing.T, body string) Config {
	t.Helper()
	c, err := loadConfig(writeConfig(t, body))
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestDefaultConfigPath(t *testing.T) {
	got := defaultConfigPath(func(k string) string {
		if k == "HOME" {
			return "/Users/someone"
		}
		return ""
	})
	if got != "/Users/someone/.config/goask/config.yaml" {
		t.Fatalf("got %q", got)
	}
}

func TestLoadConfig(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	c := mustLoadConfig(t, specConfigYAML)
	if c.DefaultDir != filepath.Join(home, "workspace/repos") {
		t.Errorf("DefaultDir = %q", c.DefaultDir)
	}
	if len(c.Projects) != 3 {
		t.Fatalf("projects: %+v", c.Projects)
	}
	for _, p := range c.Projects {
		if !strings.HasPrefix(p.Dir, home+"/") {
			t.Errorf("project %s dir %q not under HOME", p.Name, p.Dir)
		}
	}
	if c.Projects[0].Agent != "claude" || c.Projects[1].Agent != "codex" {
		t.Errorf("agents: %q %q", c.Projects[0].Agent, c.Projects[1].Agent)
	}
	if c.Projects[0].Prompt != nil || c.Projects[2].Prompt == nil || *c.Projects[2].Prompt != "" {
		t.Errorf("prompts: %v %v", c.Projects[0].Prompt, c.Projects[2].Prompt)
	}
	if c.Prompt != "You are driven remotely.\n" {
		t.Errorf("Prompt = %q", c.Prompt)
	}
	if c.DisallowedTools == nil || !reflect.DeepEqual(*c.DisallowedTools, []string{"AskUserQuestion"}) {
		t.Errorf("DisallowedTools = %v", c.DisallowedTools)
	}
}

func TestLoadConfigErrors(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	const agents = "default_agent: claude\nagents:\n  claude: claude\n"
	const base = "default_dir: /tmp\n" + agents
	tests := []struct {
		name string
		body string // "" with missing: no file
		want []string
	}{
		{"invalid yaml", "projects: [\n", []string{"line"}},
		{"no default_dir", agents, []string{"default_dir"}},
		{"default_agent not in agents", "default_dir: /tmp\ndefault_agent: gemini\nagents:\n  claude: claude\n", []string{"default_agent", "gemini"}},
		{"no default_agent", "default_dir: /tmp\nagents:\n  claude: claude\n", []string{"default_agent"}},
		{"blank agent command", "default_dir: /tmp\ndefault_agent: claude\nagents:\n  claude: \"  \"\n", []string{"claude", "command"}},
		{"relative default_dir", "default_dir: rel/dir\n" + agents, []string{"absolute", "rel/dir"}},
		{"relative project dir", base + "projects:\n  - name: a\n    dir: rel\n", []string{"absolute", "rel"}},
		{"duplicate project", base + "projects:\n  - name: go-ask\n    dir: /tmp\n  - name: Go-Ask\n    dir: /tmp\n", []string{"duplicate project", "Go-Ask"}},
		{"empty name", base + "projects:\n  - name: \"\"\n    dir: /tmp\n", []string{"name"}},
		{"no dir", base + "projects:\n  - name: alpha\n", []string{"alpha", "dir"}},
		{"unknown project agent", base + "projects:\n  - name: alpha\n    dir: /tmp\n    agent: nope\n", []string{"alpha", "nope"}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			path := writeConfig(t, tt.body)
			_, err := loadConfig(path)
			if err == nil {
				t.Fatal("want an error")
			}
			if !strings.Contains(err.Error(), path) {
				t.Errorf("error %q does not name the file", err)
			}
			for _, w := range tt.want {
				if !strings.Contains(err.Error(), w) {
					t.Errorf("error %q lacks %q", err, w)
				}
			}
		})
	}
	t.Run("missing file", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "nope.yaml")
		_, err := loadConfig(path)
		if err == nil || !strings.Contains(err.Error(), path) || !strings.Contains(err.Error(), "no such file") {
			t.Fatalf("got %v", err)
		}
	})
}

// resolveConfig is a config with two real project dirs: go-ask (default agent claude) and pk
// (agent codex).
func resolveConfig(t *testing.T, extra string) Config {
	t.Helper()
	root := t.TempDir()
	for _, d := range []string{"def", "go-ask", "pk"} {
		if err := os.Mkdir(filepath.Join(root, d), 0o700); err != nil {
			t.Fatal(err)
		}
	}
	return mustLoadConfig(t, "default_dir: "+root+"/def\ndefault_agent: claude\nagents:\n  claude: claude --model opus\n  codex: codex\n  pi: pi\n"+extra+
		"projects:\n  - name: go-ask\n    dir: "+root+"/go-ask\n  - name: pk\n    dir: "+root+"/pk\n    agent: codex\n")
}

func TestResolveProjectName(t *testing.T) {
	c := resolveConfig(t, "")
	l, err := c.resolveStart(" Go-Ask ", "")
	if err != nil {
		t.Fatal(err)
	}
	if l.Project != "go-ask" || l.Dir != c.Projects[0].Dir {
		t.Errorf("got %+v", l)
	}
	_, err = c.resolveStart("zzz", "")
	if err == nil || !strings.Contains(err.Error(), "unknown project") || !strings.Contains(err.Error(), "go-ask, pk") {
		t.Fatalf("got %v", err)
	}
}

func TestResolveAgentOrder(t *testing.T) {
	c := resolveConfig(t, "")
	tests := []struct {
		project, agent, want string
	}{
		{"go-ask", "codex", "codex"}, // argument beats project's (default) claude
		{"pk", "", "codex"},          // project beats default
		{"pk", "pi", "pi"},           // argument beats project
		{"go-ask", "", "claude"},     // no argument, no project agent: default
		{"", "", "claude"},           // no project: default
	}
	for _, tt := range tests {
		l, err := c.resolveStart(tt.project, tt.agent)
		if err != nil {
			t.Fatalf("%+v: %v", tt, err)
		}
		if l.Agent != tt.want || l.Command != c.Agents[tt.want] {
			t.Errorf("%+v: got agent %q command %q", tt, l.Agent, l.Command)
		}
	}
	_, err := c.resolveStart("go-ask", "gemini")
	if err == nil || !strings.Contains(err.Error(), "unknown agent") || !strings.Contains(err.Error(), "claude, codex, pi") {
		t.Fatalf("got %v", err)
	}
}

func TestResolveStartDir(t *testing.T) {
	c := resolveConfig(t, "")
	l, err := c.resolveStart("", "")
	if err != nil {
		t.Fatal(err)
	}
	if l.Dir != c.DefaultDir || l.Project != "" {
		t.Errorf("got %+v", l)
	}

	missing := filepath.Join(t.TempDir(), "gone")
	c.Projects[0].Dir = missing
	if _, err := c.resolveStart("go-ask", ""); err == nil || !strings.Contains(err.Error(), missing) {
		t.Errorf("missing dir: got %v", err)
	}

	file := filepath.Join(t.TempDir(), "file")
	if err := os.WriteFile(file, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	c.Projects[0].Dir = file
	if _, err := c.resolveStart("go-ask", ""); err == nil || !strings.Contains(err.Error(), "not a directory") || !strings.Contains(err.Error(), file) {
		t.Errorf("file dir: got %v", err)
	}
}

func TestResolvePromptAndTools(t *testing.T) {
	tests := []struct {
		name      string
		extra     string // top-level keys
		projExtra string // keys appended to project go-ask
		project   string
		prompt    string
		tools     []string
	}{
		{"top-level prompt", "prompt: P\n", "", "go-ask", "P", []string{"AskUserQuestion"}},
		{"project prompt", "prompt: P\n", "    prompt: Q\n", "go-ask", "Q", []string{"AskUserQuestion"}},
		{"project empty prompt", "prompt: P\n", "    prompt: \"\"\n", "go-ask", "", []string{"AskUserQuestion"}},
		{"no project", "prompt: P\n", "    prompt: Q\n", "", "P", []string{"AskUserQuestion"}},
		{"no prompt", "", "", "go-ask", "", []string{"AskUserQuestion"}},
		{"tools empty", "disallowed_tools: []\n", "", "go-ask", "", []string{}},
		{"tools two", "disallowed_tools: [AskUserQuestion, ExitPlanMode]\n", "", "go-ask", "", []string{"AskUserQuestion", "ExitPlanMode"}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			root := t.TempDir()
			c := mustLoadConfig(t, "default_dir: "+root+"\ndefault_agent: claude\nagents:\n  claude: claude\n"+tt.extra+
				"projects:\n  - name: go-ask\n    dir: "+root+"\n"+tt.projExtra)
			l, err := c.resolveStart(tt.project, "")
			if err != nil {
				t.Fatal(err)
			}
			if l.Prompt != tt.prompt {
				t.Errorf("Prompt = %q, want %q", l.Prompt, tt.prompt)
			}
			if len(l.DisallowedTools) != len(tt.tools) || (len(tt.tools) > 0 && !reflect.DeepEqual(l.DisallowedTools, tt.tools)) {
				t.Errorf("DisallowedTools = %v, want %v", l.DisallowedTools, tt.tools)
			}
		})
	}
}

func TestWorkspace(t *testing.T) {
	dir := t.TempDir()
	cfg := "default_dir: " + dir + "\ndefault_agent: claude\nagents: {claude: claude}\nprojects:\n" +
		"  - {name: a, dir: " + dir + "}\n  - {name: b, dir: " + dir + ", workspace: kobo}\n  - {name: c, dir: " + dir + ", workspace: \"  \"}\n"
	c := mustLoadConfig(t, cfg)
	if c.DefaultWorkspace != "go-ask" {
		t.Errorf("DefaultWorkspace = %q, want go-ask", c.DefaultWorkspace)
	}
	for i, want := range []string{"go-ask", "kobo", "go-ask"} {
		if c.Projects[i].Workspace != want {
			t.Errorf("project %s workspace = %q, want %q", c.Projects[i].Name, c.Projects[i].Workspace, want)
		}
	}
	for _, tc := range []struct{ project, want string }{{"", "go-ask"}, {"a", "go-ask"}, {"B", "kobo"}} {
		l, err := c.resolveStart(tc.project, "")
		if err != nil {
			t.Fatal(err)
		}
		if l.Workspace != tc.want {
			t.Errorf("resolveStart(%q).Workspace = %q, want %q", tc.project, l.Workspace, tc.want)
		}
	}

	c = mustLoadConfig(t, "default_workspace: \" main \"\n"+cfg)
	if c.DefaultWorkspace != "main" || c.Projects[0].Workspace != "main" || c.Projects[1].Workspace != "kobo" {
		t.Errorf("with default_workspace: %q %q %q", c.DefaultWorkspace, c.Projects[0].Workspace, c.Projects[1].Workspace)
	}
}
