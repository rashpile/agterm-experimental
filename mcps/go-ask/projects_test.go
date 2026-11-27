package main

import (
	"context"
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const projectsYAML = `default_dir: ~/repos
default_agent: claude
agents:
  codex: codex
  claude: claude
projects:
  - name: go-ask
    dir: ~/repos/go-ask
  - name: pk
    dir: /srv/pk
    agent: codex
    workspace: pk-ws
`

func TestProjects(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	s := &server{configPath: writeConfig(t, projectsYAML)}
	_, out, err := s.projects(context.Background(), nil, struct{}{})
	if err != nil {
		t.Fatal(err)
	}
	want := []Project{
		{Name: "go-ask", Dir: filepath.Join(home, "repos/go-ask"), Agent: "claude", Workspace: "go-ask"},
		{Name: "pk", Dir: "/srv/pk", Agent: "codex", Workspace: "pk-ws"},
	}
	if !reflect.DeepEqual(out.Projects, want) {
		t.Errorf("projects = %+v, want %+v", out.Projects, want)
	}
	if out.DefaultDir != filepath.Join(home, "repos") || out.DefaultAgent != "claude" || out.DefaultWorkspace != "go-ask" {
		t.Errorf("defaults = %q %q", out.DefaultDir, out.DefaultAgent)
	}
	if !reflect.DeepEqual(out.Agents, []string{"claude", "codex"}) {
		t.Errorf("agents = %v", out.Agents)
	}

	s.configPath = writeConfig(t, "default_dir: /tmp\ndefault_agent: claude\nagents: {claude: claude}\n")
	_, out, err = s.projects(context.Background(), nil, struct{}{})
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(out)
	if !strings.Contains(string(raw), `"projects":[]`) {
		t.Errorf("empty projects encode as %s, want []", raw)
	}
}

func TestProjectsReadsEveryCall(t *testing.T) {
	path := writeConfig(t, projectsYAML)
	s := &server{configPath: path}
	if _, _, err := s.projects(context.Background(), nil, struct{}{}); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("projects: [\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	_, _, err := s.projects(context.Background(), nil, struct{}{})
	if err == nil || !strings.Contains(err.Error(), path) || !strings.Contains(err.Error(), "line") {
		t.Fatalf("invalid YAML: err = %v, want the path and the line", err)
	}
	fixed := "default_dir: /tmp\ndefault_agent: claude\nagents: {claude: claude}\nprojects:\n  - {name: fresh, dir: /tmp/fresh}\n"
	if err := os.WriteFile(path, []byte(fixed), 0o600); err != nil {
		t.Fatal(err)
	}
	_, out, err := s.projects(context.Background(), nil, struct{}{})
	if err != nil {
		t.Fatal(err)
	}
	if len(out.Projects) != 1 || out.Projects[0].Name != "fresh" {
		t.Errorf("after the fix: %+v", out.Projects)
	}
}

func TestHTTPProjects(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	ts := httptest.NewServer(httpHandler(fakeAgtermctl(t), "", t.TempDir(), writeConfig(t, projectsYAML), recapDeps{}))
	t.Cleanup(ts.Close)
	cs := connect(t, ts.URL+"/mcp", nil)
	var out projectsOut
	callTool(t, cs, "projects", map[string]any{}, &out)
	var names []string
	for _, p := range out.Projects {
		names = append(names, p.Name)
	}
	if !reflect.DeepEqual(names, []string{"go-ask", "pk"}) {
		t.Errorf("project names over HTTP = %v", names)
	}
}
