"""agterm wiring: the dashboard at init, sidebar status re-assertion, and the dashboard page itself.

Everything here goes through the fake agtermctl from conftest; no test touches the live terminal.
"""

from __future__ import annotations

import calendar
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, TESTS, init, init_args

DASHBOARD = TESTS.parent / "assets" / "dashboard.html"
SID = "S-1111"
PANE_ID = "P-left"


def tree(
    split: bool = False, has_split: bool = False, own_kind: str = "left", pages: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    session: dict[str, Any] = {
        "id": SID,
        "name": "agent",
        "split": split,
        "surfaces": [{"id": f"surface:{SID}:{own_kind}", "kind": own_kind, "paneID": PANE_ID}],
    }
    if pages:
        session["htmlOverlays"] = pages
    if has_split:
        session["hasSplit"] = True
        other = "right" if own_kind == "left" else "left"
        session["surfaces"].append({"id": f"surface:{SID}:{other}", "kind": other, "paneID": "P-other"})
    other_session = {"id": "S-other", "name": "other", "split": False, "surfaces": []}
    return {
        "ok": True,
        "result": {"tree": {"workspaces": [{"id": "W-1", "sessions": [other_session, session]}]}},
    }


@pytest.fixture
def in_agterm(monkeypatch, isolate):
    monkeypatch.setenv("AGTERM_ENABLED", "1")
    monkeypatch.setenv("AGTERM_SESSION_ID", SID)
    monkeypatch.setenv("AGTERM_PANE_ID", PANE_ID)

    def replies(**kw: Any) -> None:
        data = {"tree": {"stdout": json.dumps(tree(**kw))}}
        isolate.agterm_replies.write_text(json.dumps(data))

    replies()
    return replies


def overlay_argv(run: Path, pane: str = "right") -> list[str]:
    return [
        "session", "overlay", "open", "--html", str(run / "dashboard.html"), "--cwd", str(run),
        "--js", "--chromeless", "--pane", pane, "--target", SID,
    ]  # fmt: skip


# ---------------------------------------------------------------- init


def test_init_splits_opens_dashboard_and_refocuses(mt, git_repo, isolate, in_agterm, run_state):
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    assert isolate.agterm_calls() == [
        ["tree", "--json"],
        ["session", "split", "on", "--target", SID, "--axis", "vertical"],
        overlay_argv(run),
        ["session", "focus", "left", "--target", SID],
    ]
    assert info["agterm"] is True and info["created_split"] is True and info["dashboard_pane"] == "right"
    st = run_state(run)
    assert st["agterm"] is True and st["created_split"] is True
    assert st["agterm_session"] == SID
    assert (run / "dashboard.html").read_bytes() == DASHBOARD.read_bytes()
    assert (isolate.state_home / f"current-{SID}").read_text().strip() == str(run)
    assert info["warnings"] == []


def test_init_no_split_when_one_is_shown(mt, git_repo, isolate, in_agterm, run_state):
    in_agterm(split=True, has_split=True)
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    assert isolate.agterm_calls() == [["tree", "--json"], overlay_argv(run)]
    assert info["agterm"] is True and info["created_split"] is False


def test_init_shows_hidden_split_without_claiming_it(mt, git_repo, isolate, in_agterm, run_state):
    in_agterm(split=False, has_split=True)
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    calls = isolate.agterm_calls()
    assert calls[1] == ["session", "split", "on", "--target", SID]  # no --axis: keep the user's axis
    assert calls[2] == overlay_argv(run)
    assert info["created_split"] is False, "Close must not destroy a split the user made"


def test_init_dashboard_over_left_when_agent_runs_in_right_pane(mt, git_repo, isolate, in_agterm):
    in_agterm(split=True, has_split=True, own_kind="right")
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    assert isolate.agterm_calls()[-1] == overlay_argv(run, pane="left")
    assert info["dashboard_pane"] == "left"


def earlier_run(mt, git_repo, isolate, in_agterm) -> Path:
    """A finished first run whose dashboard mt opened over the right pane in a split it made; the log is reset."""
    run = Path(init(mt, git_repo, title="First run")["state_dir"])
    assert mt("done", "--status", "stopped", cwd=git_repo).code == 0
    isolate.agterm_log.unlink()
    return run


def page(run: Path, pane: str = "right") -> dict[str, Any]:
    return {"id": "PAGE-1", "file": str(run / "dashboard.html"), "pane": pane, "state": "loaded"}


def test_init_replaces_an_earlier_runs_dashboard(mt, git_repo, isolate, in_agterm, run_state):
    first = earlier_run(mt, git_repo, isolate, in_agterm)
    in_agterm(split=True, has_split=True, pages=[page(first)])
    info = init(mt, git_repo, title="Second run")
    run = Path(info["state_dir"])
    assert isolate.agterm_calls() == [
        ["tree", "--json"],
        ["session", "overlay", "close", "--pane", "right", "--target", SID],
        overlay_argv(run),
    ]
    assert info["agterm"] is True and info["warnings"] == []
    assert info["created_split"] is True, "the first run made the split: the new Close takes it down"
    assert any(e["text"] == f"Replaced the dashboard of run {first.name}" for e in run_state(run)["events"])


def test_init_replaces_an_expanded_earlier_dashboard(mt, git_repo, isolate, in_agterm):
    """Expand hides the split: the new run shows it again without claiming it a second time."""
    first = earlier_run(mt, git_repo, isolate, in_agterm)
    in_agterm(split=False, has_split=True, pages=[page(first)])
    info = init(mt, git_repo, title="Second run")
    run = Path(info["state_dir"])
    assert isolate.agterm_calls() == [
        ["tree", "--json"],
        ["session", "overlay", "close", "--pane", "right", "--target", SID],
        ["session", "split", "on", "--target", SID],
        overlay_argv(run),
        ["session", "focus", "left", "--target", SID],
    ]
    assert info["created_split"] is True


def test_init_keeps_an_earlier_dashboard_of_a_user_split(mt, git_repo, isolate, in_agterm, run_state):
    first = earlier_run(mt, git_repo, isolate, in_agterm)
    old = run_state(first)
    old["created_split"] = False
    (first / "state.json").write_text(json.dumps(old))
    in_agterm(split=True, has_split=True, pages=[page(first)])
    info = init(mt, git_repo, title="Second run")
    assert ["session", "overlay", "close", "--pane", "right", "--target", SID] in isolate.agterm_calls()
    assert info["created_split"] is False, "Close must not destroy a split the user made"


@pytest.mark.parametrize("case", ["other-file", "other-session", "other-pane", "outside-state-root", "no-state"])
def test_init_leaves_a_page_that_is_not_an_earlier_dashboard(mt, git_repo, isolate, in_agterm, run_state, case):
    first = earlier_run(mt, git_repo, isolate, in_agterm)
    pages = [page(first)]
    if case == "other-file":
        pages[0]["file"] = str(first / "viewer-plan.html")
    elif case == "other-session":
        old = run_state(first)
        old["agterm_session"] = "S-other"
        (first / "state.json").write_text(json.dumps(old))
    elif case == "other-pane":
        pages = [page(first, pane="left")]
    elif case == "outside-state-root":
        elsewhere = isolate.tmp / "elsewhere" / first.name
        shutil.copytree(first, elsewhere)
        pages = [page(elsewhere)]
    else:
        (first / "state.json").unlink()
    in_agterm(split=True, has_split=True, pages=pages)
    info = init(mt, git_repo, title="Second run")
    assert isolate.agterm_calls() == [["tree", "--json"], overlay_argv(Path(info["state_dir"]))]


def test_init_failing_close_of_an_earlier_dashboard_sets_agterm_false(mt, git_repo, isolate, in_agterm, monkeypatch):
    first = earlier_run(mt, git_repo, isolate, in_agterm)
    in_agterm(split=True, has_split=True, pages=[page(first)])
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session overlay close")
    info = init(mt, git_repo, title="Second run")
    assert info["agterm"] is False
    assert isolate.agterm_calls()[-1][:3] == ["session", "overlay", "close"], "nothing opens over the old page"
    assert any("overlay close failed" in w for w in info["warnings"])


def test_init_failing_agtermctl_sets_agterm_false(mt, git_repo, isolate, in_agterm, monkeypatch, run_state):
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "1")
    info = init(mt, git_repo)
    assert info["agterm"] is False and info["created_split"] is False
    assert isolate.agterm_calls() == [["tree", "--json"]], "stops at the first failing call"
    assert any("agtermctl tree failed" in w for w in info["warnings"])
    st = run_state(Path(info["state_dir"]))
    assert st["agterm"] is False
    assert any("No dashboard" in e["text"] for e in st["events"])


def test_init_failing_split_sets_agterm_false(mt, git_repo, isolate, in_agterm, monkeypatch):
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session split")
    info = init(mt, git_repo)
    assert info["agterm"] is False
    assert [c[:3] for c in isolate.agterm_calls()] == [["tree", "--json"], ["session", "split", "on"]]


def test_init_failing_overlay_closes_the_split_it_made(mt, git_repo, isolate, in_agterm, monkeypatch):
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session overlay open")
    info = init(mt, git_repo)
    assert info["agterm"] is False and info["created_split"] is False
    assert isolate.agterm_calls()[-1] == ["session", "split", "close", "--target", SID]
    assert any("overlay open failed" in w for w in info["warnings"])


def test_init_failing_overlay_keeps_a_shown_split(mt, git_repo, isolate, in_agterm, monkeypatch):
    in_agterm(split=True, has_split=True)
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session overlay open")
    info = init(mt, git_repo)
    assert info["agterm"] is False
    assert not any(c[:3] == ["session", "split", "close"] for c in isolate.agterm_calls())


@pytest.mark.parametrize(
    "reply",
    ["not json", json.dumps({"ok": True, "result": {"tree": {"workspaces": []}}})],
    ids=["garbage", "session-missing"],
)
def test_init_unusable_tree_sets_agterm_false(mt, git_repo, isolate, in_agterm, reply):
    isolate.agterm_replies.write_text(json.dumps({"tree": {"stdout": reply}}))
    info = init(mt, git_repo)
    assert info["agterm"] is False
    assert isolate.agterm_calls() == [["tree", "--json"]]


def test_init_focus_failure_only_warns(mt, git_repo, isolate, in_agterm, monkeypatch):
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session focus")
    r = mt(*init_args("Dash test"), cwd=git_repo)
    assert r.code == 0
    assert json.loads(r.out)["agterm"] is True
    assert "session focus" in r.err


def test_init_agtermctl_timeout_sets_agterm_false(mt, git_repo, isolate, in_agterm, monkeypatch):
    monkeypatch.setattr(MT, "AGTERM_TIMEOUT", 0.2)
    monkeypatch.setenv("FAKE_AGTERMCTL_SLEEP", "2")
    info = init(mt, git_repo)
    assert info["agterm"] is False
    assert any("timed out" in w for w in info["warnings"])


