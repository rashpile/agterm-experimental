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


def log_run(tmp_path: Path, run: Path, state: dict[str, Any], records: list[dict[str, Any]]) -> Path:
    """A main session log in the run's project dir; its first record names the run."""
    session = tmp_path / "claude-projects" / re.sub(r"[^A-Za-z0-9]", "-", state["start_cwd"]) / f"{run.name}.jsonl"
    named = {
        "type": "user",
        "timestamp": at(state["started"]),
        "isMeta": True,
        "cwd": str(run),
    }
    write_jsonl(session, [named, *records])
    return session


def test_stats_and_done_write_the_run_metrics_and_its_analytics_entry(
    mt: Callable[..., Any], git_repo: Path, tmp_path: Path
) -> None:
    run = init_run(mt, git_repo)
    assert mt("--run", str(run), "head", "review_base", cwd=git_repo).code == 0
    (git_repo / "src" / "a.txt").write_text("a\nb\n")
    commit(git_repo, "change a")
    state = MT.load(run)
    assert state["skill"]["source"] == "init" and len(state["skill"]["rev"]) == 40
    assert set(state["companions"]) == {"brainstorm", "planning", "revmux"}
    t0 = state["started"]
    usage = {"input_tokens": 1000, "output_tokens": 100}
    # the run is live: its messages are at its start, before `stats` looks at the clock
    main = {
        **assistant("a1", t0 + 0.01, usage),
        "message": {"id": "a1", "usage": usage, "model": "m-1", "content": []},
    }
    session = log_run(tmp_path, run, state, [main])
    sub = session.with_suffix("") / "subagents"
    write_jsonl(
        sub / "agent-x.jsonl",
        [assistant("s1", t0 + 0.01, {"output_tokens": 200}, {"command": "ls"})],
    )
    (sub / "agent-x.meta.json").write_text(json.dumps({"description": "Execute task 1"}))

    assert mt("--run", str(run), "stats").code == 0
    m = json.loads((run / "metrics.json").read_text())
    assert m["schema"] == MT.METRICS_SCHEMA and m["id"] == run.name and m["repo"] == git_repo.name
    assert m["skill"] == state["skill"] and m["complete"] is False and m["final_status"] is None
    assert m["tokens"]["session"] == 2500 and m["tokens"]["orchestrator"] == 1500 and m["tokens"]["subagents"] == 1000
    assert m["tokens"]["all"] == 2500 and m["tokens"]["raw"]["output"] == 300
    assert m["models"] == {"m-1": 1500, "unknown": 1000}
    agent = m["agents"][0]
    assert (agent["name"], agent["count"], agent["tokens"], agent["turns"], agent["tools"]) == ("Execute task N", 1, 1000, 1, 1)
    assert agent["mix"] == {"search": 1} and agent["cold"] == {"n": 0, "tokens": 0, "turns": 0}, "it edited nothing"
    assert m["cost"] == {"session": 0, "review": 0, "all": 0, "unpriced": ["m-1", "unknown"]}
    assert m["turns"] == 2 and m["tool_uses"] == 1
    assert {k: m["changes"][k] for k in ("files", "added", "deleted", "commits")} == {
        "files": 1,
        "added": 1,
        "deleted": 0,
        "commits": 1,
    }
    root = run.parent
    js = (root / "analytics.js").read_text()
    assert (
        js.startswith("window.mtAnalytics(")
        and json.loads((root / "analytics.json").read_text())["runs"][run.name] == m
    )

    assert mt("--run", str(run), "done", "--status", "stopped").code == 0
    after = json.loads((run / "metrics.json").read_text())
    assert after["final_status"] == "stopped" and after["complete"] is True and after["tokens"]["session"] == 2500
    assert json.loads((root / "analytics.json").read_text())["runs"][run.name]["final_status"] == "stopped"


