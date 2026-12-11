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
from conftest import MT, commit, git, init_run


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
    # no serve.json: local mode, 127.0.0.1 only, also under SSH
    assert call["env"] == {
        "PLANNOTATOR_REMOTE": "0",
        "PLANNOTATOR_BROWSER": "none",
        "PLANNOTATOR_PORT": str(first["port"]),
    }
    assert first["remote"] is False and sess["remote"] is False
    assert os.path.realpath(call["cwd"]) == os.path.realpath(git_repo)

    second = MT.changes_ensure(run)
    assert second == {"port": first["port"], "pid": first["pid"], "reused": True, "remote": False}
    assert len(fake_plannotator.calls()) == 1
    # mt never writes state.json for a session
    assert "changes_taken" not in run_state(run)


def test_plannotator_gets_the_agent_path_when_an_overlay_opens_changes(
    mt, git_repo, fake_plannotator, monkeypatch, tmp_path
):
    """The Changes button runs in an agterm overlay with the GUI PATH; plannotator's guided review finds claude
    and codex only on the agent shell's PATH, which registering the button stored."""
    run = changes_run(mt, git_repo)
    agent_bin = tmp_path / "agent-bin"
    agent_bin.mkdir()
    monkeypatch.setenv("PATH", f"{agent_bin}{os.pathsep}{os.environ['PATH']}")
    r = mt("--run", str(run), "artifact", "changes", cwd=git_repo)
    assert r.code == 0, r.err

    monkeypatch.setenv("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    MT.changes_ensure(run)
    [call] = fake_plannotator.calls()
    dirs = call["path"].split(os.pathsep)
    assert dirs[0] == str(agent_bin)
    assert "/usr/bin" in dirs


@pytest.mark.parametrize(
    ("config", "remote"),
    [
        (None, False),
        ({"port": 8733}, False),
        ({"listen": ["127.0.0.1"]}, False),
        ({"listen": ["10.0.0.2"]}, True),
        ("{not json", False),
        ({"listen": ["0.0.0.0"]}, False),
    ],
)
def test_remote_mode_only_when_serve_json_lists_another_address(isolate, config, remote):
    path = isolate.config_home / "serve.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if config is not None:
        path.write_text(config if isinstance(config, str) else json.dumps(config))
    assert MT.changes_remote() is remote


def test_ensure_runs_remote_mode_on_a_port_free_on_every_interface(
    mt, git_repo, fake_plannotator, isolate, monkeypatch
):
    run = changes_run(mt, git_repo)
    isolate.config_home.mkdir(parents=True, exist_ok=True)
    (isolate.config_home / "serve.json").write_text(json.dumps({"listen": ["10.0.0.2"]}))
    probed: list[bool] = []
    real = MT.free_port

    def free_port(remote: bool = False) -> int:
        probed.append(remote)
        return real(remote)

    monkeypatch.setattr(MT, "free_port", free_port)
    got = MT.changes_ensure(run)
    assert got["remote"] is True and probed == [True]
    assert session(run)["remote"] is True
    [call] = fake_plannotator.calls()
    assert call["env"]["PLANNOTATOR_REMOTE"] == "1"
    # the reused session keeps its mode, whatever serve.json says now
    (isolate.config_home / "serve.json").unlink()
    assert MT.changes_ensure(run) == {**got, "reused": True}


def test_free_port_probes_the_address_plannotator_binds(monkeypatch):
    bound: list[tuple[str, int]] = []
    real = MT.socket.socket

    class Recording(real):  # type: ignore[misc, valid-type]
        def bind(self, addr: Any) -> None:
            bound.append(addr)
            super().bind(addr)

    monkeypatch.setattr(MT.socket, "socket", Recording)
    MT.free_port()
    MT.free_port(True)
    assert bound == [("127.0.0.1", 0), ("0.0.0.0", 0)]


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


def finished_run(mt: Callable[..., Any], repo: Path, **kw: Any) -> tuple[Path, str]:
    """A run on repo that committed new.txt after review_base, stamped reviewed/verified and finished; its tree
    is gone (toplevel names a removed worktree; the main checkout is repo). Returns (run, the reviewed sha)."""
    run = changes_run(mt, repo)
    (repo / "new.txt").write_text("hello from the run\n")
    head = commit(repo, "the run's change")
    r = mt("--run", str(run), "done", "--status", "stopped", cwd=repo)
    assert r.code == 0, r.err
    edit_state(run, **{"reviewed_sha": head, "verified_sha": head, "toplevel": str(repo.parent / "gone"), **kw})
    return run, head


def test_a_finished_run_shows_its_diff_read_only_from_the_main_checkout(mt, git_repo, fake_plannotator):
    run, head = finished_run(mt, git_repo)
    base = MT.load(run)["review_base"]
    first = MT.changes_ensure(run)
    assert first["reused"] is False
    patch = MT.changes_patch_path(run)
    text = patch.read_text()
    assert text == git(git_repo, "diff", base, head) + "\n"
    assert "+hello from the run" in text
    sess = session(run)
    assert sess is not None and sess["pid"] == first["pid"] and sess["patch"] == str(patch)
    [call] = fake_plannotator.calls()
    assert call["argv"] == [
        str(fake_plannotator.path),
        "review",
        "--patch-file",
        str(patch),
        "--no-git-remote-check",
        "--json",
        "--title",
        "make-task: Session store (finished)",
    ]
    assert os.path.realpath(call["cwd"]) == os.path.realpath(MT.changes_dir(run))
    assert MT.changes_ensure(run) == {**first, "reused": True}
    assert len(fake_plannotator.calls()) == 1

    # the decision reaches no agent: a log line, never a reviews/ record `changes take` would hand over
    fake_plannotator.decide(first["pid"], json.dumps({"decision": "annotated", "message": "fix it"}))
    assert wait_for(lambda: session(run) is None), log_text(run)
    assert wait_for(lambda: "not handed to the agent" in log_text(run)), log_text(run)
    assert reviews(run) == []


def test_closing_a_finished_runs_session_records_nothing(mt, git_repo, fake_plannotator):
    run, _ = finished_run(mt, git_repo)
    MT.changes_ensure(run)
    r = mt("--run", str(run), "changes", "close", cwd=git_repo)
    assert r.code == 0, r.err
    assert json.loads(r.out) == {"closed": True}
    assert wait_for(lambda: "(finished run): exited" in log_text(run)), log_text(run)
    assert reviews(run) == []
    assert not MT.changes_closing_path(run).exists()


def test_a_finished_run_falls_back_to_reviewed_sha(mt, git_repo, fake_plannotator):
    run, _ = finished_run(mt, git_repo, verified_sha=None)
    MT.changes_ensure(run)
    assert "+hello from the run" in MT.changes_patch_path(run).read_text()


def test_a_live_session_of_a_finished_run_is_replaced_by_a_read_only_one(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    live = MT.changes_ensure(run)
    (git_repo / "new.txt").write_text("x\n")
    head = commit(git_repo, "change")
    edit_state(run, finished=time.time(), reviewed_sha=head)
    again = MT.changes_ensure(run)
    assert again["reused"] is False and again["pid"] != live["pid"]
    assert session(run)["patch"] == str(MT.changes_patch_path(run))


@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"verified_sha": None, "reviewed_sha": None}, "finished without a reviewed commit"),
        ({"verified_sha": "0" * 40}, "commits are gone"),
        ({"review_base": "f" * 40}, "commits are gone"),
        ({"main_checkout": "/nonexistent/checkout"}, "main checkout is gone"),
    ],
)
def test_a_finished_run_without_its_commits_is_refused(mt, git_repo, monkeypatch, kw, match):
    run, _ = finished_run(mt, git_repo, **kw)
    monkeypatch.setattr(MT, "changes_spawn", lambda *a, **k: pytest.fail("started a session"))
    with pytest.raises(MT.MtError, match=match):
        MT.changes_ensure(run)
    assert session(run) is None