def test_init_agtermctl_missing_sets_agterm_false(mt, git_repo, isolate, in_agterm, monkeypatch):
    which = MT.shutil.which
    monkeypatch.setattr(
        MT.shutil, "which", lambda name, *a, **kw: None if name == "agtermctl" else which(name, *a, **kw)
    )
    info = init(mt, git_repo)
    assert info["agterm"] is False
    assert any("not on PATH" in w for w in info["warnings"])


@pytest.mark.parametrize("env", [{}, {"AGTERM_SESSION_ID": SID}, {"AGTERM_ENABLED": "1"}])
def test_nothing_called_outside_agterm(mt, git_repo, isolate, monkeypatch, env, run_state):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    for args in (("phase", "brainstorm"), ("activity", "x"), ("fail", "boom"), ("phase", "plan")):
        assert mt(*args).code == 0
    assert isolate.agterm_calls() == []
    assert info["agterm"] is False
    assert (run / "dashboard.html").is_file(), "the page is copied for a manual look even outside agterm"


# ---------------------------------------------------------------- status re-assertion


def status_calls(isolate) -> list[list[str]]:
    return [c for c in isolate.agterm_calls() if c[:2] == ["session", "status"]]


def test_phase_and_activity_reassert_active(mt, git_repo, isolate, in_agterm):
    init(mt, git_repo)
    active = ["session", "status", "active", "--target", SID, "--pane-id", PANE_ID]
    assert mt("phase", "brainstorm").code == 0
    assert status_calls(isolate) == [active]
    assert mt("activity", "Exploring").code == 0
    assert status_calls(isolate) == [active, active]
    assert mt("activity", "Waiting for you", "--wait").code == 0
    assert status_calls(isolate) == [active, active], "--wait leaves the status alone"
    assert mt("phase", "plan", "--skipped").code == 0
    assert len(status_calls(isolate)) == 3


def test_status_without_pane_id(mt, git_repo, isolate, in_agterm, monkeypatch):
    init(mt, git_repo)
    monkeypatch.delenv("AGTERM_PANE_ID")
    assert mt("phase", "brainstorm").code == 0
    assert status_calls(isolate) == [["session", "status", "active", "--target", SID]]


def test_fail_sets_blocked_then_phase_resumes_active(mt, git_repo, isolate, in_agterm):
    init(mt, git_repo)
    assert mt("phase", "exec").code == 0
    assert mt("fail", "task 2 failed twice").code == 0
    assert status_calls(isolate)[-1][:3] == ["session", "status", "blocked"]
    assert mt("activity", "Retrying task 2").code == 0
    assert status_calls(isolate)[-1][:3] == ["session", "status", "active"]


def test_status_failure_only_warns(mt, git_repo, isolate, in_agterm, monkeypatch, run_state):
    info = init(mt, git_repo)
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session status")
    r = mt("phase", "brainstorm")
    assert r.code == 0
    assert "mt: warning: agtermctl session status active" in r.err
    st = run_state(Path(info["state_dir"]))
    assert st["agterm"] is True, "a failing status call does not switch the dashboard off"
    assert next(p for p in st["phases"] if p["id"] == "brainstorm")["status"] == "run"


def info_calls(isolate) -> list[list[str]]:
    return [c for c in isolate.agterm_calls() if c[:2] == ["session", "info"]]


def test_phase_sets_info_line_and_done_clears_it(mt, git_repo, isolate, in_agterm):
    run = reviewed_run(mt, git_repo)
    assert info_calls(isolate) == [
        ["session", "info", "--markdown", "--target", SID, f'phase: ^[{p}](color: "{MT.PHASE_COLORS[p]}")']
        for p in ("brainstorm", "plan", "exec", "review", "finalize")
    ]
    assert mt("done", "--status", "clean").code == 0
    assert info_calls(isolate)[-1] == ["session", "info", "--clear", "--target", SID]


def info_line(phase: str, extra: str = "") -> list[str]:
    text = f'phase: ^[{phase}](color: "{MT.PHASE_COLORS[phase]}")' + (f" ^[{extra}](dim: true)" if extra else "")
    return ["session", "info", "--markdown", "--target", SID, text]


def test_info_line_counts_exec_tasks_and_review_rounds(mt, git_repo, isolate, in_agterm, tmp_path):
    init(mt, git_repo)
    plan = git_repo / "docs" / "plans" / "x.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("### Task 1: A\n- [ ] one\n### Task 2: B\n- [ ] two\n### Task 3: C\n- [ ] three\n")
    assert mt("phase", "plan").code == 0
    assert mt("plan", "docs/plans/x.md", cwd=git_repo).code == 0
    assert info_calls(isolate) == [info_line("plan")], "outside exec the line stays the bare phase"
    assert mt("phase", "exec").code == 0
    assert info_calls(isolate)[-1] == info_line("exec", "1/3")
    assert mt("refresh", cwd=git_repo).code == 0
    assert len(info_calls(isolate)) == 2, "an unchanged line is not sent again"
    plan.write_text(plan.read_text().replace("- [ ] one", "- [x] one"))
    assert mt("refresh", cwd=git_repo).code == 0
    assert info_calls(isolate)[-1] == info_line("exec", "2/3")
    assert mt("phase", "review").code == 0
    assert info_calls(isolate)[-1] == info_line("review")
    assert mt("set", "revmux_task=x").code == 0
    for n in (1, 2):
        round_dir = tmp_path / f"round{n}"
        round_dir.mkdir()
        assert mt("review", "start", "--round", str(n), "--run", f"0{n}-r", "--round-dir", str(round_dir)).code == 0
        assert info_calls(isolate)[-1] == info_line("review", f"r{n}")


def test_skipped_phase_leaves_info_line(mt, git_repo, isolate, in_agterm):
    init(mt, git_repo)
    assert mt("phase", "brainstorm", "--skipped").code == 0
    assert info_calls(isolate) == []


def test_info_failure_only_warns(mt, git_repo, isolate, in_agterm, monkeypatch, run_state):
    info = init(mt, git_repo)
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session info")
    r = mt("phase", "plan")
    assert r.code == 0
    assert "mt: warning: agtermctl session info" in r.err
    assert run_state(Path(info["state_dir"]))["agterm"] is True


def test_no_status_when_init_fell_back(mt, git_repo, isolate, in_agterm, monkeypatch):
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "tree")
    init(mt, git_repo)
    monkeypatch.delenv("FAKE_AGTERMCTL_FAIL")
    assert mt("phase", "brainstorm").code == 0
    assert status_calls(isolate) == []


# ---------------------------------------------------------------- run completion


def edit_state(run: Path, **kw: Any) -> None:
    st = MT.load(run)
    st.update(kw)
    MT.save(run, st)


CLEAN_ROUND = {
    "round": 1,
    "run": "01-initial",
    "head": "abc123",
    "started": 5,
    "finished": 10,
    "degraded": [],
    "verdict": "clean",
}
FINALIZE_OK = {"key": "finalize", "state": "ended", "result": "ok"}


def reviewed_run(mt, git_repo) -> Path:
    """A run that went through every phase up to finalize (running) and may end clean: one clean round,
    reviewed_sha checked by verify-final, the finalize checkpoint ended ok, the proof checkpoint ended pass."""
    run = Path(init(mt, git_repo)["state_dir"])
    for pid in ("brainstorm", "plan", "exec", "review", "finalize"):
        assert mt("phase", pid).code == 0
    assert mt("checkpoint", "begin", "finalize").code == 0
    assert mt("checkpoint", "end", "finalize", "--result", "ok").code == 0
    assert mt("checkpoint", "begin", "proof").code == 0
    assert mt("checkpoint", "end", "proof", "--result", "pass").code == 0
    edit_state(run, review=[dict(CLEAN_ROUND)], reviewed_sha="abc123", verified_sha="abc123")
    return run


def test_done_sets_final_fields_and_completed(mt, git_repo, isolate, in_agterm, run_state):
    run = reviewed_run(mt, git_repo)
    r = mt("done", "--status", "clean", "--note", "all green")
    assert r.code == 0, r.err
    st = run_state(run)
    assert st["final_status"] == "clean" and st["final_note"] == "all green"
    assert st["now_kind"] == "done" and st["activity"] == "all green"
    assert isinstance(st["finished"], float) and st["finished"] >= st["started"]
    assert all(p["status"] == "done" and p["finished"] for p in st["phases"])
    assert st["events"][-1]["text"] == "Run finished: clean · all green"
    assert status_calls(isolate)[-1] == ["session", "status", "completed", "--target", SID, "--pane-id", PANE_ID]
    js_text = (run / "state.js").read_text()
    assert '"final_status": "clean"' in js_text or '"final_status":"clean"' in js_text


def test_done_without_note_and_pending_phases_stay_pending(mt, git_repo, run_state):
    run = Path(init(mt, git_repo)["state_dir"])
    assert mt("phase", "brainstorm").code == 0
    assert mt("done", "--status", "stopped").code == 0
    st = run_state(run)
    phases = {p["id"]: p["status"] for p in st["phases"]}
    assert phases == {"brainstorm": "done", "plan": "pending", "exec": "pending", "review": "pending",
                      "finalize": "pending"}  # fmt: skip
    assert st["activity"] == "Finished · stopped"
    assert st["events"][-1]["text"] == "Run finished: stopped"


def test_done_twice_is_harmless(mt, git_repo, isolate, in_agterm, run_state):
    run = reviewed_run(mt, git_repo)
    assert mt("done", "--status", "not clean").code == 0
    first = run_state(run)
    assert mt("done", "--status", "not clean").code == 0
    second = run_state(run)
    assert second["finished"] == first["finished"]
    assert second["phases"] == first["phases"]
    assert second["events"] == first["events"], "a repeated call adds no event"
    assert status_calls(isolate)[-2:] == [status_calls(isolate)[-1]] * 2
    assert mt("done", "--status", "stopped").code == 0
    third = run_state(run)
    assert third["finished"] == first["finished"] and third["final_status"] == "stopped"
    assert third["events"][-1]["text"] == "Final status: stopped"


