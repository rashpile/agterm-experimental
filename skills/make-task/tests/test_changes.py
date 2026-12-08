"""The Changes session: changes_ensure and `mt changes supervise` against the fake plannotator (conftest's
fake_plannotator). Supervisors changes_ensure starts are real detached processes, SIGKILLed with their group when
the test ends (conftest's changes_supervisors); timing cases run changes_supervise in a thread with the constants
made small. No test reaches the user's plannotator: the autouse stub on PATH fails loudly."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, git, init_run


def wait_for(cond: Callable[[], Any], timeout: float = 10.0) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = cond()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(0.05)


def changes_run(mt: Callable[..., Any], repo: Path) -> Path:
    """A run on repo with review_base set to HEAD."""
    run = init_run(mt, repo)
    r = mt("--run", str(run), "head", "review_base", cwd=repo)
    assert r.code == 0, r.err
    return run


def edit_state(run: Path, **kw: Any) -> None:
    state = MT.load(run)
    state.update(kw)
    MT.save(run, state)


def session(run: Path) -> dict[str, Any] | None:
    return MT.read_changes_session(run)


def reviews(run: Path) -> list[dict[str, Any]]:
    d = MT.changes_reviews_dir(run)
    return [json.loads(p.read_text()) for p in sorted(d.glob("*.json"))] if d.is_dir() else []


def log_text(run: Path) -> str:
    path = MT.changes_log_path(run)
    return path.read_text() if path.exists() else ""


def plain_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """PATH with git and the system dirs only: no plannotator, not even the stub."""
    dirs = [os.path.dirname(shutil.which("git") or "/usr/bin/git"), "/usr/bin", "/bin"]
    path = os.pathsep.join(dict.fromkeys(dirs))
    assert shutil.which("plannotator", path=path) is None
    monkeypatch.setenv("PATH", path)


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MT, "CHANGES_TREE_POLL", 0.1)
    monkeypatch.setattr(MT, "CHANGES_KILL_WAIT", 1.0)
    monkeypatch.setattr(MT, "CHANGES_END_LOCK_WAIT", 0.2)


def supervise_in_thread(run: Path) -> tuple[threading.Thread, int]:
    port = MT.free_port()
    t = threading.Thread(target=MT.changes_supervise, args=(run, port), daemon=True)
    t.start()
    assert wait_for(lambda: session(run)), log_text(run)
    return t, port


# ---------------------------------------------------------------- start and reuse


def test_ensure_starts_a_session_and_a_second_call_reuses_it(mt, git_repo, fake_plannotator, run_state):
    run = changes_run(mt, git_repo)
    base = run_state(run)["review_base"]
    first = MT.changes_ensure(run)
    assert first["reused"] is False
    sess = session(run)
    assert sess is not None
    assert sess["pid"] == first["pid"] and sess["port"] == first["port"]
    assert sess["base"] == base and sess["toplevel"] == str(git_repo)
    assert MT.port_answers(first["port"])

    [call] = fake_plannotator.calls()
    assert call["pid"] == first["pid"]
    assert call["argv"] == [
        str(fake_plannotator.path),
        "review",
        str(git_repo),
        "--base",
        base,
        "--no-git-remote-check",
        "--json",
        "--title",
        "make-task: Session store",
    ]
    assert call["env"] == {
        "PLANNOTATOR_REMOTE": "1",
        "PLANNOTATOR_BROWSER": "none",
        "PLANNOTATOR_PORT": str(first["port"]),
    }
    assert os.path.realpath(call["cwd"]) == os.path.realpath(git_repo)

    second = MT.changes_ensure(run)
    assert second == {"port": first["port"], "pid": first["pid"], "reused": True}
    assert len(fake_plannotator.calls()) == 1
    # mt never writes state.json for a session
    assert "changes_taken" not in run_state(run)


def test_concurrent_ensures_start_one_session(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    results: list[dict[str, Any]] = []
    barrier = threading.Barrier(2)

    def ensure() -> None:
        barrier.wait()
        results.append(MT.changes_ensure(run))

    threads = [threading.Thread(target=ensure) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(results) == 2
    assert {r["port"] for r in results} == {results[0]["port"]}
    assert sorted(r["reused"] for r in results) == [False, True]
    assert len(fake_plannotator.calls()) == 1


def test_a_dead_pid_in_session_json_starts_a_new_session(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    dead = subprocess.Popen(["true"])
    dead.wait()
    MT.changes_dir(run).mkdir()
    MT.changes_session_path(run).write_text(json.dumps({"pid": dead.pid, "port": MT.free_port()}))
    # a closing marker naming no live session goes before the start
    MT.changes_closing_path(run).write_text(str(dead.pid))
    got = MT.changes_ensure(run)
    assert got["reused"] is False and got["pid"] != dead.pid
    assert session(run)["pid"] == got["pid"]
    assert not MT.changes_closing_path(run).exists()
    assert len(fake_plannotator.calls()) == 1


def test_a_live_pid_on_a_silent_port_is_ended_before_a_new_start(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    env = {**os.environ, "FAKE_PLANNOTATOR_SILENT": "1", "PLANNOTATOR_PORT": "0"}
    silent = subprocess.Popen([str(fake_plannotator.path), "review"], env=env)
    try:
        assert wait_for(lambda: fake_plannotator.calls())
        assert MT.is_plannotator(silent.pid)
        MT.changes_dir(run).mkdir()
        MT.changes_session_path(run).write_text(json.dumps({"pid": silent.pid, "port": MT.free_port()}))
        got = MT.changes_ensure(run)
        assert silent.wait(timeout=5) is not None
        assert got["reused"] is False and got["pid"] != silent.pid
        assert len(fake_plannotator.calls()) == 2
        assert "does not answer" in log_text(run)
    finally:
        if silent.poll() is None:
            silent.kill()
            silent.wait()


def test_is_plannotator_names_only_plannotator_processes():
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        assert MT.is_plannotator(sleeper.pid) is False
    finally:
        sleeper.kill()
        sleeper.wait()
    assert MT.is_plannotator(sleeper.pid) is False  # gone


def test_the_stored_path_is_used_when_path_lacks_plannotator(mt, git_repo, fake_plannotator, monkeypatch):
    run = changes_run(mt, git_repo)
    edit_state(run, plannotator=str(fake_plannotator.path))
    plain_path(monkeypatch)
    got = MT.changes_ensure(run)
    assert got["reused"] is False
    [call] = fake_plannotator.calls()
    assert call["argv"][0] == str(fake_plannotator.path)


def test_a_stored_path_that_is_gone_falls_back_to_path(mt, git_repo, fake_plannotator, isolate):
    run = changes_run(mt, git_repo)
    edit_state(run, plannotator=str(isolate.tmp / "nowhere" / "plannotator"))
    assert MT.plannotator_bin(MT.load(run)) == str(fake_plannotator.path)


# ---------------------------------------------------------------- errors


def test_ensure_refuses_a_run_without_review_base(mt, git_repo):
    run = init_run(mt, git_repo)
    with pytest.raises(MT.MtError, match="no changes yet"):
        MT.changes_ensure(run)


def test_ensure_refuses_a_missing_tree(mt, git_repo, isolate):
    run = changes_run(mt, git_repo)
    edit_state(run, toplevel=str(isolate.tmp / "removed-worktree"))
    with pytest.raises(MT.MtError, match="the run's tree is gone"):
        MT.changes_ensure(run)


def test_ensure_refuses_a_missing_plannotator(mt, git_repo, monkeypatch):
    run = changes_run(mt, git_repo)
    plain_path(monkeypatch)
    with pytest.raises(MT.MtError, match="plannotator is not installed"):
        MT.changes_ensure(run)


def test_start_timeout_names_the_log(mt, git_repo, monkeypatch):
    run = changes_run(mt, git_repo)

    class Silent:
        pid = None

        def poll(self) -> None:
            return None

    monkeypatch.setattr(MT, "CHANGES_START_WAIT", 0.3)
    monkeypatch.setattr(MT, "changes_spawn", lambda run, port: Silent())
    with pytest.raises(MT.MtError, match=r"did not answer on port \d+ within 0\.3 s; see .*plannotator\.log"):
        MT.changes_ensure(run)


def test_a_plannotator_that_exits_at_once_is_an_error_naming_the_log(mt, git_repo):
    # the autouse stub: exits 1 at once
    run = changes_run(mt, git_repo)
    with pytest.raises(MT.MtError, match=r"exited before it answered; see .*plannotator\.log"):
        MT.changes_ensure(run)
    assert "real plannotator reached from a test" in log_text(run)
    assert "without a decision" in log_text(run)
    assert session(run) is None
    assert reviews(run) == []


# ---------------------------------------------------------------- endings


def test_a_decision_becomes_a_review_record_and_the_session_goes(mt, git_repo, fake_plannotator, run_state):
    run = changes_run(mt, git_repo)
    got = MT.changes_ensure(run)
    fake_plannotator.decide(got["pid"], "listening\n" + json.dumps({"decision": "annotated", "message": "rename x"}))
    assert wait_for(lambda: reviews(run) and session(run) is None), log_text(run)
    [rec] = reviews(run)
    assert rec["decision"] == "annotated" and rec["message"] == "rename x"
    assert "reason" not in rec
    assert rec["base"] == run_state(run)["review_base"]
    assert rec["head"] == git(git_repo, "rev-parse", "HEAD")
    assert rec["started"] <= rec["finished"]
    [name] = [p.name for p in MT.changes_reviews_dir(run).iterdir()]
    assert name.endswith("Z.json") and "T" in name


def test_output_without_a_decision_is_logged_without_a_record(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    got = MT.changes_ensure(run)
    fake_plannotator.decide(got["pid"], '{"decision": "maybe", "message": "x"}\nnot json\n')
    assert wait_for(lambda: session(run) is None)
    assert reviews(run) == []
    assert wait_for(lambda: "exited 0 without a decision" in log_text(run))


def test_deleting_the_tree_ends_plannotator_with_a_record(mt, git_repo, fake_plannotator, fast):
    run = changes_run(mt, git_repo)
    t, _ = supervise_in_thread(run)
    pid = session(run)["pid"]
    assert wait_for(lambda: fake_plannotator.calls())  # running in the tree
    shutil.rmtree(git_repo)
    t.join(10)
    assert not t.is_alive()
    [rec] = reviews(run)
    assert rec["decision"] == "ended" and rec["reason"] == "worktree removed" and rec["message"] == ""
    assert rec["head"] is None
    assert not MT.pid_alive(pid)
    assert session(run) is None


def test_a_plannotator_ignoring_sigterm_is_killed_when_the_tree_goes(
    mt, git_repo, fake_plannotator, fast, monkeypatch
):
    run = changes_run(mt, git_repo)
    monkeypatch.setenv("FAKE_PLANNOTATOR_IGNORE_TERM", "1")
    t, _ = supervise_in_thread(run)
    pid = session(run)["pid"]
    assert wait_for(lambda: fake_plannotator.calls())  # its handler is set
    shutil.rmtree(git_repo)
    t.join(10)
    assert not t.is_alive()
    assert not MT.pid_alive(pid)
    assert [r["reason"] for r in reviews(run)] == ["worktree removed"]


def test_a_plannotator_that_exits_after_the_tree_went_gets_the_tree_record(
    mt, git_repo, fake_plannotator, fast, monkeypatch
):
    # it ends on its own (a removed cwd breaks it) before the supervisor's next tree check
    monkeypatch.setattr(MT, "CHANGES_TREE_POLL", 30.0)
    run = changes_run(mt, git_repo)
    t, _ = supervise_in_thread(run)
    pid = session(run)["pid"]
    assert wait_for(lambda: fake_plannotator.calls())
    shutil.rmtree(git_repo)
    fake_plannotator.crash(pid)
    t.join(10)
    assert not t.is_alive()
    assert [r["reason"] for r in reviews(run)] == ["worktree removed"]


def test_a_leftover_closing_marker_for_another_pid_does_not_label_a_crash(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    got = MT.changes_ensure(run)
    MT.changes_closing_path(run).write_text("999999")
    fake_plannotator.crash(got["pid"])
    assert wait_for(lambda: session(run) is None)
    assert reviews(run) == []
    assert MT.changes_closing_path(run).read_text() == "999999"
    assert wait_for(lambda: "exited 3 without a decision" in log_text(run))


def test_a_closing_marker_naming_the_pid_records_closed_by_the_run(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    got = MT.changes_ensure(run)
    MT.changes_closing_path(run).write_text(str(got["pid"]))
    os.kill(got["pid"], signal.SIGTERM)
    assert wait_for(lambda: reviews(run) and session(run) is None), log_text(run)
    [rec] = reviews(run)
    assert rec["decision"] == "ended" and rec["reason"] == "closed by the run"
    assert not MT.changes_closing_path(run).exists()


def test_sigterm_to_the_supervisor_ends_plannotator_without_a_record(
    mt, git_repo, fake_plannotator, changes_supervisors
):
    run = changes_run(mt, git_repo)
    got = MT.changes_ensure(run)
    [sup] = changes_supervisors
    sup.send_signal(signal.SIGTERM)
    assert sup.wait(timeout=10) == 0
    assert wait_for(lambda: not MT.pid_alive(got["pid"]))
    assert session(run) is None
    assert reviews(run) == []
    assert "supervisor stopped" in log_text(run)


def test_parse_decision_takes_the_whole_text_or_the_last_record_line():
    rec = {"decision": "approved", "message": ""}
    assert MT.parse_decision(json.dumps(rec, indent=2).encode()) == rec
    assert MT.parse_decision(b"starting\n" + json.dumps(rec).encode() + b"\n") == rec
    assert MT.parse_decision(b'{"decision": "approved"}') is None
    assert MT.parse_decision(b"") is None