def test_a_finished_run_that_changed_nothing_is_refused(mt, git_repo, monkeypatch):
    run, _ = finished_run(mt, git_repo)
    edit_state(run, verified_sha=MT.load(run)["review_base"])
    monkeypatch.setattr(MT, "changes_spawn", lambda *a, **k: pytest.fail("started a session"))
    with pytest.raises(MT.MtError, match="the run's diff is empty"):
        MT.changes_ensure(run)


def test_ensure_refuses_a_missing_plannotator(mt, git_repo, monkeypatch):
    run = changes_run(mt, git_repo)
    edit_state(run, plannotator=None)  # init stored the stub's path; this run found none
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
    monkeypatch.setattr(MT, "changes_spawn", lambda run, port, remote=False, patch=None: Silent())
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


# ---------------------------------------------------------------- open


def overlay_calls(isolate: Any) -> list[list[str]]:
    return [c for c in isolate.agterm_calls() if c[:3] == ["session", "overlay", "open"]]


def test_open_prints_the_url_and_reuses_the_session(mt, git_repo, fake_plannotator, isolate):
    run = changes_run(mt, git_repo)
    r = mt("--run", str(run), "changes", "open")
    assert r.code == 0, r.err
    got = r.json()
    assert list(got) == ["url", "port", "pid", "reused", "remote"]
    assert got["url"] == f"http://127.0.0.1:{got['port']}/"
    assert got["reused"] is False and got["pid"] == session(run)["pid"]
    again = mt("--run", str(run), "changes", "open").json()
    assert again == {**got, "reused": True}
    assert isolate.agterm_calls() == []  # without --agterm nothing opens