@pytest.mark.parametrize(
    ("change", "msg"),
    [
        ({"unresolved": [{"id": "f1", "severity": "major", "file": "a", "line": 1, "title": "t"}]},
         "1 unresolved gating"),
        ({"deferred": [{"id": "f4", "severity": "major", "file": "README.md", "line": 0, "title": "t",
                        "reason": "prose"}]}, "1 deferred"),
        ({"review_stale": True}, "review is stale"),
        ({"stop_reason": "skipped"}, "stop_reason is skipped"),
        ({"review": [{"round": 1, "finished": 10, "degraded": []}, {"round": 2, "finished": 20, "degraded": ["codex"]}]},
         "last review round was degraded"),
        ({"error": "boom"}, "error state (boom)"),
        ({"review": []}, "no review round has a result"),
        ({"review": [{"round": 1, "started": 1, "finished": None}]}, "no review round has a result"),
        ({"review": [dict(CLEAN_ROUND), {"round": 2, "run": "02-confirm", "started": 20, "finished": None}]},
         "review round 2 has no result"),
        ({"reviewed_sha": None}, "reviewed_sha is not set"),
        ({"verified_sha": None}, "verify-final has not checked reviewed_sha"),
        ({"reviewed_sha": "def456"}, "verify-final has not checked reviewed_sha"),
        ({"reviewed_sha": "def456", "verified_sha": "def456"},
         "reviewed_sha def456 is not the HEAD review round 1 reviewed (abc123)"),
        ({"review": [{**CLEAN_ROUND, "head": None}]}, "review round 1 recorded no head"),
        ({"review": [dict(CLEAN_ROUND), {**CLEAN_ROUND, "round": 2, "head": "def456"}]},
         "is not the HEAD review round 2 reviewed (def456)"),
        ({"checkpoints": []}, "finalize checkpoint did not end ok (never begun)"),
        ({"checkpoints": [{"key": "finalize", "state": "ended", "result": "rebase failed"}]},
         "did not end ok (ended, result 'rebase failed')"),
        ({"checkpoints": [{"key": "finalize", "state": "begun", "result": None}]}, "did not end ok (begun"),
        ({"checkpoints": [FINALIZE_OK]}, "the proof checkpoint did not end pass (never begun)"),
        ({"checkpoints": [FINALIZE_OK, {"key": "proof", "state": "ended", "result": "fail"}]},
         "the proof checkpoint did not end pass (ended, result 'fail')"),
        ({"checkpoints": [FINALIZE_OK, {"key": "proof", "state": "ended", "result": "blocked"}]},
         "the proof checkpoint did not end pass (ended, result 'blocked')"),
        ({"checkpoints": [FINALIZE_OK, {"key": "proof", "state": "begun", "result": None}]},
         "the proof checkpoint did not end pass (begun, result None)"),
    ],
    ids=["unresolved", "deferred", "stale", "stop-skipped", "degraded", "error", "no-round", "round-unfinished",
         "latest-round-unfinished", "no-reviewed-sha", "not-verified", "verified-other-sha", "unreviewed-commits",
         "round-without-head", "latest-round-head-counts", "no-finalize",
         "finalize-failed", "finalize-begun", "no-proof", "proof-fail", "proof-blocked", "proof-begun"],
)  # fmt: skip
def test_done_refuses_clean(mt, git_repo, isolate, in_agterm, run_state, change, msg):
    run = reviewed_run(mt, git_repo)
    edit_state(run, **change)
    before = (run / "state.json").read_text()
    calls = len(isolate.agterm_calls())
    r = mt("done", "--status", "clean")
    assert r.code == 1
    assert "cannot finish as clean" in r.err and msg in r.err
    assert (run / "state.json").read_text() == before, "a refused done changes nothing"
    assert len(isolate.agterm_calls()) == calls
    assert mt("done", "--status", "not clean").code == 0
    assert run_state(run)["final_status"] == "not clean"


def test_done_clean_follows_the_proof_checkpoint(mt, git_repo, run_state):
    """A proof that ended fail refuses clean; a second attempt that ends pass lets the run end clean."""
    run = reviewed_run(mt, git_repo)
    assert mt("checkpoint", "begin", "proof").code == 0
    r = mt("done", "--status", "clean")
    assert r.code == 1 and "the proof checkpoint did not end pass (begun, result None)" in r.err
    assert mt("checkpoint", "end", "proof", "--result", "fail").code == 0
    r = mt("done", "--status", "clean")
    assert r.code == 1 and "(ended, result 'fail')" in r.err
    assert mt("checkpoint", "begin", "proof").code == 0
    assert mt("checkpoint", "end", "proof", "--result", "pass").code == 0
    assert mt("done", "--status", "clean").code == 0, "a proof that ended pass allows clean"
    assert run_state(run)["final_status"] == "clean"


@pytest.mark.parametrize("result", ["fail", "blocked"])
def test_done_not_clean_allowed_after_a_failed_proof(mt, git_repo, run_state, result):
    run = reviewed_run(mt, git_repo)
    assert mt("checkpoint", "begin", "proof").code == 0
    assert mt("checkpoint", "end", "proof", "--result", result).code == 0
    assert mt("done", "--status", "clean").code == 1
    assert mt("done", "--status", "not clean").code == 0
    assert run_state(run)["final_status"] == "not clean"


def test_done_clean_after_degraded_round_was_rerun(mt, git_repo, run_state):
    run = reviewed_run(mt, git_repo)
    edit_state(
        run,
        review=[
            {"round": 1, "head": "abc123", "finished": 10, "degraded": ["codex"]},
            {"round": 2, "head": "abc123", "finished": 20, "degraded": []},
        ],
    )
    assert mt("done", "--status", "clean").code == 0


def test_done_clean_after_an_abandoned_round_was_rerun(mt, git_repo):
    """A crashed round n stays unfinished; its re-run n+1 has the result that counts."""
    run = reviewed_run(mt, git_repo)
    edit_state(run, review=[{"round": 1, "started": 1, "finished": None}, {**CLEAN_ROUND, "round": 2}])
    assert mt("done", "--status", "clean").code == 0


@pytest.mark.parametrize("state", ["skipped", "pending"])
def test_done_refuses_clean_without_review(mt, git_repo, run_state, state):
    run = Path(init(mt, git_repo)["state_dir"])
    for pid in ("brainstorm", "plan", "exec"):
        assert mt("phase", pid).code == 0
    if state == "skipped":
        assert mt("phase", "review", "--skipped").code == 0
    assert mt("phase", "finalize").code == 0
    r = mt("done", "--status", "clean")
    assert r.code == 1
    assert ("was skipped" if state == "skipped" else "never ran") in r.err
    assert mt("done", "--status", "review skipped").code == 0
    assert run_state(run)["final_status"] == "review skipped"


def test_done_stopped_from_error_state(mt, git_repo, isolate, in_agterm, run_state):
    run = Path(init(mt, git_repo)["state_dir"])
    assert mt("phase", "exec").code == 0
    assert mt("fail", "task 2 failed after one retry").code == 0
    assert mt("done", "--status", "stopped", "--note", "user stopped").code == 0
    st = run_state(run)
    exec_phase = next(p for p in st["phases"] if p["id"] == "exec")
    assert exec_phase["status"] == "error" and exec_phase["finished"] == st["finished"]
    assert st["final_status"] == "stopped" and st["now_kind"] == "done"
    assert st["error"] == "task 2 failed after one retry", "the error stays on record"
    assert status_calls(isolate)[-1][:3] == ["session", "status", "completed"]


@pytest.mark.parametrize("status", ["not clean", "review skipped", "review stale", "stopped"])
def test_done_other_statuses_accepted_with_findings(mt, git_repo, run_state, status):
    run = reviewed_run(mt, git_repo)
    edit_state(run, unresolved=[{"id": "f1"}], review_stale=True)
    assert mt("done", "--status", status).code == 0
    assert run_state(run)["final_status"] == status


def test_done_errors(mt, git_repo):
    assert mt("done", "--status", "clean").code == 1, "no active run"
    init(mt, git_repo)
    r = mt("done", "--status", "great")
    assert r.code == 1 and "unknown status 'great'" in r.err
    assert mt("done").code == 2, "--status is required"


def test_done_outside_agterm_calls_nothing(mt, git_repo, isolate):
    reviewed_run(mt, git_repo)
    assert mt("done", "--status", "clean").code == 0
    assert isolate.agterm_calls() == []


def test_done_status_failure_only_warns(mt, git_repo, isolate, in_agterm, monkeypatch, run_state):
    run = reviewed_run(mt, git_repo)
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session status")
    r = mt("done", "--status", "clean")
    assert r.code == 0
    assert "agtermctl session status completed" in r.err
    assert run_state(run)["final_status"] == "clean"


# ---------------------------------------------------------------- proof frames


def frame(tmp_path: Path) -> Path:
    png = tmp_path / "run" / "proof" / "s1.png"
    png.parent.mkdir(parents=True)
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    return png


def test_proof_show_opens_one_image_overlay(mt, isolate, in_agterm, tmp_path):
    png = frame(tmp_path)
    r = mt("proof", "show", "proof/s1.png", cwd=png.parent.parent)
    assert (r.code, r.out, r.err) == (0, "", "")
    assert isolate.agterm_calls() == [
        ["session", "overlay", "open", "--image", str(png.resolve()), "--target", SID]
    ], "one frame, by its absolute path, in this session"


def test_proof_show_outside_agterm_only_warns(mt, isolate, tmp_path):
    png = frame(tmp_path)
    r = mt("proof", "show", str(png))
    assert r.code == 0
    assert "mt: warning: proof show: not in agterm" in r.err and str(png.resolve()) in r.err
    assert isolate.agterm_calls() == []


def test_proof_show_refused_overlay_only_warns(mt, isolate, in_agterm, tmp_path):
    png = frame(tmp_path)
    isolate.agterm_replies.write_text(
        json.dumps({"session overlay open": {"exit": 1, "stderr": "an overlay is already open"}})
    )
    r = mt("proof", "show", str(png))
    assert r.code == 0
    assert "mt: warning: proof show: agtermctl session overlay open failed: an overlay is already open" in r.err
    assert len(isolate.agterm_calls()) == 1


def test_proof_show_missing_file_only_warns(mt, isolate, in_agterm, tmp_path):
    r = mt("proof", "show", str(tmp_path / "proof" / "s9.png"))
    assert r.code == 0
    assert "mt: warning: proof show: no such file" in r.err and "s9.png" in r.err
    assert isolate.agterm_calls() == [], "nothing is opened for a missing frame"


def test_proof_show_needs_a_png(mt):
    assert mt("proof", "show").code == 2
    assert mt("proof").code == 2


def test_page_renders_done_run(mt, git_repo, isolate, tmp_path):
    run = reviewed_run(mt, git_repo)
    assert mt("done", "--status", "stopped", "--note", "Stopped by you").code == 0
    html = run_page(tmp_path, (run / "state.js").read_text())["html"]
    assert 'class="now done"' in html and '<span class="final bad">stopped</span>' in html
    assert "Stopped by you" in html


def _clock(t: float) -> str:
    lt = time.localtime(t)
    hm = time.strftime("%H:%M", lt)
    if time.strftime("%Y-%m-%d", lt) == time.strftime("%Y-%m-%d"):
        return hm
    return f"{lt.tm_mday} {calendar.month_abbr[lt.tm_mon]} {hm}"