def test_round_usage_weighs_the_reviewers_and_estimates_the_stages(
    tmp_path: Path,
) -> None:
    rd = tmp_path / "01-initial"
    (rd / "agents").mkdir(parents=True)
    manifest = {
        "profile": "claude-only",
        "tokens": 3000,
        "agents": [
            {
                "name": "bugs",
                "executor": "claude",
                "actual_model": "opus-x",
                "effort": "high",
                "tokens": 2000,
                "raised": 3,
            },
            {
                "name": "other",
                "executor": "codex",
                "requested_model": "gpt",
                "tokens": 500,
                "raised": 0,
            },
        ],
        "stages": [{"name": "find", "duration_ms": 1500}],
    }
    (rd / "manifest.json").write_text(json.dumps(manifest))
    result = {
        "type": "result",
        "usage": {
            "input_tokens": 100,
            "cache_read_input_tokens": 1800,
            "output_tokens": 100,
        },
    }
    write_jsonl(
        rd / "agents" / "bugs.jsonl",
        [{"type": "stream_event", "text": '"result"'}, result],
    )
    (rd / "agents" / "other.jsonl").write_text("not json\n")

    u = MT.round_usage({"round_dir": str(rd)})
    assert u["tokens_raw"] == 3000 and u["profile"] == "claude-only"
    assert [a["tokens"] for a in u["agents"]] == [780, None], "100 + 1800*0.1 + 100*5: opus-x has no price"
    assert u["estimated_raw"] == 1000 and u["tokens"] == 780 + 390, "the other 1000 raw at 780/2000"
    assert u["cost"] == 0 and u["v"] == MT.METRICS_SCHEMA
    manifest["agents"][0]["actual_model"] = "claude-opus-5-5"
    (rd / "manifest.json").write_text(json.dumps(manifest))
    priced = MT.round_usage({"round_dir": str(rd)})
    assert priced["agents"][0]["tokens"] == 100 + 90 + 500, "cache read 0.05 on Opus 5.5"
    assert priced["tokens"] == 1035 and priced["cost"] == round(690 * 1.5 * 4 / 1e6, 4)
    assert u["agents"][0]["model"] == "opus-x" and u["stages"][0] == {
        "name": "find",
        "duration": 1.5,
        "executor": None,
        "model": None,
        "effort": None,
    }

    # the archive is gone: only the report's raw count is left
    report = tmp_path / "round-1.json"
    report.write_text(json.dumps({"findings": [], "stats": {"tokens": 700, "stages": []}}))
    gone = MT.round_usage({"round_dir": str(tmp_path / "nowhere"), "report": str(report)})
    assert gone["tokens_raw"] == 700 and gone["tokens"] is None and gone["agents"] == []


def test_analytics_fills_the_runs_without_metrics_and_keeps_those_whose_logs_are_gone(
    mt: Callable[..., Any], git_repo: Path, tmp_path: Path
) -> None:
    first = init_run(mt, git_repo, "First")
    second = init_run(mt, git_repo, "Second")
    logs = {}
    for run in (first, second):
        state = MT.load(run)
        state["phases"][0].update(started=state["started"], finished=state["started"] + 30)
        state.pop("skill")  # a run from before init recorded it
        MT.save(run, state)
        logs[run] = log_run(
            tmp_path,
            run,
            state,
            [assistant(run.name, state["started"] + 5, {"input_tokens": 700})],
        )

    r = mt("analytics")
    assert r.code == 0, r.err
    out = json.loads(r.out)
    assert (out["runs"], out["written"], out["kept"], out["without_logs"]) == (
        2,
        2,
        0,
        0,
    )
    m = json.loads((first / "metrics.json").read_text())
    assert m["tokens"]["session"] == 700, "each run counts its own log, not the other run's"
    assert m["wall"] == 30 and m["complete"] is False, "an unfinished run ends at the last time its state records"
    assert m["skill"] is None or m["skill"]["source"] == "date"
    assert set(json.loads((first.parent / "analytics.json").read_text())["runs"]) == {
        first.name,
        second.name,
    }

    assert json.loads(mt("analytics").out)["written"] == 0, "current files are left alone"
    logs[first].unlink()
    out = json.loads(mt("analytics", "--recompute").out)
    assert (out["written"], out["kept"]) == (1, 1)
    assert json.loads((first / "metrics.json").read_text())["tokens"]["session"] == 700


def test_tokens_are_weighed_and_priced_by_the_model() -> None:
    usage = {"input": 1000, "write_5m": 0, "write_1h": 0, "read": 100_000, "output": 100}
    assert MT.weighed(usage) == 1000 + 10_000 + 500, "an unknown model: cache read 0.1"
    assert MT.weighed(usage, "claude-opus-5-5") == 1000 + 5000 + 500, "cache read $0.20 of $4"
    assert MT.weighed(usage, "claude-fable-5-2") == 1000 + 2500 + 500, "cache read $0.20 of $8"
    assert MT.weighed(usage, "opus") == MT.weighed(usage, "claude-opus-5-5"), "revmux names the alias"
    assert MT.model_price("claude-opus-5-5-20260101") == MT.MODEL_PRICES["claude-opus-5-5"]
    assert MT.model_price("claude-opus-5") == MT.MODEL_PRICES["claude-opus-5"] and MT.model_price("gpt-9") is None
    assert MT.dollars(1_000_000, "claude-fable-5-2") == 8.0 and MT.dollars(5, "<synthetic>") is None


