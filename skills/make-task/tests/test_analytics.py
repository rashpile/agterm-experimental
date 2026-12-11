"""The analytics page (assets/analytics.html), run in node with the index page's stub DOM, and what mt puts
beside it in the state root."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, init_run
from test_index import NODE_HARNESS

PAGE = Path(__file__).resolve().parent.parent / "assets" / "analytics.html"


def run_page(tmp_path: Path, data: dict[str, Any] | None, **opts: Any) -> dict[str, Any]:
    """Run the page's script, then analytics.js for `data` (None: the script never loads)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    m = re.search(r"<script>(.*?)</script>", PAGE.read_text(), re.DOTALL)
    assert m
    harness, script, inp = tmp_path / "harness.js", tmp_path / "page.js", tmp_path / "input.js"
    harness.write_text(NODE_HARNESS)
    script.write_text(m.group(1))
    inp.write_text(MT.analytics_js(data) if data is not None else "")
    r = subprocess.run(
        [node, str(harness), str(script), str(inp), json.dumps(opts)], capture_output=True, text=True, check=False
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def metrics(i: int, **over: Any) -> dict[str, Any]:
    m = {
        "id": f"run-{i}",
        "title": f"Task {i}",
        "repo": "alpha" if i % 2 else "beta",
        "started": 1_800_000_000 + i * 86_400,
        "complete": True,
        "final_status": "clean",
        "wall": 600 + i,
        "waiting": 0,
        "skill": {"rev": "a" * 40},
        "model": "claude-opus-5-5" if i < 4 else "claude-fable-5-2",
        "effort": "high",
        "tokens": {"session": 1_000_000 * (i + 1), "orchestrator": 400_000 * (i + 1)},
        "cost": {"session": 4.0 * (i + 1), "unpriced": ["m-x"] if i == 0 else []},
        "phases": [{"name": "Execute", "orchestrator": 1000, "subagents": 2000, "wall": 300, "context_in": 200_000}],
        "agents": [
            {
                "name": "Execute task N",
                "count": 2,
                "tokens": 2000,
                "turns": 10,
                "tools": 12,
                "time": 60,
                "model": "claude-opus-5-5",
                "effort": "high",
                "mix": {"search": 4, "edit": 6},
                "cold": {"n": 2, "tokens": 800, "turns": 6},
            }
        ],
        "changes": {"added": 90, "deleted": 10, "rework": {"added": 5, "deleted": 0}},
        "review": {"rounds": [{"critical": 0, "major": 1, "minor": 2, "tokens": None, "tokens_raw": 1_000_000}]},
    }
    return {**m, **over}


def test_page_loads_analytics_js_once_and_draws_the_runs(tmp_path: Path) -> None:
    runs = {f"run-{i}": metrics(i) for i in range(6)}
    skill = {"a" * 40: {"t": 1_800_000_000 + 2 * 86_400 + 5, "subject": "feat: a change"}}
    out = run_page(tmp_path, {"schema": 1, "runs": runs, "skill": skill})
    html = out["html"]
    assert len(out["appended"]) == 1 and out["appended"][0].startswith("analytics.js?"), "loaded once, never polled"
    assert "<h1>make-task analytics</h1>" in html and 'href="index.html"' in html
    assert "All projects (6)" in html and '<option value="alpha">alpha (3)</option>' in html
    assert html.count('class="dot"') == 12, "a dot a run in the timeline and in the scatter"
    assert 'data-href="run-3/dashboard.html#all-runs"' in html
    assert "skill aaaaaaa" in html and "feat: a change" in html, "the skill commit is marked and named"
    # a round without tokens by kind has no ratio to count at here (no round has them), and the page says so
    assert "Cost: $4.0" in html and "In 6 runs a review round's archive is gone" in html
    assert '<option value="claude-opus-5-5">opus-5-5 (4)</option>' in html and "fable-5-2 · high" in html
    assert "before the first edit" in html and re.search(r"n=\d+ · 3 turns", html), "the task agents' cold start"
    assert "Orchestrator prompt at entry" in html and "200k" in html
    assert "No price for m-x" in html
    assert "Execute task N" in html and '<th data-sort="projects:runs">Runs ↓</th>' in html


def test_page_escapes_every_string(tmp_path: Path) -> None:
    evil = '<img src=x onerror="x">'
    runs = {
        f"r{i}": metrics(i, title=evil, repo=evil, agents=[{"name": evil, "count": 1, "tokens": 5}]) for i in range(3)
    }
    html = run_page(tmp_path, {"runs": runs, "skill": {"a" * 40: {"t": 1_800_000_000 + 9, "subject": evil}}})["html"]
    assert "<img" not in html and "&lt;img" in html


def test_page_without_numbers_says_how_to_get_them(tmp_path: Path) -> None:
    assert "No run has numbers yet" in run_page(tmp_path, {"schema": 1, "runs": {}})["html"]
    out = run_page(tmp_path, None)
    assert "Loading analytics…" in PAGE.read_text() and out["html"] == "", "nothing is drawn until the data loads"
    old = {"r": {"id": "r", "started": 1_800_000_000, "tokens": {}}}  # a metrics.json with almost nothing in it
    assert "make-task analytics" in run_page(tmp_path, {"runs": old})["html"]


def test_page_theme_toggle_only_in_a_browser(tmp_path: Path) -> None:
    data = {"runs": {"r": metrics(1)}}
    theme = str(PAGE.parent / "theme.js")
    assert "data-theme-cycle" in run_page(tmp_path, data, theme=theme)["html"]
    assert "data-theme-cycle" not in run_page(tmp_path, data, theme=theme, agterm=True)["html"]
    assert "data-theme-cycle" not in run_page(tmp_path, data)["html"]


def test_init_puts_the_page_into_the_state_root_and_the_index_links_it(mt: Any, git_repo: Path, isolate: Any) -> None:
    init_run(mt, git_repo)
    assert (isolate.state_home / "analytics.html").read_bytes() == PAGE.read_bytes()
    assert 'href="analytics.html"' in (PAGE.parent / "index.html").read_text()


def test_analytics_names_the_skill_commits_the_runs_used() -> None:
    head = MT.git("rev-parse", "HEAD", cwd=MT.skill_dir())
    commits = MT.skill_commits({"a": {"skill": {"rev": head}}, "b": {"skill": None}, "c": {}})
    assert set(commits) == {head} and commits[head]["t"] > 0 and commits[head]["subject"]
    assert MT.skill_commits({"a": {"skill": {"rev": "--output=/tmp/x"}}}) == {}, "only commit ids reach git"