def test_page_artifact_buttons_show_update_time_after_the_run(tmp_path):
    today = float(int(time.time()))
    s = base_state(finished=today, final_status="clean", now_kind="done")
    s["artifacts"][0]["updated"] = today
    s["artifacts"].append(
        {"id": "review", "hint": "review.md", "html": "/state/run/artifacts/review.html", "updated": 1300}
    )
    html = run_page(tmp_path, js(s))["html"]
    assert f'<span class="ago">{_clock(today)}</span>' in html
    assert f'<span class="ago">{_clock(1300)}</span>' in html, "an older day carries the date"
    assert "data-ago" not in html, "nothing ticks after the run"


def test_page_artifact_buttons_tick_while_running(tmp_path):
    html = run_page(tmp_path, js(base_state()))["html"]
    assert 'data-ago="1300"' in html


# ---------------------------------------------------------------- the page


def page_script() -> str:
    m = re.search(r"<script>(.*?)</script>", DASHBOARD.read_text(), re.DOTALL)
    assert m
    return m.group(1)


def test_dashboard_declares_no_agterm_variables_and_loads_state_js():
    text = DASHBOARD.read_text()
    assert not re.search(r"--agterm-[\w-]+\s*:", text), "agterm injects these; the page only reads them"
    theme = (DASHBOARD.parent / "theme.css").read_text()
    assert "var(--agterm-background" in theme and "var(--agterm-foreground" in theme, "the colours read agterm's"
    assert "'state.js?'" in page_script()
    assert "window.mtState" in page_script()
    assert "session.overlay.close" in text and "session.split.close" in text
    assert not re.search(r"\bfetch\(", page_script()), "a --js page cannot fetch file:// URLs"
    assert re.findall(r"<script[^>]*\bsrc=\"([^\"]*)\"", text) == ["theme.js"], (
        "only the local theme script; state.js is injected at runtime"
    )
    assert len(re.findall(r"<script[^>]*\bsrc=", text)) == 1
    assert "revdiff" not in text, "Changes is a plannotator session"
    assert len(re.findall(r'method="post"', page_script())) == 2, "the page's two writes: Changes and Write wrapup"


NODE_HARNESS = r"""
const fs = require('fs');
const [script, input, clicks, reject, tree] = [fs.readFileSync(process.argv[2], 'utf8'), fs.readFileSync(process.argv[3], 'utf8'),
                                               JSON.parse(process.argv[4] || '[]'), process.argv[5] || '', JSON.parse(process.argv[6] || '{}')];
const opts = JSON.parse(process.argv[7] || '{}');
const app = { innerHTML: '', listeners: {}, addEventListener(t, f) { this.listeners[t] = f; } };
const requests = [], appended = [], targets = [];
let trees = 0;
globalThis.window = globalThis;
// with a reject message every request fails as agterm refuses one (e.g. `overlay already open`).
// `tree` (the session poll for the Agent and Expand buttons, sent with every state) is counted apart and
// answered with `tree`. The clicks run once that reply is handled.
// opts.agterm false: a browser, no window.agterm; opts.protocol: the page's location.protocol (file: by default);
// opts.hash: its location.hash ('' by default; '#all-runs' when the index opened it); opts.hostname: its host
if (opts.agterm !== false) globalThis.agterm = { request(cmd, opts) {
  if (cmd === 'tree') trees++; else requests.push([cmd, opts]);
  return reject ? Promise.reject(new Error(reject)) : Promise.resolve(cmd === 'tree' ? tree : {}); } };
globalThis.location = { protocol: opts.protocol || 'file:', hash: opts.hash || '', hostname: opts.hostname || '127.0.0.1' };
// opts.theme: the path of theme.js, evaluated before the page as its <head> loads it; opts.stored: the stored
// choice it reads. The root's data-theme and the stored choice are reported.
const rootAttrs = {}, store = {};
if (opts.stored) store['mt-theme'] = opts.stored;
globalThis.document = {
  title: '', head: { appendChild(el) { appended.push(el.src); } },
  documentElement: { setAttribute(k, v) { rootAttrs[k] = String(v); }, removeAttribute(k) { delete rootAttrs[k]; } },
  getElementById: id => (id === 'app' ? app : null), createElement: () => ({ remove() {} }), querySelectorAll: () => [],
};
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: k => (k in store ? store[k] : null), setItem(k, v) { store[k] = String(v); } } });
globalThis.addEventListener = () => {};
globalThis.setInterval = () => 0;
if (opts.theme) (0, eval)(fs.readFileSync(opts.theme, 'utf8'));
(0, eval)(script);
(0, eval)(input);
setImmediate(() => {
  for (const [sel, data] of clicks) {
    const el = { dataset: data || {}, title: '' };
    targets.push(el);
    app.listeners.click({ target: { closest: s => (s === sel ? el : null) } });
  }
  // after the requests' promises settle: a refused open sets its tooltip and re-renders
  setImmediate(() => process.stdout.write(JSON.stringify({
    html: app.innerHTML, title: document.title, requests, appended, trees, titles: targets.map(t => t.title),
    theme: rootAttrs['data-theme'] || null, stored: store['mt-theme'] || null })));
});
"""


def run_page(
    tmp_path: Path,
    state_js: str,
    clicks: list[Any] | None = None,
    reject: str = "",
    tree: Any = None,
    agterm: bool = True,
    protocol: str = "file:",
    hash: str = "",
    theme: bool = False,
    stored: str = "",
    hostname: str = "127.0.0.1",
) -> dict[str, Any]:
    """Run the dashboard's script on `state_js`, then `clicks` ([selector, dataset] each). theme: evaluate
    assets/theme.js first, as the page's <head> does, with `stored` as the stored choice."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness, script, inp = tmp_path / "harness.js", tmp_path / "page.js", tmp_path / "input.js"
    harness.write_text(NODE_HARNESS)
    script.write_text(page_script())
    inp.write_text(state_js)
    r = subprocess.run(
        [
            node, str(harness), str(script), str(inp), json.dumps(clicks or []), reject, json.dumps(tree or {}),
            json.dumps({
                "agterm": agterm, "protocol": protocol, "hash": hash, "stored": stored, "hostname": hostname,
                "theme": str(DASHBOARD.parent / "theme.js") if theme else "",
            }),
        ],  # fmt: skip
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# the changes artifact's command as set_changes writes it
CHANGES_CMD = "/usr/bin/python3 /skill/scripts/mt --run /state/run changes open --agterm"


def base_state(**kw: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "title": "Persist sessions",
        "repo": "~/workspace/api",
        "branch": "session-store",
        "worktree": True,
        "profile_name": "default",
        "autonomy": "interactive",
        "state_dir": "/state/run",
        "started": 1000.0,
        "finished": None,
        "final_status": None,
        "error": None,
        "activity": "Task 2 · Repository",
        "now_kind": "",
        "created_split": False,
        "agterm_session": SID,
        "phases": [
            {
                "id": "brainstorm",
                "label": "Brainstorm",
                "status": "done",
                "started": 1000,
                "finished": 1100,
                "note": "",
            },
            {"id": "plan", "label": "Plan", "status": "done", "started": 1100, "finished": 1200, "note": ""},
            {"id": "exec", "label": "Execute", "status": "run", "started": 1200, "finished": None, "note": ""},
            {"id": "review", "label": "Review", "status": "pending", "started": None, "finished": None, "note": ""},
            {"id": "finalize", "label": "Finalize", "status": "pending", "started": None, "finished": None, "note": ""},
        ],
        "tasks": [
            {"n": 1, "title": "Schema", "done": 3, "total": 3, "status": "done", "started": 1200, "finished": 1300},
            {"n": 2, "title": "Repository", "done": 1, "total": 4, "status": "run", "started": 1300, "finished": None},
        ],
        "review": [],
        "assumptions": [{"text": "SQLite", "why": "already in go.mod"}],
        "decisions": [{"q": "Session length?", "a": "30 days"}],
        "artifacts": [
            {"id": "plan", "hint": "docs/plans/x.md", "html": "/state/run/artifacts/plan.html", "updated": 1300},
            {"id": "design", "hint": "design.md", "html": None, "source": "/state/run/design.md", "updated": 0},
            {"id": "changes", "hint": "plannotator review abc", "html": None, "command": CHANGES_CMD, "cwd": "/wt"},
        ],
        "events": [{"t": "10:00:00", "text": "make-task started"}],
        "unresolved": [],
        "deferred": [],
    }
    s.update(kw)
    return s


def js(state: dict[str, Any]) -> str:
    return MT.state_js(state)


def test_page_renders_state_and_escapes_outside_text(tmp_path):
    evil = "<script>alert(1)</script>"
    s = base_state(title=evil, activity="<img src=x onerror=alert(2)>", branch='"><b>')
    s["events"].append({"t": "<i>", "text": "</ol><h1>pwn</h1>"})
    s["assumptions"].append({"text": "<b>bold</b>", "why": "it's & so"})
    s["tasks"][1]["title"] = "<u>task</u>"
    s["artifacts"][0]["hint"] = '" onmouseover="x'
    out = run_page(tmp_path, js(s))
    html = out["html"]
    for raw in ("<script>alert", "<img src=x", "<h1>pwn", "<b>bold", "<u>task", '" onmouseover="x', '"><b>'):
        assert raw not in html, raw
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "it&#39;s &amp; so" in html
    assert out["title"] == f"make-task · {evil}"  # document.title is text, not markup
    assert out["appended"] and out["appended"][0].startswith("state.js?")


def test_page_structure(tmp_path):
    s = base_state()
    html = run_page(tmp_path, js(s))["html"]
    assert "Persist sessions" in html and "session-store" in html and "worktree" in html
    assert "1 of 2 tasks" in html and "1/4" in html and "3/3" in html
    assert 'data-since="1300"' in html, "the running task has a live timer"
    assert "1m 40s" in html, "a finished phase shows its duration"
    assert 'data-open="plan"' in html
    assert re.search(r'<button type="button" class="file" disabled title="design.md">Design</button>', html)
    assert 'data-open="changes"' in html
    assert re.search(r'disabled title="not yet">Stats</button>', html)
    assert "SQLite" in html and "30 days" in html and "make-task started" in html


def where_line(html: str) -> str:
    m = re.search(r'<div class="where">(.*?)</div>', html, re.DOTALL)
    assert m, html
    return m.group(1)


def test_page_header_shows_profile_and_autonomy(tmp_path):
    where = where_line(run_page(tmp_path, js(base_state(profile_name="team-x", autonomy="autonomous")))["html"])
    assert "<span>profile <code>team-x</code></span>" in where
    assert "<span>autonomy <code>autonomous</code></span>" in where
    assert where.index("session-store") < where.index("team-x"), "after the branch and worktree"


def test_page_header_escapes_profile_name(tmp_path):
    evil = "<b>x</b> & \"q\" 'r'"
    html = run_page(tmp_path, js(base_state(profile_name=evil, autonomy='"><i>')))["html"]
    for raw in ("<b>x</b>", '"q"', "'r'", '"><i>'):
        assert raw not in html, raw
    where = where_line(html)
    assert "profile <code>&lt;b&gt;x&lt;/b&gt; &amp; &quot;q&quot; &#39;r&#39;</code>" in where
    assert "autonomy <code>&quot;&gt;&lt;i&gt;</code>" in where


def test_page_header_without_profile_keys(tmp_path):
    s = base_state()
    del s["profile_name"], s["autonomy"]  # a run started before profiles
    where = where_line(run_page(tmp_path, js(s))["html"])
    assert "profile" not in where and "autonomy" not in where
    assert "session-store" in where


def test_page_phase_states_rounds_and_final_status(tmp_path):
    s = base_state(now_kind="done", finished=5000.0, final_status="not clean", stop_reason="round-cap")
    s["phases"][1]["status"] = "skipped"
    s["phases"][2].update(status="error", finished=None)
    s["phases"][3].update(status="done", started=2000, finished=3000)
    s["unresolved"] = [{"id": "f1"}]
    s["review"] = [
        {"round": 1, "run": "01-initial", "critical": 0, "major": 2, "minor": 1, "open_questions": 1,
         "verdict": "2 gating", "started": 2000, "finished": 2600, "duration": 600},
        {"round": 2, "run": "02-fix", "critical": 0, "major": 0, "minor": 0, "milestone": "find 3/4",
         "started": 2700, "finished": None},
    ]  # fmt: skip
    html = run_page(tmp_path, js(s))["html"]
    assert 'class="phase skipped"' in html and ">skipped</span>" in html
    assert 'class="phase error"' in html
    assert "2 major" in html and "1 minor" in html and "1 open" in html and "2 gating" in html
    assert "10m 00s" in html, "round duration from the report"
    assert "find 3/4" in html, "a running round shows its live milestone"
    assert '<span class="final warn">not clean</span>' in html
    assert 'class="now done"' in html
    assert "stopped: round-cap" in html and "1 unresolved" in html


def test_page_error_and_wait_lines(tmp_path):
    s = base_state(now_kind="error", error="Task 2 failed after one retry")
    html = run_page(tmp_path, js(s))["html"]
    assert 'class="now error"' in html and "Task 2 failed after one retry" in html
    s = base_state(now_kind="wait", activity="Waiting for your answer")
    html = run_page(tmp_path, js(s))["html"]
    assert 'class="now wait"' in html and 'class="phase run wait"' in html


def test_page_buttons_lead_the_title_line(tmp_path):
    # Close (X), Expand, then Agent (A), then the title, on the header's first line; none in the footer
    html = run_page(tmp_path, js(base_state(dashboard_pane="right")))["html"]
    top = html.index('<div class="top">')
    assert (
        top
        < html.index('aria-label="Close">X</button>')
        < html.index('aria-label="Expand"><svg')
        < html.index('aria-label="Agent">A</button>')
        < html.index("<h1>")
    )
    assert "<button" not in html[html.index("<footer>") :]
    # a run without the dashboard pane: Close alone
    html = run_page(tmp_path, js(base_state(dashboard_pane=None)))["html"]
    assert 'aria-label="Close">X</button>' in html and "data-agent=" not in html and "data-expand=" not in html


def test_page_close_sends_one_request(tmp_path):
    # a split mt created: split.close alone, which drops the page on it too. agterm drops a
    # request the page sends after its own overlay.close, so the pane would stay.
    out = run_page(tmp_path, js(base_state(created_split=True)), [["[data-close]", {}]])
    assert out["requests"] == [["session.split.close", {"target": SID}]]
    # the user's own split stays: only the overlay closes
    out = run_page(tmp_path, js(base_state(created_split=False)), [["[data-close]", {}]])
    assert out["requests"] == [["session.overlay.close", {}]]
    # split.close refused: the page is still there and closes its overlay
    out = run_page(tmp_path, js(base_state(created_split=True)), [["[data-close]", {}]], reject="no split")
    assert out["requests"] == [["session.split.close", {"target": SID}], ["session.overlay.close", {}]]


def split_tree(shown: bool) -> dict[str, Any]:
    """A `tree` reply where this run's session has a split, shown or hidden."""
    return agent_tree(hasSplit=True, split=shown)