def test_open_agterm_opens_a_companion_page_on_the_overlay_session(
    mt, git_repo, fake_plannotator, isolate, monkeypatch
):
    run = changes_run(mt, git_repo)
    edit_state(run, agterm_session="RUN-SESSION")
    monkeypatch.setenv("AGTERM_SESSION_ID", "INDEX-SESSION")
    r = mt("--run", str(run), "changes", "open", "--agterm")
    assert r.code == 0, r.err
    url = r.json()["url"]
    assert overlay_calls(isolate) == [
        ["session", "overlay", "open", "--url", url, "--companion", "--js", "--follow", "--target", "INDEX-SESSION"]
    ]


def test_open_agterm_falls_back_to_the_runs_agterm_session(mt, git_repo, fake_plannotator, isolate):
    run = changes_run(mt, git_repo)
    edit_state(run, agterm_session="RUN-SESSION")
    r = mt("--run", str(run), "changes", "open", "--agterm")
    assert r.code == 0, r.err
    [call] = overlay_calls(isolate)
    assert call[4] == r.json()["url"] and "--companion" in call
    assert call[-2:] == ["--target", "RUN-SESSION"]


def test_a_failing_open_agterm_exits_1_with_the_message(mt, git_repo, fake_plannotator, isolate, monkeypatch):
    run = changes_run(mt, git_repo)
    monkeypatch.setenv("AGTERM_SESSION_ID", "S1")
    monkeypatch.setenv("FAKE_AGTERMCTL_FAIL", "session overlay open")
    r = mt("--run", str(run), "changes", "open", "--agterm")
    assert r.code == 1
    assert "agtermctl session overlay open failed" in r.err
    assert "forced failure" in r.err


def test_open_agterm_without_a_session_or_review_base_exits_1(mt, git_repo, fake_plannotator, isolate):
    run = changes_run(mt, git_repo)
    r = mt("--run", str(run), "changes", "open", "--agterm")
    assert r.code == 1
    assert "no agterm session" in r.err
    bare = init_run(mt, git_repo, title="No base")
    r = mt("--run", str(bare), "changes", "open", "--agterm")
    assert r.code == 1 and "no changes yet" in r.err
    assert overlay_calls(isolate) == []


