"""`mt watch`: the text dashboard. watch_frame on state fixtures, `watch --once` on a run dir, and the redraw loop
with a fake clock (time.sleep and time.monotonic replaced; KeyboardInterrupt on a set tick). No server runs: the
probe is monkeypatched or finds nothing."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import MT

NOW = 1065.0


def phase(pid: str, status: str = "pending", started: float | None = None, finished: float | None = None) -> dict:
    label = dict(MT.PHASES)[pid]
    return {"id": pid, "label": label, "status": status, "started": started, "finished": finished, "note": ""}


def brainstorm_state(**kw: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "title": "Persist sessions",
        "repo": "~/workspace/api",
        "branch": "session-store",
        "worktree": True,
        "started": 1000.0,
        "finished": None,
        "final_status": None,
        "error": None,
        "activity": "Brainstorming",
        "now_kind": "",
        "phases": [phase("brainstorm", "run", 1000.0), *(phase(p) for p in ("plan", "exec", "review", "finalize"))],
        "tasks": [],
        "review": [],
        "unresolved": [],
        "deferred": [],
        "progress_path": None,
    }
    s.update(kw)
    return s


def exec_state(**kw: Any) -> dict[str, Any]:
    tasks = [
        {"n": n, "title": f"Step {n}", "status": st, "done": 1, "total": 1}
        for n, st in ((1, "done"), (2, "done"), (3, "run"), (4, "pending"), (5, "pending"))
    ]
    tasks[2]["title"] = "Repository layer"
    return brainstorm_state(
        activity="Task 3 · Repository layer",
        phases=[
            phase("brainstorm", "done", 400.0, 500.0),
            phase("plan", "done", 500.0, 620.0),
            phase("exec", "run", 620.0),
            phase("review"),
            phase("finalize"),
        ],
        tasks=tasks,
        **kw,
    )


def review_state(**kw: Any) -> dict[str, Any]:
    s = exec_state()
    s["phases"][2].update(status="done", finished=900.0)
    s["phases"][3].update(status="run", started=900.0)
    for t in s["tasks"]:
        t["status"] = "done"
    s["review"] = [
        {"round": 2, "verdict": None, "milestone": "reviewing", "started": 1000.0, "finished": None},
        {"round": 1, "verdict": "2 gating", "milestone": "done", "started": 900.0, "finished": 950.0},
    ]
    s["unresolved"] = [{"id": "F1"}, {"id": "F2"}]
    s["deferred"] = [{"id": "F3"}]
    s["activity"] = "Review round 2 · reviewing"
    s.update(kw)
    return s


def frame(state: Any, width: int = 120, urls: list[str] | None = None, progress: list[str] | None = None) -> str:
    return MT.watch_frame(state, width, urls or [], progress or [], NOW)


# ---------------------------------------------------------------- watch_frame


def test_frame_brainstorm_layout():
    assert frame(brainstorm_state()).splitlines() == [
        "make-task · Persist sessions",
        "~/workspace/api · session-store · worktree",
        "▸ Brainstorming · 1m 05s",
        "",
        "▸ Brainstorm  1m 05s",
        "· Plan",
        "· Execute",
        "· Review",
        "· Finalize",
    ]


def test_frame_in_place_and_dashboard_urls():
    urls = ["http://127.0.0.1:8733/r/dashboard.html", "http://10.0.0.2:8733/r/dashboard.html"]
    lines = frame(brainstorm_state(worktree=False, branch=None), urls=urls).splitlines()
    assert lines[1] == "~/workspace/api · — · in place"
    assert lines[2:4] == urls
    assert lines[4].startswith("▸ Brainstorming")


def test_frame_exec_counts_tasks_and_shows_the_current_one():
    lines = frame(exec_state()).splitlines()
    assert "✓ Brainstorm  1m 40s" in lines
    assert "✓ Plan        2m 00s" in lines
    i = lines.index("▸ Execute     7m 25s")
    assert lines[i + 1] == "    ✓ 2/5 · Task 3 · Repository layer"
    assert lines[i + 2] == "· Review"


def test_frame_exec_without_a_current_task_shows_only_the_count():
    s = exec_state()
    for t in s["tasks"]:
        t["status"] = "done"
    assert "    ✓ 5/5" in frame(s).splitlines()


def test_frame_review_rounds_and_counters():
    lines = frame(review_state()).splitlines()
    i = lines.index("▸ Review      2m 45s")
    assert lines[i + 1 : i + 5] == [
        "    r1 2 gating",
        "    r2 reviewing",
        "    unresolved 2 · deferred 1",
        "· Finalize",
    ]
    assert "✓ Execute     4m 40s" in lines


def test_frame_error_wait_and_finish_now_lines():
    err = brainstorm_state(error="plan review failed", now_kind="error")
    err["phases"][0]["status"] = "error"
    lines = frame(err).splitlines()
    assert lines[2] == "! plan review failed · 1m 05s"
    assert lines[4] == "! Brainstorm  1m 05s"

    wait = brainstorm_state(activity="Which store?", now_kind="wait")
    assert frame(wait).splitlines()[2] == "? Which store? · 1m 05s"

    done = review_state(finished=1030.0, final_status="clean", now_kind="done", activity="Finished · clean")
    done["phases"][3].update(status="done", finished=1020.0)
    done["phases"][4].update(status="skipped")
    lines = frame(done).splitlines()
    assert lines[2] == "✓ clean · 30s"
    assert "– Finalize    skipped" in lines


def test_frame_of_an_old_run_without_keys():
    assert frame({"title": "Old"}).splitlines() == ["make-task · Old", "— · — · in place", "▸ "]
    assert frame({}).splitlines()[0] == "make-task · untitled run"
    old = {"phases": [{"id": "plan", "status": "done"}, "junk"], "tasks": "junk", "review": [{"verdict": "clean"}]}
    lines = frame(old).splitlines()
    assert "✓ plan" in lines
    assert frame([1, 2]).splitlines()[0] == "make-task · untitled run"


def test_frame_review_phase_without_rounds_has_no_counters():
    assert not any("unresolved" in line for line in frame(exec_state()).splitlines())


def test_frame_lines_are_cut_to_the_width():
    s = exec_state(title="A very long task title that does not fit in a narrow terminal pane at all")
    out = frame(s, width=30, progress=["x" * 100])
    for line in out.splitlines():
        assert len(line) <= 30, line
    assert out.splitlines()[0] == "make-task · A very long task …"
    assert out.splitlines()[-1] == "  " + "x" * 27 + "…"


def test_frame_shows_the_progress_tail():
    lines = frame(brainstorm_state(), progress=["task 1: Schema", "- modified: a.py"]).splitlines()
    assert lines[-4:] == ["", "Progress", "  task 1: Schema", "  - modified: a.py"]


def test_frame_strips_control_characters():
    out = frame(brainstorm_state(title="evil\x1b[2J\x07", activity="a\nb\x9bc"), progress=["p\x1b]0;x\x07"])
    assert "\x1b" not in out and "\x07" not in out and "\x9b" not in out
    assert out.splitlines()[0] == "make-task · evil [2J "
    assert out.splitlines()[2].startswith("▸ a b c")


def test_progress_tail_keeps_the_last_non_empty_lines(tmp_path):
    p = tmp_path / "progress.txt"
    p.write_text("\n".join(f"line {i}" if i % 3 else "" for i in range(1, 20)) + "\n\n")
    assert MT.progress_tail(str(p)) == ["line 11", "line 13", "line 14", "line 16", "line 17", "line 19"]
    assert MT.progress_tail(str(tmp_path / "missing.txt")) == []
    assert MT.progress_tail(None) == []


def test_progress_tail_reads_only_the_end_of_a_big_log(tmp_path, monkeypatch):
    monkeypatch.setattr(MT, "WATCH_PROGRESS_TAIL", 20)
    p = tmp_path / "progress.txt"
    p.write_text("first line that is long\nalpha\nbeta\ngamma\n")
    assert MT.progress_tail(str(p)) == ["alpha", "beta", "gamma"]


# ---------------------------------------------------------------- watch --once


def write_run(root: Path, state: Any, name: str = "repo-task-20261208-0100") -> Path:
    run = root / name
    run.mkdir(parents=True, exist_ok=True)
    text = state if isinstance(state, str) else json.dumps(state)
    (run / "state.json").write_text(text)
    return run


def test_watch_once_prints_one_plain_frame(mt, isolate, tmp_path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    progress = tmp_path / "progress.txt"
    progress.write_text("task 3: Repository layer\n- modified: repo.py\n")
    run = write_run(isolate.state_home, exec_state(progress_path=str(progress)))
    r = mt("--run", str(run), "watch", "--once")
    assert r.code == 0, r.err
    assert "\x1b" not in r.out
    lines = r.out.splitlines()
    assert lines[0] == "make-task · Persist sessions"
    assert "    ✓ 2/5 · Task 3 · Repository layer" in lines
    assert lines[-2:] == ["  task 3: Repository layer", "  - modified: repo.py"]


def test_watch_once_shows_the_addresses_of_a_server_that_answers(mt, isolate, monkeypatch):
    marker = {"mt_serve": 1, "pid": 1, "listen": ["10.0.0.2", "127.0.0.1"], "port": 8733}
    monkeypatch.setattr(MT, "serve_probe", lambda port, timeout=0.5: MT.ServeProbe(True, marker))
    run = write_run(isolate.state_home, brainstorm_state())
    r = mt("--run", str(run), "watch", "--once")
    assert r.code == 0, r.err
    assert r.out.splitlines()[2:4] == [
        f"http://127.0.0.1:8733/{run.name}/dashboard.html",
        f"http://10.0.0.2:8733/{run.name}/dashboard.html",
    ]


def test_watch_once_on_a_broken_state_prints_the_error_and_exits_0(mt, isolate, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    run = write_run(isolate.state_home, "{not json")
    r = mt("--run", str(run), "watch", "--once")
    assert r.code == 0
    assert r.out.splitlines() == [
        f"make-task · {run.name}",
        "! cannot read state.json: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)",
    ]


def test_watch_refuses_a_bad_interval(mt, isolate):
    run = write_run(isolate.state_home, brainstorm_state())
    for value in ("0", "-1", "inf", "nan"):
        r = mt("--run", str(run), "watch", "--interval", value)
        assert r.code == 1 and "--interval" in r.err, value


# ---------------------------------------------------------------- the loop


class FakeTime:
    """time for cmd_watch: sleep advances a fake monotonic clock and runs `on_tick(n)`; the KeyboardInterrupt
    comes on tick `stop`."""

    def __init__(self, stop: int, on_tick=None) -> None:
        self.clock = 0.0
        self.ticks = 0
        self.stop = stop
        self.on_tick = on_tick
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self.ticks += 1
        self.slept.append(seconds)
        if self.ticks >= self.stop:
            raise KeyboardInterrupt
        self.clock += seconds
        if self.on_tick:
            self.on_tick(self.ticks)

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)


def test_loop_draws_an_unchanged_state_once_and_probes_every_10_s(mt, isolate, monkeypatch):
    fake = FakeTime(stop=20)
    monkeypatch.setattr(MT, "time", fake)
    monkeypatch.setattr(MT, "now", lambda: NOW)
    probes: list[float] = []

    def probe(run: Path) -> list[str]:
        probes.append(fake.clock)
        return []

    monkeypatch.setattr(MT, "watch_urls", probe)
    run = write_run(isolate.state_home, brainstorm_state())
    r = mt("--run", str(run), "watch")
    assert r.code == 0, r.err
    assert r.out.count(MT.WATCH_CLEAR) == 1
    assert r.out.startswith(MT.WATCH_CLEAR + "make-task · Persist sessions\n")
    assert fake.slept == [MT.WATCH_INTERVAL] * 20
    # 19 ticks of 1.5 s = 28.5 s: probes at 0, 10.5 and 21
    assert probes == [0.0, 10.5, 21.0]


def test_loop_redraws_when_the_state_changes(mt, isolate, monkeypatch):
    run = write_run(isolate.state_home, brainstorm_state())
    changed = brainstorm_state(activity="Asking about the store", now_kind="wait")

    def on_tick(n: int) -> None:
        if n == 3:
            (run / "state.json").write_text(json.dumps(changed))
        if n == 5:
            (run / "state.json").write_text("{broken")

    monkeypatch.setattr(MT, "time", FakeTime(stop=8, on_tick=on_tick))
    monkeypatch.setattr(MT, "now", lambda: NOW)
    r = mt("--run", str(run), "watch", "--interval", "2")
    assert r.code == 0, r.err
    frames = [f for f in r.out.split(MT.WATCH_CLEAR) if f]
    assert len(frames) == 3
    assert "▸ Brainstorming" in frames[0]
    assert "? Asking about the store" in frames[1]
    assert frames[2].splitlines()[1].startswith("! cannot read state.json: ")


def test_loop_survives_a_broken_serve_json(mt, isolate, monkeypatch):
    isolate.config_home.mkdir(parents=True, exist_ok=True)
    (isolate.config_home / "serve.json").write_text("{broken")
    monkeypatch.setattr(MT, "time", FakeTime(stop=3))
    monkeypatch.setattr(MT, "now", lambda: NOW)
    run = write_run(isolate.state_home, brainstorm_state())
    r = mt("--run", str(run), "watch")
    assert r.code == 0, r.err
    assert r.err == ""
    assert r.out.count(MT.WATCH_CLEAR) == 1


def test_frame_input_is_not_changed():
    s = review_state()
    before = copy.deepcopy(s)
    frame(s)
    assert s == before


@pytest.mark.parametrize("seconds", [0, 7, 65, 3600, 3725])
def test_watch_duration_matches_the_dashboard(seconds):
    expected = {0: "0s", 7: "7s", 65: "1m 05s", 3600: "1h 0m", 3725: "1h 2m"}[seconds]
    assert MT.watch_duration(seconds) == expected