def expand_button(html: str) -> str:
    """The Expand button's label: Expand, or Collapse while the dashboard covers the session."""
    m = re.search(r'<button type="button" class="size" data-expand="1" title="[^"]*" aria-label="([^"]*)"><svg', html)
    assert m, html
    return m.group(1)


SPLIT_ON = ["session.split", {"target": SID, "args": {"mode": "on"}}]


def test_page_expand_hides_the_split_with_the_dashboard_focused(tmp_path):
    # the hidden split shows only its focused pane: the dashboard's, page included
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), [["[data-expand]", {}]], tree=split_tree(True))
    assert out["requests"] == [
        ["session.focus", {"target": SID, "args": {"pane": "right"}}],
        ["session.split", {"target": SID, "args": {"mode": "off"}}],
    ]
    assert expand_button(out["html"]) == "Collapse"
    out = run_page(tmp_path, js(base_state(dashboard_pane="left")), [["[data-expand]", {}]], tree=split_tree(True))
    assert out["requests"][0] == ["session.focus", {"target": SID, "args": {"pane": "left"}}]


def test_page_collapse_shows_the_split(tmp_path):
    # a hidden split in `tree` reads as expanded
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), tree=split_tree(False))
    assert expand_button(out["html"]) == "Collapse"
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), [["[data-expand]", {}]], tree=split_tree(False))
    assert out["requests"] == [SPLIT_ON]
    assert expand_button(out["html"]) == "Expand"


def test_page_expand_refused_keeps_the_button(tmp_path):
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), [["[data-expand]", {}]], reject="no split")
    assert out["requests"] == [["session.focus", {"target": SID, "args": {"pane": "right"}}]]
    assert expand_button(out["html"]) == "Expand"


def test_page_agent_and_close_show_a_hidden_split_first(tmp_path):
    hidden = split_tree(False)
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), [["[data-agent]", {}]], tree=hidden)
    assert out["requests"] == [SPLIT_ON, ["session.focus", {"target": SID, "args": {"pane": "left"}}]]
    assert expand_button(out["html"]) == "Expand"
    # the user's own split comes back before the overlay closes
    out = run_page(tmp_path, js(base_state(dashboard_pane="right", created_split=False)), [["[data-close]", {}]], tree=hidden)
    assert out["requests"] == [SPLIT_ON, ["session.overlay.close", {}]]
    # a split mt created goes whole
    out = run_page(tmp_path, js(base_state(dashboard_pane="right", created_split=True)), [["[data-close]", {}]], tree=hidden)
    assert out["requests"] == [["session.split.close", {"target": SID}]]


def test_page_agent_button_focuses_the_agent_pane(tmp_path):
    # the dashboard covers the right pane: Agent focuses the left one, where the agent runs
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), [["[data-agent]", {}]])
    assert 'data-agent="1"' in out["html"]
    assert out["requests"] == [["session.focus", {"target": SID, "args": {"pane": "left"}}]]
    out = run_page(tmp_path, js(base_state(dashboard_pane="left")), [["[data-agent]", {}]])
    assert out["requests"] == [["session.focus", {"target": SID, "args": {"pane": "right"}}]]
    # a refused focus is dropped quietly
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), [["[data-agent]", {}]], reject="no split")
    assert out["requests"] == [["session.focus", {"target": SID, "args": {"pane": "left"}}]]
    # no dashboard pane recorded (a run without agterm): no button, and nothing is sent
    out = run_page(tmp_path, js(base_state(dashboard_pane=None)), [["[data-agent]", {}]])
    assert 'data-agent=' not in out["html"] and out["requests"] == []


def agent_tree(**session: Any) -> dict[str, Any]:
    """A `tree` reply holding this run's session with the given fields (status, statusPane)."""
    return {"tree": {"workspaces": [{"sessions": [{"id": "OTHER", "status": "blocked"}, {"id": SID, **session}]}]}}


def agent_button(html: str) -> str:
    m = re.search(r'<button type="button" class="([^"]*)" data-agent="1" title="([^"]*)" aria-label="Agent">A</button>', html)
    assert m, html
    return f"{m.group(1)} | {m.group(2)}"


@pytest.mark.parametrize(
    ("state_kw", "session", "want"),
    [
        ({}, {}, "agent  | Focus the pane the agent runs in"),
        ({}, {"status": "active", "statusPane": "left"}, "agent  | Focus the pane the agent runs in"),
        ({}, {"status": "completed", "statusPane": "left"}, "agent stopped | The agent has stopped: focus its pane"),
        ({}, {"status": "completed"}, "agent stopped | The agent has stopped: focus its pane"),
        ({}, {"status": "blocked", "statusPane": "left"}, "agent ask | The agent is asking you: focus its pane"),
        # mt waits for the user's answer: asking, whatever agterm shows
        ({"now_kind": "wait"}, {"status": "active"}, "agent ask | The agent is asking you: focus its pane"),
        ({"now_kind": "wait"}, {"status": "completed"}, "agent ask | The agent is asking you: focus its pane"),
        # a status the dashboard's own pane set is not the agent's
        ({}, {"status": "blocked", "statusPane": "right"}, "agent  | Focus the pane the agent runs in"),
        # the dashboard on the left: the agent's pane is the right one
        ({"dashboard_pane": "left"}, {"status": "completed", "statusPane": "right"},
         "agent stopped | The agent has stopped: focus its pane"),
        ({"dashboard_pane": "left"}, {"status": "completed", "statusPane": "left"}, "agent  | Focus the pane the agent runs in"),
    ],
)
def test_page_agent_button_colour(tmp_path, state_kw, session, want):
    kw = {"dashboard_pane": "right", **state_kw}
    out = run_page(tmp_path, js(base_state(**kw)), tree=agent_tree(**session))
    assert out["trees"] == 1
    assert agent_button(out["html"]) == want


def test_page_agent_status_poll_needs_the_dashboard(tmp_path):
    # no tree reply (agterm refuses it): the plain button
    out = run_page(tmp_path, js(base_state(dashboard_pane="right")), reject="no tree")
    assert agent_button(out["html"]).startswith("agent  |")
    # a run without the dashboard asks agterm nothing
    out = run_page(tmp_path, js(base_state(dashboard_pane=None)), tree=agent_tree(status="blocked"))
    assert out["trees"] == 0 and "data-agent=" not in out["html"]


def viewer_open(tab: str, run: str = "/state/run") -> list[Any]:
    """The request a file button sends to open the viewer on its tab."""
    args = {"html": f"{run}/viewer-{tab}.html", "cwd": run, "javascript": True, "sizePercent": 85, "follow": True}
    return ["session.overlay.open", {"args": args}]


CHANGES_OPEN = [
    "session.overlay.open",
    {"args": {"command": CHANGES_CMD, "cwd": "/wt", "sizePercent": 90, "follow": True}},
]