def test_a_failing_open_agterm_waits_for_enter_on_a_tty(mt, git_repo, monkeypatch):
    run = init_run(mt, git_repo)  # no review_base: fails before any start
    prompts: list[str] = []

    class Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(MT.sys, "stdin", Tty())
    monkeypatch.setattr("builtins.input", lambda prompt="": prompts.append(prompt) or "")
    r = mt("--run", str(run), "changes", "open", "--agterm")
    assert r.code == 1 and "no changes yet" in r.err
    assert prompts == ["press Enter to close"]


def test_a_failing_open_without_agterm_is_an_ordinary_error(mt, git_repo, monkeypatch):
    run = init_run(mt, git_repo)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("open without --agterm never waits"))
    r = mt("--run", str(run), "changes", "open")
    assert r.code == 1 and "mt: error: no changes yet" in r.err


# ---------------------------------------------------------------- close


def test_close_ends_a_live_session_with_a_closed_by_the_run_record(mt, git_repo, fake_plannotator):
    run = changes_run(mt, git_repo)
    got = MT.changes_ensure(run)
    r = mt("--run", str(run), "changes", "close")
    assert r.code == 0, r.err
    assert r.json() == {"closed": True}
    assert session(run) is None
    assert wait_for(lambda: not MT.pid_alive(got["pid"]))
    [rec] = reviews(run)
    assert rec["decision"] == "ended" and rec["reason"] == "closed by the run"
    assert not MT.changes_closing_path(run).exists()


def test_close_without_a_session_prints_closed_false(mt, git_repo):
    run = changes_run(mt, git_repo)
    r = mt("--run", str(run), "changes", "close")
    assert r.code == 0, r.err
    assert r.json() == {"closed": False}
    assert not MT.changes_dir(run).exists()


def test_close_never_signals_a_pid_that_is_not_plannotator(mt, git_repo):
    run = changes_run(mt, git_repo)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        MT.changes_dir(run).mkdir()
        MT.changes_session_path(run).write_text(json.dumps({"pid": sleeper.pid, "port": MT.free_port()}))
        r = mt("--run", str(run), "changes", "close")
        assert r.code == 0 and r.json() == {"closed": False}
        assert sleeper.poll() is None
        assert not MT.changes_closing_path(run).exists()
    finally:
        sleeper.kill()
        sleeper.wait()


def test_close_warns_when_the_session_outlives_the_wait(mt, git_repo, fake_plannotator, monkeypatch):
    run = changes_run(mt, git_repo)
    monkeypatch.setenv("FAKE_PLANNOTATOR_IGNORE_TERM", "1")
    got = MT.changes_ensure(run)
    assert wait_for(lambda: fake_plannotator.calls())  # its handler is set
    monkeypatch.setattr(MT, "CHANGES_CLOSE_WAIT", 0.3)
    r = mt("--run", str(run), "changes", "close")
    assert r.code == 0
    assert r.json() == {"closed": False}
    assert "still names pid" in r.err
    assert MT.changes_closing_path(run).read_text().strip() == str(got["pid"])


# ---------------------------------------------------------------- take


def test_take_returns_each_record_once_oldest_first_with_events(mt, git_repo, run_state):
    run = changes_run(mt, git_repo)
    state = MT.load(run)
    assert "changes_taken" not in state  # an old state: the key is missing
    first = MT.write_changes_review(run, {"decision": "annotated", "message": "rename x", "finished": 1.0})
    second = MT.write_changes_review(
        run, {"decision": "ended", "message": "", "reason": "worktree removed", "finished": 2.0}
    )
    r = mt("--run", str(run), "changes", "take")
    assert r.code == 0, r.err
    assert r.json() == {
        "reviews": [
            {"file": first.name, "decision": "annotated", "message": "rename x", "reason": None, "finished": 1.0},
            {"file": second.name, "decision": "ended", "message": "", "reason": "worktree removed", "finished": 2.0},
        ]
    }
    state = run_state(run)
    assert state["changes_taken"] == [first.name, second.name]
    texts = [e["text"] for e in state["events"]]
    assert texts[-2:] == ["Changes: user annotations taken", "Changes: session ended (worktree removed)"]

    again = mt("--run", str(run), "changes", "take")
    assert again.json() == {"reviews": []}
    assert run_state(run)["events"] == state["events"]

    third = MT.write_changes_review(run, {"decision": "approved", "message": "", "finished": 3.0})
    fourth = MT.write_changes_review(run, {"decision": "dismissed", "message": "", "finished": 4.0})
    got = mt("--run", str(run), "changes", "take").json()["reviews"]
    assert [x["file"] for x in got] == [third.name, fourth.name]
    texts = [e["text"] for e in run_state(run)["events"]]
    assert texts[-2:] == ["Changes: user approved", "Changes: dismissed"]