def test_a_bash_call_that_only_looks_counts_as_the_search_or_read_it_is() -> None:
    kind = MT.tool_kind
    assert (kind("Grep", {}), kind("Edit", {}), kind("Skill", {})) == ("search", "edit", "other")
    assert kind("Bash", {"command": "rg -n foo src"}) == "search" and kind("Bash", {"command": "cd a && ls"}) == "search"
    assert kind("Bash", {"command": "sed -n 1,20p f"}) == "read" and kind("Bash", {"command": "git diff HEAD"}) == "read"
    assert kind("Bash", {"command": "sed -i s/a/b/ f"}) == "bash" and kind("Bash", {"command": "npm test"}) == "bash"
    assert kind("Bash", None) == "bash"


def message(mid: str, t: float, tools: list[str], model: str = "claude-opus-5-5", **usage: int) -> dict[str, Any]:
    content = [{"type": "tool_use", "name": n, "input": {}} for n in tools]
    u = {**usage, "output_tokens_details": {"thinking_tokens": usage.get("output_tokens", 0) // 2}}
    body = {"id": mid, "model": model, "usage": u, "content": content}
    return {"type": "assistant", "timestamp": at(t), "effort": "high", "message": body}


def test_metrics_carry_model_effort_cost_tool_mix_and_the_cold_start(
    mt: Callable[..., Any], git_repo: Path, tmp_path: Path
) -> None:
    run = init_run(mt, git_repo)
    state = MT.load(run)
    t0 = state["started"]
    state["phases"][0].update(started=t0, finished=t0 + 50)
    state["finished"] = t0 + 100
    MT.save(run, state)
    session = log_run(
        tmp_path,
        run,
        state,
        [
            message("o1", t0 + 1, ["Agent"], input_tokens=1000, cache_read_input_tokens=20_000),
            message("o2", t0 + 2, [], input_tokens=1000, cache_read_input_tokens=60_000),
        ],
    )
    sub = session.with_suffix("") / "subagents"
    failed = {"type": "tool_result", "tool_use_id": "x", "is_error": True, "content": "no"}
    write_jsonl(
        sub / "agent-a.jsonl",
        [
            message("s1", t0 + 3, ["Grep", "Read"], input_tokens=100),
            {"type": "user", "timestamp": at(t0 + 4), "message": {"role": "user", "content": [failed]}},
            message("s2", t0 + 5, ["Read"], input_tokens=200),
            message("s3", t0 + 6, ["Edit", "Bash"], input_tokens=400, output_tokens=100),
            message("s4", t0 + 7, ["Grep"], input_tokens=50),
        ],
    )
    (sub / "agent-a.meta.json").write_text(json.dumps({"description": "Execute task 2"}))
    write_jsonl(sub / "agent-b.jsonl", [message("r1", t0 + 8, ["Read"], "claude-haiku-5-5", input_tokens=1000)])
    (sub / "agent-b.meta.json").write_text(json.dumps({"description": "Review plan"}))

    assert mt("--run", str(run), "stats").code == 0
    m = json.loads((run / "metrics.json").read_text())
    assert (m["model"], m["effort"]) == ("claude-opus-5-5", "high")
    orch = m["orchestrator"]
    assert orch["tokens"] == 2000 + 80_000 * 0.05 and orch["mix"] == {"agent": 1}
    first = next(p for p in m["phases"] if p["name"] == "Brainstorm")
    assert (first["context_in"], first["context_max"]) == (21_000, 61_000), "the orchestrator's prompt grows"
    task, review = m["agents"]
    assert (task["name"], task["model"], task["effort"]) == ("Execute task N", "claude-opus-5-5", "high")
    assert task["mix"] == {"bash": 1, "edit": 1, "read": 2, "search": 2} and task["errors"] == 1
    assert task["cold"] == {"n": 1, "tokens": 300, "turns": 2}, "two turns of looking around before the first edit"
    assert (task["thinking"], task["output"]) == (50, 100)
    assert review["model"] == "claude-haiku-5-5" and review["cold"]["n"] == 0, "a reviewer edits nothing"
    assert m["cost"]["unpriced"] == []
    opus_tokens = 6000 + (100 + 200 + 400 + 500 + 50)
    assert m["cost"]["session"] == round(opus_tokens * 4 / 1e6 + 1000 * 0.10 / 1e6, 4)
    assert m["models"] == {"claude-haiku-5-5": 1000, "claude-opus-5-5": opus_tokens}