def test_page_artifact_clicks(tmp_path):
    clicks = [
        ["[data-open]", {"open": "plan"}],
        ["[data-open]", {"open": "changes"}],
        ["[data-open]", {"open": "design"}],
        ["[data-open]", {"open": "review"}],
    ]
    out = run_page(tmp_path, js(base_state()), clicks)
    assert out["requests"] == [viewer_open("plan"), CHANGES_OPEN], (
        "design has no html yet and no review round exists, so their clicks do nothing"
    )


def with_pages(s: dict[str, Any], *ids: str) -> dict[str, Any]:
    """s with a rendered artifact entry for each id (replacing an entry of the same id)."""
    s["artifacts"] = [a for a in s["artifacts"] if a["id"] not in ids] + [
        {
            "id": i,
            "hint": f"{i}.md",
            "html": f"/state/run/artifacts/{i}.html",
            "source": f"/state/run/{i}.md",
            "updated": 1300,
        }
        for i in ids
    ]
    return s


def test_page_file_buttons_open_the_viewer_on_their_tab(tmp_path):
    tabs = ["design", "plan", "progress", "review", "stats", "proof"]
    s = with_pages(base_state(state_dir="/state/run/"), *tabs)  # a trailing slash is not doubled
    clicks = [["[data-open]", {"open": t}] for t in [*tabs, "changes"]]
    out = run_page(tmp_path, js(s), clicks)
    assert out["requests"] == [*(viewer_open(t) for t in tabs), CHANGES_OPEN], "Changes runs its command"
    html = out["html"]
    for t in tabs:
        assert f'data-open="{t}"' in html
    assert '<a class="open" data-open="plan">docs/plans/x.md</a>' not in html, "the plan entry was replaced"
    assert '<a class="open" data-open="plan">plan.md</a>' in html, "the plan phase's link opens the Plan tab too"
    assert "target=" not in html and "href=" not in html, "agterm buttons, not links"


def test_page_proof_button_sits_between_stats_and_changes(tmp_path):
    """Proof is a viewer tab: disabled until `mt artifact proof` registers it, then it opens viewer-proof.html."""
    html = run_page(tmp_path, js(base_state()))["html"]
    order = r'disabled title="not yet">Stats</button><button [^>]*disabled title="not yet">Proof</button><button '
    assert re.search(order + r'[^>]*data-open="changes"', html), "Stats | Proof | Changes"
    out = run_page(tmp_path, js(with_pages(base_state(), "proof")), [["[data-open]", {"open": "proof"}]])
    assert re.search(r'<button type="button" class="file" data-open="proof" title="proof.md">Proof', out["html"])
    assert out["requests"] == [viewer_open("proof")]


def test_page_wrapup_button_opens_its_page_as_it_is(tmp_path):
    """Wrapup is disabled until `mt artifact wrapup` registers a page, then opens that file, not the viewer."""
    html = run_page(tmp_path, js(base_state()))["html"]
    assert re.search(r'disabled title="not yet">Wrapup</button>', html)
    s = base_state()
    page = "/tasks/proj/2026-01-01-x/index.html"
    s["artifacts"].append(
        {"id": "wrapup", "hint": "~/tasks/x", "html": page, "cwd": "/tasks/proj/2026-01-01-x", "source": page,
         "command": None, "updated": 1300}
    )  # fmt: skip
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "wrapup"}]])
    args = {"html": page, "cwd": "/tasks/proj/2026-01-01-x", "javascript": True, "sizePercent": 85, "follow": True}
    assert out["requests"] == [["session.overlay.open", {"args": args}]]
    assert 'data-open="wrapup"' in out["html"]
    assert "target=" not in out["html"], "an agterm button, not a link"
    del s["artifacts"][-1]["cwd"]  # the page's directory is the fallback
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "wrapup"}]])
    assert out["requests"] == [["session.overlay.open", {"args": args}]]


def to_write_state(job: dict[str, Any] | None = None) -> dict[str, Any]:
    """A finished run whose Wrapup has no page yet: `mt done` gave it the command that writes one."""
    s = base_state(finished=1400, final_status="clean")
    s["artifacts"].append(
        {"id": "wrapup", "hint": "write the page (sonnet, effort low)", "html": None, "source": None,
         "command": "/usr/bin/python3 /skill/scripts/mt --run /state/run wrapup", "cwd": "/state/run", "updated": 0}
    )  # fmt: skip
    if job is not None:
        s["wrapup_job"] = job
    return s


def test_page_write_wrapup_runs_its_command_and_shows_the_job(tmp_path):
    out = run_page(tmp_path, js(to_write_state()), [["[data-open]", {"open": "wrapup"}]])
    assert 'data-open="wrapup" title="write the page (sonnet, effort low)">Write wrapup</button>' in out["html"]
    args = {"command": "/usr/bin/python3 /skill/scripts/mt --run /state/run wrapup", "cwd": "/state/run",
            "sizePercent": 90, "follow": True}  # fmt: skip
    assert out["requests"] == [["session.overlay.open", {"args": args}]]

    out = run_page(tmp_path, js(to_write_state({"status": "running", "pid": 7})), [["[data-open]", {"open": "wrapup"}]])
    assert '<button type="button" class="file" disabled title="writing the page">Wrapup<span class="live">writing…' in out["html"]
    assert out["requests"] == [], "a running job is not started twice"

    out = run_page(tmp_path, js(to_write_state({"status": "failed", "error": "claude exited 1"})))
    assert 'title="last attempt failed: claude exited 1">Write wrapup</button>' in out["html"]


def test_browser_write_wrapup_is_a_post_form_over_http_only(tmp_path):
    form = ('<form class="post" method="post" action="wrapup"><button type="submit" class="file" '
            'title="write the page (sonnet, effort low)">Write wrapup</button></form>')  # fmt: skip
    assert form in browser(tmp_path, to_write_state(), "http:")["html"]
    html = browser(tmp_path, to_write_state(), "file:")["html"]
    assert 'action="wrapup"' not in html and re.search(r'<button type="button" class="file" disabled [^>]*>Write wrapup', html)


def live_summary(**kw: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "format_ok": True,
        "stage": "verify",
        "stages": ["find", "synthesis", "verify"],
        "agents_done": 5,
        "agents": 7,
        "counts": {"critical": 1, "major": 3, "minor": 6},
        "activity": {"agent": "verify go-ask", "text": "Read mcps/go-ask/answer.go", "at": 2900.0},
        "updated": 2900.0,
    }
    s.update(kw)
    return s


def review_state(*rounds: dict[str, Any], review_html: str | None = None, **kw: Any) -> dict[str, Any]:
    """base_state in the review phase with these rounds; the review artifact as `mt review start` registers
    it (no page until `mt review result` writes review.md), or with review_html."""
    s = base_state(**kw)
    s["phases"][2].update(status="done", finished=2000)
    s["phases"][3].update(status="run", started=2000)
    s["review"] = list(rounds)
    s["artifacts"].append(
        {"id": "review", "hint": "revmux review rounds", "html": review_html, "source": "/state/run/review.md",
         "updated": 2600 if review_html else 0}
    )  # fmt: skip
    return s


def running_round(n: int = 1, **kw: Any) -> dict[str, Any]:
    r: dict[str, Any] = {"round": n, "run": f"0{n}-initial", "critical": 0, "major": 0, "minor": 0,
                         "milestone": "verify 1/2", "live": live_summary(), "started": 2700, "finished": None}  # fmt: skip
    r.update(kw)
    return r


def finished_round(n: int = 1, **kw: Any) -> dict[str, Any]:
    r: dict[str, Any] = {"round": n, "run": f"0{n}-initial", "critical": 0, "major": 2, "minor": 1, "verdict": "2 gating",
                         "milestone": "report ready", "live": live_summary(), "started": 2000, "finished": 2600,
                         "duration": 600}  # fmt: skip
    r.update(kw)
    return r


def review_button(html: str) -> str:
    m = re.search(r'<button type="button" class="file"[^>]*>Review.*?</button>', html)
    assert m, html
    return m.group(0)


def test_page_review_is_live_during_round_one_before_any_result(tmp_path):
    s = review_state(running_round(1))
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "review"}]])
    button = review_button(out["html"])
    assert button == (
        '<button type="button" class="file" data-open="review" title="revmux review rounds">'
        'Review<span class="live">live</span></button>'
    ), "enabled without a page while the round is live, marked live instead of its age"
    assert out["requests"] == [viewer_open("review")]
    assert out["html"].count('class="live-box"') == 1


def test_page_review_live_off_for_a_failed_or_older_round(tmp_path):
    enabled = '<button type="button" class="file" data-open="review" title="revmux review rounds">Review</button>'

    # round 1's wait failed: no result and no review.md page, not live, but the tab shows the failed round
    s = review_state(running_round(1, milestone="failed"))
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "review"}]])
    assert review_button(out["html"]) == enabled, "openable, no live badge and no age without a page"
    assert out["requests"] == [viewer_open("review")]
    assert "live-box" not in out["html"] and 'class="live"' not in out["html"]

    # an older round left without a result while the latest has one: the page opens, nothing is live
    s = review_state(running_round(1), finished_round(2), review_html="/state/run/artifacts/review.html")
    html = run_page(tmp_path, js(s))["html"]
    button = review_button(html)
    assert 'data-open="review"' in button and 'data-ago="2600"' in button, "its page's age, not live"
    assert "live-box" not in html and 'class="live"' not in html

    # the run ended with the round running: not live either, still openable
    s = review_state(running_round(1), finished=5000.0, now_kind="done", final_status="stopped")
    html = run_page(tmp_path, js(s))["html"]
    assert review_button(html) == enabled
    assert "live-box" not in html

    # with a page after the run: its time, not live
    s = review_state(finished_round(1), running_round(2), review_html="/state/run/artifacts/review.html",
                     finished=5000.0, now_kind="done", final_status="stopped")  # fmt: skip
    button = review_button(run_page(tmp_path, js(s))["html"])
    assert 'data-open="review"' in button and '<span class="ago">' in button and 'class="live"' not in button


def test_page_review_disabled_before_its_first_round(tmp_path):
    s = review_state()  # the artifact without a round: nothing for the tab to show
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "review"}]])
    assert (
        review_button(out["html"])
        == '<button type="button" class="file" disabled title="revmux review rounds">Review</button>'
    )
    assert out["requests"] == []
    s["artifacts"] = [a for a in s["artifacts"] if a["id"] != "review"]
    s["review"] = [running_round(1, milestone="failed")]  # a round, but no artifact entry: openable, no crash
    button = review_button(run_page(tmp_path, js(s))["html"])
    assert button == '<button type="button" class="file" data-open="review" title="">Review</button>'


