package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

// Config is the go-ask config file, ~/.config/goask/config.yaml. projects and start read it on
// every call, so an edit applies without restarting the daemon. The pointer fields tell a key
// that is absent from one set to "" or [].
type Config struct {
	DefaultDir   string `yaml:"default_dir"`
	DefaultAgent string `yaml:"default_agent"`
	// DefaultWorkspace is the agterm workspace for a project without its own; after loadConfig it
	// is defaultWorkspace when the key is absent or blank.
	DefaultWorkspace string            `yaml:"default_workspace"`
	Agents           map[string]string `yaml:"agents"`
	Prompt           string            `yaml:"prompt"`
	DisallowedTools  *[]string         `yaml:"disallowed_tools"`
	Projects         []Project         `yaml:"projects"`
}

// Project is one named folder start can open. After loadConfig, Dir is absolute, and Agent and
// Workspace are filled with the config's defaults when the project names none.
type Project struct {
	Name      string  `yaml:"name" json:"name"`
	Dir       string  `yaml:"dir" json:"dir"`
	Agent     string  `yaml:"agent,omitempty" json:"agent"`
	Workspace string  `yaml:"workspace,omitempty" json:"workspace" jsonschema:"the agterm workspace start opens the session in"`
	Prompt    *string `yaml:"prompt" json:"-"`
}

// launch is what start runs: the folder, the agent and its command as the config writes it,
// and the remote prompt and disallowed tools that apply to it.
type launch struct {
	Project, Dir, Agent, Command, Prompt, Workspace string
	DisallowedTools                                 []string
}

// defaultWorkspace is the agterm workspace start uses when neither the project nor
// default_workspace names one. agterm creates it on first use.
const defaultWorkspace = "go-ask"

// defaultDisallowedTools applies when the config has no disallowed_tools key.
var defaultDisallowedTools = []string{"AskUserQuestion"}

func defaultConfigPath(getenv func(string) string) string {
	return filepath.Join(getenv("HOME"), ".config", "goask", "config.yaml")
}

// loadConfig reads, parses and checks the config at path. Every error names the file. A
// project's folder is not checked for existence here: start checks the one it is about to use,
// so one stale entry does not break the rest.
func loadConfig(path string) (Config, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return Config{}, fmt.Errorf("go-ask config: %w", err)
	}
	var c Config
	if err := yaml.Unmarshal(data, &c); err != nil {
		return Config{}, fmt.Errorf("%s: %w", path, err)
	}
	if err := c.check(); err != nil {
		return Config{}, fmt.Errorf("%s: %w", path, err)
	}
	return c, nil
}

// check expands the dirs, validates the config and fills every project's Agent and Workspace.
func (c *Config) check() error {
	c.DefaultWorkspace = strings.TrimSpace(c.DefaultWorkspace)
	if c.DefaultWorkspace == "" {
		c.DefaultWorkspace = defaultWorkspace
	}
	if c.DefaultDir == "" {
		return errors.New("default_dir is not set")
	}
	dir, err := expandDir(c.DefaultDir)
	if err != nil {
		return fmt.Errorf("default_dir: %w", err)
	}
	c.DefaultDir = dir

	for _, name := range sortedKeys(c.Agents) {
		if strings.TrimSpace(c.Agents[name]) == "" {
			return fmt.Errorf("agent %q has an empty command", name)
		}
	}
	if c.DefaultAgent == "" {
		return errors.New("default_agent is not set")
	}
	if _, ok := c.Agents[c.DefaultAgent]; !ok {
		return fmt.Errorf("default_agent %q is not in agents (%s)", c.DefaultAgent, strings.Join(sortedKeys(c.Agents), ", "))
	}

	seen := map[string]string{} // lowercased trimmed name -> name as written
	for i := range c.Projects {
		p := &c.Projects[i]
		name := strings.TrimSpace(p.Name)
		if name == "" {
			return fmt.Errorf("project %d has no name", i+1)
		}
		key := strings.ToLower(name)
		if first, ok := seen[key]; ok {
			return fmt.Errorf("duplicate project %q (same as %q, names match ignoring case)", p.Name, first)
		}
		seen[key] = p.Name
		if p.Dir == "" {
			return fmt.Errorf("project %q has no dir", p.Name)
		}
		dir, err := expandDir(p.Dir)
		if err != nil {
			return fmt.Errorf("project %q dir: %w", p.Name, err)
		}
		p.Dir = dir
		if p.Workspace = strings.TrimSpace(p.Workspace); p.Workspace == "" {
			p.Workspace = c.DefaultWorkspace
		}
		if p.Agent == "" {
			p.Agent = c.DefaultAgent
		} else if _, ok := c.Agents[p.Agent]; !ok {
			return fmt.Errorf("project %q: agent %q is not in agents (%s)", p.Name, p.Agent, strings.Join(sortedKeys(c.Agents), ", "))
		}
	}
	return nil
}

// expandDir replaces a leading ~ or ~/ with the home directory and requires the result to be
// absolute.
func expandDir(d string) (string, error) {
	if d == "~" || strings.HasPrefix(d, "~/") {
		home, err := os.UserHomeDir()
		if err != nil {
			return "", err
		}
		d = filepath.Join(home, d[1:])
	}
	if !filepath.IsAbs(d) {
		return "", fmt.Errorf("%q is not an absolute path", d)
	}
	return filepath.Clean(d), nil
}

func sortedKeys(m map[string]string) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// resolveStart picks the folder, agent, workspace, prompt and disallowed tools for a start call. project
// matches a configured name after trimming spaces, ignoring case; "" means the default folder.
// agent matches an agent name exactly; "" falls back to the project's agent, then the default.
func (c Config) resolveStart(project, agent string) (launch, error) {
	l := launch{Dir: c.DefaultDir, Agent: c.DefaultAgent, Prompt: c.Prompt, Workspace: c.DefaultWorkspace}
	if want := strings.TrimSpace(project); want != "" {
		p, ok := c.findProject(want)
		if !ok {
			names := make([]string, len(c.Projects))
			for i, p := range c.Projects {
				names[i] = p.Name
			}
			sort.Strings(names)
			return launch{}, fmt.Errorf("unknown project %q; projects: %s", project, strings.Join(names, ", "))
		}
		l.Project, l.Dir, l.Agent, l.Workspace = p.Name, p.Dir, p.Agent, p.Workspace
		if p.Prompt != nil {
			l.Prompt = *p.Prompt
		}
	}
	if agent != "" {
		l.Agent = agent
	}
	cmd, ok := c.Agents[l.Agent]
	if !ok {
		return launch{}, fmt.Errorf("unknown agent %q; agents: %s", l.Agent, strings.Join(sortedKeys(c.Agents), ", "))
	}
	l.Command = cmd

	if c.DisallowedTools == nil {
		l.DisallowedTools = append([]string(nil), defaultDisallowedTools...)
	} else {
		l.DisallowedTools = append([]string{}, *c.DisallowedTools...)
	}

	fi, err := os.Stat(l.Dir)
	if err != nil {
		return launch{}, fmt.Errorf("folder %s: %w", l.Dir, err)
	}
	if !fi.IsDir() {
		return launch{}, fmt.Errorf("folder %s is not a directory", l.Dir)
	}
	return l, nil
}

func (c Config) findProject(name string) (Project, bool) {
	for _, p := range c.Projects {
		if strings.EqualFold(strings.TrimSpace(p.Name), name) {
			return p, true
		}
	}
	return Project{}, false
}
