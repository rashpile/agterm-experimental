package main

import (
	"context"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type projectsOut struct {
	Projects     []Project `json:"projects"`
	DefaultDir   string    `json:"default_dir"`
	DefaultAgent string    `json:"default_agent"`
	Agents       []string  `json:"agents" jsonschema:"the agent names start accepts, sorted"`
}

// projects lists the config's projects. It reads the config on every call, so an edit applies
// without restarting the daemon.
func (s *server) projects(ctx context.Context, _ *mcp.CallToolRequest, _ struct{}) (*mcp.CallToolResult, projectsOut, error) {
	c, err := loadConfig(s.configPath)
	if err != nil {
		return nil, projectsOut{}, err
	}
	out := projectsOut{
		Projects:     append([]Project{}, c.Projects...),
		DefaultDir:   c.DefaultDir,
		DefaultAgent: c.DefaultAgent,
		Agents:       sortedKeys(c.Agents),
	}
	return nil, out, nil
}