def live_box(html: str) -> str:
    m = re.search(r'<div class="live-box">(.*?)</a></div></div>', html, re.DOTALL)
    assert m, html
    return m.group(1)


def test_page_compact_block_under_the_live_round(tmp_path):
    s = review_state(finished_round(1), running_round(2), review_html="/state/run/artifacts/review.html")
    s["review"][1]["live"]["activity"]["text"] = "<script>x</script> & more"
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "review"}]])
    html = out["html"]
    assert html.count('class="live-box"') == 1, "only the live round has the block"
    assert html.index("Round 1") < html.index("Round 2") < html.index('class="live-box"'), "under the live round's row"
    box = live_box(html)
    assert '<div class="steps"><b>find ✓</b> · <b>synthesis ✓</b> · <i>verify ●</i> · result</div>' in box
    assert '<span class="sev critical">1 critical</span> <span class="sev major">3 major</span> ' in box
    assert '<span class="sev minor">6 minor</span> <span class="agents">· 5 of 7 agents done</span>' in box
    assert "verify go-ask · &lt;script&gt;x&lt;/script&gt; &amp; more" in box and "<script>x" not in html
    assert box.endswith('<a class="open" data-open="review">Open live review')
    assert out["requests"] == [viewer_open("review")]
    assert 'Review<span class="live">live</span>' in html, "live wins over the page's age"


def test_page_compact_block_states(tmp_path):
    def box(**live: Any) -> str:
        r = running_round(1, live=live_summary(**live) if live else None)
        return live_box(run_page(tmp_path, js(review_state(r)))["html"])

    assert ">Starting revmux…<" in box(), "no summary before the first wait folds the events"
    assert ">Starting revmux…<" in box(stages=[], stage="", agents=0, agents_done=0, activity=None)
    every = box(agents_done=7, counts={"critical": 0, "major": 0, "minor": 0}, activity=None)
    assert "<b>find ✓</b> · <b>synthesis ✓</b> · <b>verify ✓</b> · result" in every, "all agents done: stage over"
    assert '<span class="none">no findings yet</span>' in every and 'class="last"' not in every
    mid = box(stage="find", stages=["find"], agents_done=1, agents=4)
    assert '<div class="steps"><i>find ●</i> · result</div>' in mid
    unread = box(format_ok=False)
    assert ">Live detail unavailable · verify 1/2<" in unread and "agents done" not in unread
    big = live_box(run_page(tmp_path, js(review_state(running_round(1, live={"truncated": True}))))["html"])
    assert ">Live detail unavailable · verify 1/2<" in big
    assert "Open live review" in big


def test_page_refused_open_shows_agterm_error_as_tooltip(tmp_path):
    s = with_pages(review_state(running_round(1)), "design")
    clicks = [["[data-open]", {"open": "design"}], ["[data-open]", {"open": "review"}]]
    out = run_page(tmp_path, js(s), clicks, reject="overlay already open")
    assert out["requests"] == [viewer_open("design"), viewer_open("review")]
    assert out["titles"] == ["overlay already open"] * 2, "the clicked element shows agterm's error"
    html = out["html"]
    assert re.search(r'data-open="design" title="overlay already open">Design', html), "kept through the re-render"
    assert 'data-open="review" title="overlay already open">Review' in html
    assert '<a class="open" data-open="review" title="overlay already open">Open live review</a>' in html
    assert 'data-open="plan" title="docs/plans/x.md"' in html, "a button that was not refused keeps its hint"
    assert html.count("overlay already open") == 3, "agterm's words only, nothing guessed about the slot"


def test_page_live_review_from_real_mt_state(mt, git_repo, tmp_path, monkeypatch):
    run = Path(json.loads(mt(*init_args(), cwd=git_repo).out)["state_dir"])
    assert mt("set", "revmux_task=session-store").code == 0
    round_dir = tmp_path / "round"
    round_dir.mkdir()
    r = mt("review", "start", "--round", "1", "--run", "01-initial", "--round-dir", str(round_dir))
    assert r.code == 0, r.err
    out = run_page(tmp_path, (run / "state.js").read_text(), [["[data-open]", {"open": "review"}]])
    assert 'Review<span class="live">live</span>' in out["html"], "live from mt review start, before any event"
    assert ">Starting revmux…<" in live_box(out["html"])
    assert out["requests"] == [viewer_open("review", str(run))]
    assert (run / "viewer-review.html").is_file(), "the page the button opens"

    shutil.copy(TESTS / "fixtures" / "events-round.jsonl", round_dir / "events.jsonl")
    monkeypatch.setattr(MT, "process_alive", lambda task, name: True)
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "running\n"
    box = live_box(run_page(tmp_path, (run / "state.js").read_text())["html"])
    assert "<b>find ✓</b> · <b>synthesis ✓</b> · <b>verify ✓</b> · result" in box
    assert "7 of 7 agents done" in box and "Open live review" in box


def test_page_renders_real_mt_state(mt, git_repo, isolate, tmp_path):
    r = mt(*init_args("Real </script> state"), cwd=git_repo)
    run = Path(json.loads(r.out)["state_dir"])
    assert mt("phase", "brainstorm", "--activity", "Reading").code == 0
    assert mt("assume", "x <y>", "--why", "z").code == 0
    assert mt("phase", "plan", "--skipped").code == 0
    html = run_page(tmp_path, (run / "state.js").read_text())["html"]
    assert "Real &lt;/script&gt; state" in html
    where = where_line(html)
    assert f"profile <code>{isolate.profile_dir.name}</code>" in where, "init stores profile_name in state.js"
    assert "autonomy <code>default</code>" in where
    assert "x &lt;y&gt;" in html and "Reading" in html
    assert 'class="phase skipped"' in html


# ---------------------------------------------------------------- the page in a browser (no window.agterm)


def browser(tmp_path: Path, s: dict[str, Any], protocol: str = "http:", **kw: Any) -> dict[str, Any]:
    return run_page(tmp_path, js(s), agterm=False, protocol=protocol, **kw)


def test_browser_file_buttons_are_links_to_the_viewer(tmp_path):
    s = with_pages(base_state(dashboard_pane="right"), "design", "plan", "stats")
    clicks = [["[data-open]", {"open": "plan"}], ["[data-close]", {}], ["[data-agent]", {}], ["[data-expand]", {}]]
    out = browser(tmp_path, s, clicks=clicks)
    html = out["html"]
    for tab, label in [("design", "Design"), ("plan", "Plan"), ("stats", "Stats")]:
        assert re.search(rf'<a class="file" href="viewer-{tab}.html" title="{tab}.md">{label}<', html), "same window"
    assert re.search(r'<button type="button" class="file" disabled title="not yet">Progress log</button>', html)
    assert re.search(r'<button type="button" class="file" disabled title="not yet">Proof</button>', html)
    assert "data-open=" not in html
    for gone in ("data-close", "data-expand", "data-agent", 'class="actions"'):
        assert gone not in html, gone
    assert '<a class="open" href="viewer-plan.html">plan.md</a>' in html, "the plan phase's link"
    assert "<a " in html and not re.search(r"<a [^>]*target=", html), (
        "the viewer links back, so it opens in the same window"
    )
    assert out["requests"] == [] and out["trees"] == 0, "nothing is sent and agterm is never polled"


CHANGES_FORM = re.compile(
    r'<form class="post" method="post" action="changes\?to=dashboard">'
    r'<button type="submit" class="file" title="([^"]*)">Changes</button></form>'
)


def test_browser_changes_is_a_post_form_over_http(tmp_path):
    for protocol in ("http:", "https:"):
        out = browser(tmp_path, base_state(), protocol, clicks=[["[data-open]", {"open": "changes"}]])
        assert CHANGES_FORM.findall(out["html"]) == ["plannotator review abc"], protocol
        assert out["requests"] == [], "the browser posts the form itself; nothing goes to agterm"
        assert any(str(src).startswith("changes.js?") for src in out["appended"]), "it asks mt serve for the session"


def review_link(port: int, host: str) -> str:
    return (
        f'<a class="file" href="http://{host}:{port}/" target="_blank" rel="noopener" '
        'title="plannotator review abc">Open review ↗</a>'
    )


@pytest.mark.parametrize(
    ("live", "host", "link"),
    [
        ({"port": 19432, "remote": False}, "127.0.0.1", True),
        ({"port": 19432, "remote": False}, "localhost", True),
        ({"port": 19432, "remote": True}, "10.0.0.2", True),
        # a local session listens on 127.0.0.1 only: from another host the form posts and mt serve says why
        ({"port": 19432, "remote": False}, "10.0.0.2", False),
        (None, "10.0.0.2", False),
    ],
)
def test_browser_changes_links_a_live_session_in_a_window_of_its_own(tmp_path, live, host, link):
    out = run_page(
        tmp_path, js(base_state()) + f"window.mtChanges({json.dumps(live)});\n", agterm=False, protocol="http:",
        hostname=host,
    )  # fmt: skip
    html = out["html"]
    if link:
        assert review_link(19432, host) in html
        assert "<form" not in html
    else:
        assert CHANGES_FORM.findall(html) == ["plannotator review abc"]
        assert "Open review" not in html


def test_changes_js_is_loaded_only_in_a_browser_over_http(tmp_path):
    for out in (browser(tmp_path, base_state(), "file:"), run_page(tmp_path, js(base_state()))):
        assert not any(str(src).startswith("changes.js") for src in out["appended"])


def test_browser_changes_disabled_without_a_command(tmp_path):
    s = base_state()
    s["artifacts"] = [a for a in s["artifacts"] if a["id"] != "changes"] + [
        {"id": "changes", "hint": "plannotator is not installed", "html": None, "command": None, "cwd": "/wt"}
    ]
    html = browser(tmp_path, s)["html"]
    assert "<form" not in html
    assert '<button type="button" class="file" disabled title="plannotator is not installed">Changes</button>' in html
    s["artifacts"] = [a for a in s["artifacts"] if a["id"] != "changes"]
    html = browser(tmp_path, s)["html"]
    assert "<form" not in html
    assert '<button type="button" class="file" disabled title="not yet">Changes</button>' in html


def test_browser_changes_not_drawn_under_file(tmp_path):
    html = browser(tmp_path, base_state(), "file:")["html"]
    assert ">Changes<" not in html and "<form" not in html, "no mt serve to post to"


def test_agterm_changes_runs_the_command_set_changes_wrote(tmp_path):
    # set_changes finds conftest's stub plannotator on PATH, so the artifact gets its command
    s = base_state()
    s["artifacts"] = [a for a in s["artifacts"] if a["id"] != "changes"]
    MT.set_changes(Path("/state/run"), s, "/wt", "abcdef0123456789")
    art = next(a for a in s["artifacts"] if a["id"] == "changes")
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "changes"}]])
    assert out["requests"] == [
        ["session.overlay.open", {"args": {"command": art["command"], "cwd": "/wt", "sizePercent": 90, "follow": True}}]
    ]
    assert art["command"].endswith("--run /state/run changes open --agterm")
    assert "<form" not in out["html"], "agterm keeps the command overlay"


