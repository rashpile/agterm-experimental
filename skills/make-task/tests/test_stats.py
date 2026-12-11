"""mt stats: stats.md from the run's session logs, its state and git, with no model."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from conftest import MT, commit, init_run


def at(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def assistant(mid: str, t: float, usage: dict[str, int], tool: dict[str, Any] | None = None) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": "ok"}]
    if tool is not None:
        content.append({"type": "tool_use", "name": "Bash", "input": tool})
    return {"type": "assistant", "timestamp": at(t), "message": {"id": mid, "usage": usage, "content": content}}


def prompt(t: float) -> dict[str, Any]:
    return {"type": "user", "timestamp": at(t), "message": {"role": "user", "content": "go on"}}


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def test_stats_weighs_tokens_by_phase_and_agent_and_counts_the_wait(
    mt: Callable[..., Any], git_repo: Path, tmp_path: Path
) -> None:
    run = init_run(mt, git_repo)
    assert mt("--run", str(run), "head", "review_base", cwd=git_repo).code == 0
    (git_repo / "src" / "a.txt").write_text("a\nb\n")
    commit(git_repo, "change a")
    state = MT.load(run)
    t0 = state["started"]
    for p in state["phases"]:
        p.update(started=None, finished=None)
    state["phases"][0].update(started=t0 + 1, finished=t0 + 100)  # brainstorm
    state["phases"][2].update(started=t0 + 100, finished=t0 + 200)  # exec
    state["phases"] = [state["phases"][0], state["phases"][2]]
    state["finished"] = t0 + 300
    MT.save(run, state)

    # the main log names the run (every mt call does); its first message is in brainstorm, the person answers
    # 50 s after it, and the last is in exec; the session's earlier work is outside the run
    session = tmp_path / "claude-projects" / re.sub(r"[^A-Za-z0-9]", "-", state["start_cwd"]) / "s1.jsonl"
    write_jsonl(
        session,
        [
            assistant("old", t0 - 500, {"input_tokens": 999_999}),
            assistant("a1", t0 + 10, {"input_tokens": 2000, "output_tokens": 200}, {"command": f"mt --run {run}"}),
            prompt(t0 + 60),
            assistant("a2", t0 + 150, {"cache_read_input_tokens": 10_000}),
        ],
    )
    sub = session.with_suffix("") / "subagents"
    write_jsonl(
        sub / "agent-x.jsonl",
        [assistant("s1", t0 + 120, {"output_tokens": 600}), assistant("s2", t0 + 130, {"output_tokens": 400})],
    )
    (sub / "agent-x.meta.json").write_text(json.dumps({"description": "Execute task 3"}))

    r = mt("--run", str(run), "stats")
    assert r.code == 0, r.err
    summary = json.loads(r.out)
    assert summary["waiting"] == "50s" and summary["agents"] == 1 and summary["logs"] == 1
    assert summary["tokens"] == "9k", "2000 + 200*5 + 10000*0.1 + 1000*5"
    text = (run / "stats.md").read_text()
    assert "| Brainstorm | 1m39s | 3k | 0 | 33% |" in text
    assert "| Execute | 1m40s | 1k | 5k | 67% |" in text
    assert "| Execute task N | 1 | 5k | 10s |" in text
    assert "1 file changed, 1 insertion(+)" in text and "commits: 1" in text
    art = next(a for a in MT.load(run)["artifacts"] if a["id"] == "stats")
    assert art["source"] == str(run / "stats.md"), "the Stats view shows it"


def test_stats_without_a_session_log_still_reports_the_run(mt: Callable[..., Any], git_repo: Path) -> None:
    run = init_run(mt, git_repo)
    r = mt("--run", str(run), "stats")
    assert r.code == 0, r.err
    assert json.loads(r.out)["logs"] == 0
    assert "No session log of this run was found" in (run / "stats.md").read_text()