def test_taken_user_findings_stay_open_in_state_until_a_fixer_checkpoint_ends(mt, git_repo, run_state):
    run = changes_run(mt, git_repo)
    annotated = MT.write_changes_review(run, {"decision": "annotated", "message": "rename x", "finished": 1.0})
    for rec in (
        {"decision": "annotated", "message": ""},
        {"decision": "approved", "message": "looks good"},
        {"decision": "dismissed", "message": ""},
        {"decision": "ended", "message": "", "reason": "closed by the run"},
    ):
        MT.write_changes_review(run, rec)
    assert mt("--run", str(run), "status").json()["changes_open"] == []
    assert len(mt("--run", str(run), "changes", "take").json()["reviews"]) == 5
    assert run_state(run)["changes_open"] == [annotated.name]
    # a compact loses the agent's memory, not the state: status still names it, a second take does not
    assert mt("--run", str(run), "status").json()["changes_open"] == [annotated.name]
    assert mt("--run", str(run), "changes", "take").json() == {"reviews": []}
    assert run_state(run)["changes_open"] == [annotated.name]

    # another checkpoint, or a fixer begun and not ended, leaves it open
    for args in (("begin", "exec.task.1"), ("end", "exec.task.1"), ("begin", "review.fix.1")):
        assert mt("--run", str(run), "checkpoint", *args).code == 0
    assert run_state(run)["changes_open"] == [annotated.name]
    later = MT.write_changes_review(run, {"decision": "annotated", "message": "and y", "finished": 2.0})
    mt("--run", str(run), "changes", "take")
    assert run_state(run)["changes_open"] == [annotated.name, later.name]
    assert mt("--run", str(run), "checkpoint", "end", "review.fix.1").code == 0
    assert mt("--run", str(run), "status").json()["changes_open"] == []

    # ending an already ended fixer key again does not drop a finding taken since
    third = MT.write_changes_review(run, {"decision": "annotated", "message": "z", "finished": 3.0})
    mt("--run", str(run), "changes", "take")
    assert mt("--run", str(run), "checkpoint", "end", "review.fix.1", "--result", "ok").code == 0
    assert run_state(run)["changes_open"] == [third.name]
    for args in (("begin", "review.fix.leftovers"), ("end", "review.fix.leftovers")):
        assert mt("--run", str(run), "checkpoint", *args).code == 0
    assert "changes_open" not in run_state(run)


def test_take_with_no_reviews_prints_an_empty_list(mt, git_repo, run_state):
    run = changes_run(mt, git_repo)
    before = run_state(run)
    r = mt("--run", str(run), "changes", "take")
    assert r.code == 0, r.err
    assert r.json() == {"reviews": []}
    assert run_state(run) == before


def test_take_skips_an_unreadable_record_with_a_warning(mt, git_repo, run_state):
    run = changes_run(mt, git_repo)
    MT.changes_reviews_dir(run).mkdir(parents=True)
    (MT.changes_reviews_dir(run) / "20260101T000000.000000Z.json").write_text("{not json")
    good = MT.write_changes_review(run, {"decision": "approved", "message": "", "finished": 1.0})
    r = mt("--run", str(run), "changes", "take")
    assert r.code == 0
    assert [x["file"] for x in r.json()["reviews"]] == [good.name]
    assert "unreadable" in r.err
    assert run_state(run)["changes_taken"] == [good.name]