RUNS_OPEN = [
    "session.overlay.open",
    {"args": {"html": "/state/index.html", "cwd": "/state", "javascript": True, "sizePercent": 85, "follow": True}},
]


def test_browser_all_runs_link_over_http(tmp_path):
    for protocol in ("http:", "https:"):
        where = where_line(browser(tmp_path, base_state(), protocol)["html"])
        assert '<span class="ctl"><a class="pagebtn" href="/">← All runs</a>' in where, "a page button, beside the theme"
        assert 'class="open"' not in where, "no longer a link in the run's details"
        assert "data-runs" not in where
    where = where_line(browser(tmp_path, base_state(state_dir=""), "http:")["html"])
    assert 'href="/">← All runs' in where, "over http(s) whatever the state_dir"


def test_browser_all_runs_link_under_file(tmp_path):
    where = where_line(browser(tmp_path, base_state(), "file:")["html"])
    assert '<span class="ctl"><a class="pagebtn" href="../index.html">← All runs</a>' in where, "the index beside the run dirs"
    assert "data-runs" not in where


def test_agterm_all_runs_entry(tmp_path):
    for protocol in ("http:", "file:"):
        where = where_line(run_page(tmp_path, js(base_state()), protocol=protocol)["html"])
        assert '<span class="ctl"><button type="button" class="pagebtn" data-runs="1">← All runs</button></span>' in where, protocol
        assert "href=" not in where


def test_all_runs_not_drawn_without_state_dir(tmp_path):
    assert "All runs" not in browser(tmp_path, base_state(state_dir=""), "file:")["html"]
    for protocol in ("http:", "file:"):
        assert "All runs" not in run_page(tmp_path, js(base_state(state_dir="")), protocol=protocol)["html"]


def test_agterm_all_runs_click_opens_the_index(tmp_path):
    for state_dir in ("/state/run", "/state/run/"):
        out = run_page(tmp_path, js(base_state(state_dir=state_dir)), [["[data-runs]", {"runs": "1"}]])
        assert out["requests"] == [RUNS_OPEN], state_dir
        assert out["titles"] == [""]
    out = browser(tmp_path, base_state(), "file:", clicks=[["[data-runs]", {"runs": "1"}]])
    assert out["requests"] == [], "a browser follows the link; the script sends nothing"
    out = run_page(tmp_path, js(base_state(state_dir="")), [["[data-runs]", {"runs": "1"}]])
    assert out["requests"] == [], "no root, no open"


def test_agterm_all_runs_refused_open_shows_agterm_error(tmp_path):
    out = run_page(tmp_path, js(base_state()), [["[data-runs]", {"runs": "1"}]], reject="overlay already open")
    assert out["requests"] == [RUNS_OPEN]
    assert out["titles"] == ["overlay already open"]
    where = where_line(out["html"])
    assert '<button type="button" class="pagebtn" data-runs="1" title="overlay already open">← All runs</button>' in where, "kept through re-render"


def test_agterm_dashboard_opened_from_the_index_acts_on_no_session(tmp_path):
    # the index's overlay loaded <run>/dashboard.html#all-runs: X would close the live run's split
    s = with_pages(base_state(dashboard_pane="right", created_split=True), "design", "plan")
    clicks = [["[data-close]", {}], ["[data-expand]", {}], ["[data-agent]", {}], ["[data-runs]", {"runs": "1"}]]
    out = run_page(tmp_path, js(s), clicks, tree=split_tree(False), hash="#all-runs")
    html = out["html"]
    assert out["requests"] == [] and out["trees"] == 0, "no request and no `tree` poll"
    for gone in ("data-close", "data-expand", "data-agent", "data-runs", 'class="actions"', "All runs", 'class="ctl"'):
        assert gone not in html, gone
    for tab in ("design", "plan", "changes"):
        assert f'data-open="{tab}"' in html, tab
    # its file buttons still open the viewer (agterm refuses them while the index's overlay is open)
    out = run_page(tmp_path, js(s), [["[data-open]", {"open": "plan"}]], hash="#all-runs")
    assert out["requests"] == [viewer_open("plan")]
    # any other hash: the full dashboard
    html = run_page(tmp_path, js(s), hash="#other")["html"]
    assert 'data-close="1"' in html and 'data-runs="1"' in html


def test_browser_dashboard_opened_from_the_index_draws_as_without_the_hash(tmp_path):
    s = base_state(dashboard_pane="right")
    for protocol in ("http:", "file:"):
        plain = browser(tmp_path, s, protocol)
        hashed = browser(tmp_path, s, protocol, hash="#all-runs")
        assert hashed["html"] == plain["html"], protocol
        assert "All runs" in hashed["html"], protocol


WRAPUP_PAGE = '/tasks/p "q"/<x>&y #1/index page.html'


def wrapup_state() -> dict[str, Any]:
    s = base_state()
    s["artifacts"].append(
        {"id": "wrapup", "hint": '~/tasks/"x"', "html": WRAPUP_PAGE, "source": WRAPUP_PAGE, "command": None, "updated": 1300}
    )  # fmt: skip
    return s


def wrapup_link(html: str, target: str = "") -> tuple[str, str]:
    m = re.search(rf'<a class="file" href="([^"]*)"{target} title="([^"]*)">Wrapup<', html)
    assert m, html
    return m.group(1), m.group(2)


def test_browser_wrapup_link_over_http_and_file(tmp_path):
    href, title = wrapup_link(browser(tmp_path, wrapup_state(), "http:")["html"])
    assert href == "wrapup/index%20page.html", "mt serve's wrapup/ route, by the page's file name"
    assert title == "~/tasks/&quot;x&quot;"
    href, _ = wrapup_link(browser(tmp_path, wrapup_state(), "file:")["html"], ' target="_blank"')
    assert href == "file:///tasks/p%20%22q%22/%3Cx%3E%26y%20%231/index%20page.html", "each segment encoded"


def test_browser_wrapup_opens_in_a_new_window_only_under_file(tmp_path):
    # over http(s) mt serve puts a way back into Wrapup's page; its file:// page has none
    s = with_pages(wrapup_state(), "design", "plan")

    def targets(html: str) -> list[tuple[str, str]]:
        return re.findall(r'<a [^>]*target="([^"]*)"[^>]*>([^<]*)<', html)

    for protocol in ("http:", "https:"):
        assert targets(browser(tmp_path, s, protocol)["html"]) == [], protocol
    assert targets(browser(tmp_path, s, "file:")["html"]) == [("_blank", "Wrapup")]


DASH_CUR = '<span class="file cur" aria-current="page">Dashboard</span>'


def files_row(html: str) -> list[str]:
    m = re.search(r'<nav class="files">(.*?)</nav>', html, re.DOTALL)
    assert m, html
    return re.findall(r'<(?:a|button|span) [^>]*class="file[^"]*"[^>]*>([^<]*)<', m.group(1))


def test_browser_menu_starts_with_the_dashboard_as_the_current_tab(tmp_path):
    s = with_pages(wrapup_state(), "design", "plan")
    for protocol in ("http:", "file:"):
        html = browser(tmp_path, s, protocol)["html"]
        assert f'<nav class="files">{DASH_CUR}' in html, protocol
        tabs = ["Dashboard", "Design", "Plan", "Progress log", "Review", "Stats", "Proof"]
        assert files_row(html)[: len(tabs)] == tabs, "the viewer's menu, the dashboard first"
    html = run_page(tmp_path, js(s))["html"]
    assert "Dashboard" not in html and 'class="file cur"' not in html, "agterm keeps its row"


def test_browser_proof_is_a_link_to_its_viewer_page_once_registered(tmp_path):
    s = with_pages(base_state(), "proof")
    for protocol in ("http:", "file:"):
        html = browser(tmp_path, s, protocol)["html"]
        assert '<a class="file" href="viewer-proof.html" title="proof.md">Proof<' in html, protocol
        row = files_row(html)
        assert row[row.index("Stats") + 1] == "Proof", protocol


def test_browser_open_live_review_is_a_link(tmp_path):
    s = review_state(running_round(1))
    out = browser(tmp_path, s, clicks=[["[data-open]", {"open": "review"}]])
    html = out["html"]
    assert '<a class="open" href="viewer-review.html">Open live review</a>' in html
    button = r'<a class="file" href="viewer-review.html" title="[^"]*">Review<span class="live">live</span></a>'
    assert re.search(button, html)
    assert out["requests"] == []


# ---------------------------------------------------------------- the theme toggle

TOGGLE = re.compile(r'<button type="button" class="theme" data-theme-cycle="1" title="[^"]*">Theme: (\w+)</button>')


def test_browser_draws_the_theme_toggle_at_the_end_of_the_where_line(tmp_path):
    for protocol in ("http:", "file:"):
        out = browser(tmp_path, base_state(), protocol, theme=True, stored="dark")
        where = where_line(out["html"])
        assert TOGGLE.findall(out["html"]) == ["dark"], protocol
        assert TOGGLE.search(where) and where.rstrip().endswith("</button></span>"), "the last page control"
        assert re.search(r'<span class="ctl"><a class="pagebtn" href="[^"]*">← All runs</a><button type="button" class="theme"', where), \
            "All runs, then the theme toggle, in one group"
        assert out["theme"] == "dark", "theme.js applied the stored choice"


def test_browser_theme_toggle_click_cycles_the_choice(tmp_path):
    out = browser(tmp_path, base_state(), theme=True, clicks=[["[data-theme-cycle]", {"themeCycle": "1"}]])
    assert out["stored"] == "light" and out["theme"] == "light", "auto → light, stored"
    assert out["requests"] == []


def test_agterm_draws_no_theme_toggle_and_keeps_its_markup(tmp_path):
    s = with_pages(base_state(dashboard_pane="right"), "design", "plan")
    plain = run_page(tmp_path, js(s), tree=split_tree(True))
    themed = run_page(tmp_path, js(s), tree=split_tree(True), theme=True, stored="dark")
    assert "data-theme-cycle" not in themed["html"]
    assert themed["html"] == plain["html"], "agterm's markup is unchanged with theme.js loaded"
    out = run_page(tmp_path, js(s), [["[data-theme-cycle]", {"themeCycle": "1"}]], theme=True)
    assert out["requests"] == [], "a stray toggle click sends nothing to agterm"


def test_browser_without_theme_js_draws_no_toggle(tmp_path):
    # a run started before theme.js: its copied page has no <script src="theme.js">, so no window.mtTheme
    out = browser(tmp_path, base_state(), clicks=[["[data-theme-cycle]", {"themeCycle": "1"}]])
    assert "data-theme-cycle" not in out["html"] and "Persist sessions" in out["html"]
    assert out["theme"] is None and out["stored"] is None
