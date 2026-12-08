"""`mt watch`: the text dashboard. watch_frame on state fixtures, `watch --once` on a run dir, and the redraw loop
with a fake clock (time.sleep and time.monotonic replaced; KeyboardInterrupt on a set tick). No server runs: the
probe is monkeypatched or finds nothing. The Rex watch block `mt init` opens runs against a fake `rex` on PATH."""

from __future__ import annotations

import copy
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, MT_PATH, init, write_exec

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


def test_watch_once_prints_one_plain_frame_without_the_progress_tail(mt, isolate, tmp_path, monkeypatch):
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
    assert "Progress" not in lines
    assert "modified: repo.py" not in r.out
    assert lines[-1] == "· Finalize"


def test_watch_once_keeps_the_review_rounds_without_the_progress_tail(mt, isolate, tmp_path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    progress = tmp_path / "progress.txt"
    progress.write_text("[decision] task 5: kept it small\n")
    run = write_run(isolate.state_home, review_state(progress_path=str(progress)))
    r = mt("--run", str(run), "watch", "--once")
    assert r.code == 0, r.err
    lines = r.out.splitlines()
    assert "    ✓ 5/5" in lines
    assert lines[-4:-1] == ["    r1 2 gating", "    r2 reviewing", "    unresolved 2 · deferred 1"]
    assert "Progress" not in lines
    assert "kept it small" not in r.out


def test_watch_once_progress_adds_the_tail(mt, isolate, tmp_path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    progress = tmp_path / "progress.txt"
    progress.write_text("task 3: Repository layer\n- modified: repo.py\n")
    run = write_run(isolate.state_home, exec_state(progress_path=str(progress)))
    r = mt("--run", str(run), "watch", "--once", "--progress")
    assert r.code == 0, r.err
    lines = r.out.splitlines()
    assert "    ✓ 2/5 · Task 3 · Repository layer" in lines
    assert lines[-4:] == ["", "Progress", "  task 3: Repository layer", "  - modified: repo.py"]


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


def test_loop_shows_the_progress_tail_only_with_progress(mt, isolate, tmp_path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setattr(MT, "now", lambda: NOW)
    monkeypatch.setattr(MT, "watch_urls", lambda run: [])
    progress = tmp_path / "progress.txt"
    progress.write_text("task 3: Repository layer\n")
    run = write_run(isolate.state_home, exec_state(progress_path=str(progress)))
    monkeypatch.setattr(MT, "time", FakeTime(stop=2))
    plain = mt("--run", str(run), "watch")
    monkeypatch.setattr(MT, "time", FakeTime(stop=2))
    tail = mt("--run", str(run), "watch", "--progress")
    assert plain.code == 0 and tail.code == 0, (plain.err, tail.err)
    assert "Progress" not in plain.out
    assert "\nProgress\n  task 3: Repository layer\n" in tail.out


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


# ---------------------------------------------------------------- the Rex watch block

# Stands in for rex: logs its argv as a JSON line to $FAKE_REX_LOG. The new block's id is numbered by the calls
# that create one so far, a failed call included (`split` and `api call … session.new_layer`).
# - `whoami` prints a trimmed `rex whoami --json` with window_id WINDOW; $FAKE_REX_WHOAMI_FAIL makes it exit 1.
# - `api call -s <block> session.new_layer <json>` answers in the shape `rex api describe session.new_layer` gives
#   (layer_id, block_ids, revision); $FAKE_REX_LAYER_OUT replaces that answer, $FAKE_REX_LAYER_FAIL makes it exit 1,
#   $FAKE_REX_LAYER_SLEEP sleeps that many seconds first.
# - `split` answers in the shape the real `rex split --focus=false --json -- true` printed (anchor_id first, then
#   block_ids, split_ids, revision); $FAKE_REX_SPLIT_OUT replaces that answer, $FAKE_REX_SPLIT_FAIL makes it exit 1.
# - `block close` exits $FAKE_REX_EXIT (default 0); anything else exits 0.
FAKE_REX = """
import json, os, sys
argv = sys.argv[1:]
log = os.environ["FAKE_REX_LOG"]
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\\n")

def creates(a):
    return a[:1] == ["split"] or (a[:2] == ["api", "call"] and "session.new_layer" in a)

def made():
    with open(log, encoding="utf-8") as f:
        return sum(1 for line in f if creates(json.loads(line)))

if argv[:2] == ["block", "close"]:
    sys.exit(int(os.environ.get("FAKE_REX_EXIT", "0")))
if argv[:1] == ["whoami"]:
    if os.environ.get("FAKE_REX_WHOAMI_FAIL"):
        print("rex: no server", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"account": "me", "rex_version": "1.0.1", "session_id": "session:01a25004-986b-724d-869f",
                      "window_id": "window:01a255bd-6181-7b27-b811-a318eb867748", "block_id": os.environ["REX_BLOCK"]}))
    sys.exit(0)
if argv[:2] == ["api", "call"] and "session.new_layer" in argv:
    if os.environ.get("FAKE_REX_LAYER_SLEEP"):
        import time
        time.sleep(float(os.environ["FAKE_REX_LAYER_SLEEP"]))
    if os.environ.get("FAKE_REX_LAYER_FAIL"):
        print("rex: unknown method session.new_layer", file=sys.stderr)
        sys.exit(1)
    if "FAKE_REX_LAYER_OUT" in os.environ:
        print(os.environ["FAKE_REX_LAYER_OUT"])
        sys.exit(0)
    n = made()
    print(json.dumps({"layer_id": f"layer:01a252c0-49cd-7dde-bd80-{n:012x}",
                      "block_ids": [f"block:01a252c0-49bf-7caa-9c4d-{n:012x}"], "revision": 168 + n}))
    sys.exit(0)
if argv[:1] != ["split"]:
    sys.exit(0)
if os.environ.get("FAKE_REX_SPLIT_FAIL"):
    print("rex: block not found", file=sys.stderr)
    sys.exit(1)
if "FAKE_REX_SPLIT_OUT" in os.environ:
    print(os.environ["FAKE_REX_SPLIT_OUT"])
    sys.exit(0)
n = made()
anchor = argv[argv.index("-b") + 1]
reply = {
    "anchor_id": anchor,
    "block_ids": [f"block:01a252c0-49bf-7caa-9c4d-{n:012x}"],
    "split_ids": [f"split:01a252c0-49cd-7dde-bd80-{n:012x}"],
    "revision": 168 + n,
}
print(json.dumps(reply, indent=2))
"""

ANCHOR = "block:01a25298-3988-7586-bf85-ff8b03879708"
OTHER_ANCHOR = "block:01a25298-3988-7586-bf85-000000000bbb"
WINDOW = "window:01a255bd-6181-7b27-b811-a318eb867748"
LAYER_FAILED = "rex: floating layer failed: rex: unknown method session.new_layer; opening mt watch in a split"


def new_block(n: int) -> str:
    """The id the fake gives the block of its n-th split or new layer call (a failed one counts)."""
    return f"block:01a252c0-49bf-7caa-9c4d-{n:012x}"


def watch_command(run: str) -> list[str]:
    return [sys.executable, str(MT_PATH.resolve()), "--run", run, "watch"]


def layer_args(call: list[str]) -> dict[str, Any]:
    """The JSON args of an `api call -s <block> session.new_layer <json>` call."""
    assert call[:3] == ["api", "call", "-s"] and call[4] == "session.new_layer" and len(call) == 6, call
    return json.loads(call[5])


class FakeRex:
    def __init__(self, log: Path) -> None:
        self.log = log

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]


@pytest.fixture
def fake_rex(isolate, monkeypatch) -> FakeRex:
    """A fake rex first on PATH and this shell in Rex block ANCHOR."""
    script = isolate.tmp / "fake_rex.py"
    script.write_text(FAKE_REX)
    write_exec(isolate.tmp / "bin" / "rex", f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    log = isolate.tmp / "rex.log"
    monkeypatch.setenv("FAKE_REX_LOG", str(log))
    monkeypatch.setenv("TERM_PROGRAM", "rex")
    monkeypatch.setenv("REX_BLOCK", ANCHOR)
    return FakeRex(log)


def watch_file(isolate, anchor: str = ANCHOR) -> Path:
    return isolate.state_home / ("rex-watch-" + anchor.replace(":", "-"))


def rex_warnings(out: dict[str, Any]) -> list[str]:
    return [w for w in out["warnings"] if w.startswith("rex:")]


def test_init_in_rex_opens_mt_watch_in_a_floating_layer(mt, git_repo, isolate, fake_rex, run_state):
    out = init(mt, git_repo)
    run = out["state_dir"]
    calls = fake_rex.calls()
    assert [c[:2] for c in calls] == [["whoami", "--json"], ["api", "call"]]
    assert calls[0] == ["whoami", "--json"]
    assert calls[1][:5] == ["api", "call", "-s", ANCHOR, "session.new_layer"]
    assert layer_args(calls[1]) == {
        "bounds": [0.03, 0.0, 0.94, 0.24],
        "focus": False,
        "layout": {
            "block": {
                "flavor": "com.superlogical.terminal.shell",
                "label": "make-task",
                "options": {"command": watch_command(run)},
            }
        },
        "window_id": WINDOW,
    }
    assert MT.REX_WATCH_BOUNDS == [0.03, 0.0, 0.94, 0.24]
    assert rex_warnings(out) == []
    assert run_state(Path(run))["rex_watch_block"] == new_block(1)
    assert watch_file(isolate).read_text() == new_block(1) + "\n"


def test_a_failing_whoami_leaves_the_window_out(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    monkeypatch.setenv("FAKE_REX_WHOAMI_FAIL", "1")
    out = init(mt, git_repo)
    calls = fake_rex.calls()
    assert [c[0] for c in calls] == ["whoami", "api"]
    assert "window_id" not in layer_args(calls[1])
    assert rex_warnings(out) == []
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] == new_block(1)


def test_a_failing_new_layer_falls_back_to_a_split(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    monkeypatch.setenv("FAKE_REX_LAYER_FAIL", "1")
    out = init(mt, git_repo)
    run = out["state_dir"]
    calls = fake_rex.calls()
    assert [c[0] for c in calls] == ["whoami", "api", "split"]
    assert calls[2] == [
        "split", "-b", ANCHOR, "--focus=false", "--json", "--label", "make-task", "--", *watch_command(run),
    ]  # fmt: skip
    assert rex_warnings(out) == [LAYER_FAILED]
    assert run_state(Path(run))["rex_watch_block"] == new_block(2)
    assert watch_file(isolate).read_text() == new_block(2) + "\n"


@pytest.mark.parametrize(
    "layer_out",
    [
        json.dumps({"layer_id": "layer:01a252c0-49cd-7dde-bd80-000000000001", "block_ids": [], "revision": 5}),
        json.dumps({"layer_id": None, "block_ids": None, "revision": 5}),
        "",
    ],
)
def test_new_layer_without_a_block_id_warns_and_does_not_split(
    mt, git_repo, isolate, fake_rex, monkeypatch, run_state, layer_out
):
    """The call succeeded, so a layer may be open: a split would be a second mt watch no later init closes."""
    monkeypatch.setenv("FAKE_REX_LAYER_OUT", layer_out)
    out = init(mt, git_repo)
    assert [c[0] for c in fake_rex.calls()] == ["whoami", "api"]
    warnings = rex_warnings(out)
    assert len(warnings) == 1
    assert warnings[0].startswith("rex: no new block id in the session.new_layer output ")
    assert warnings[0].endswith("; the layer may be open, no split and no record of it")
    assert not run_state(Path(out["state_dir"])).get("rex_watch_block")
    assert not watch_file(isolate).exists()


def test_a_new_layer_timeout_warns_and_does_not_split(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    """rex is killed after REX_TIMEOUT but the server may still open the layer: no split beside it."""
    monkeypatch.setenv("FAKE_REX_LAYER_SLEEP", "5")
    monkeypatch.setattr(MT, "REX_TIMEOUT", 0.5)
    out = init(mt, git_repo)
    assert [c[0] for c in fake_rex.calls()] == ["whoami", "api"]
    assert rex_warnings(out) == [
        "rex: floating layer timed out after 0.5 s; it may still open, no split and no record of it"
    ]
    assert not run_state(Path(out["state_dir"])).get("rex_watch_block")
    assert not watch_file(isolate).exists()


def test_a_second_init_in_the_same_block_closes_the_earlier_watch_block(mt, git_repo, isolate, fake_rex, run_state):
    init(mt, git_repo, "First task")
    out = init(mt, git_repo, "Second task")
    calls = fake_rex.calls()
    assert [c[:2] for c in calls] == [
        ["whoami", "--json"], ["api", "call"], ["block", "close"], ["whoami", "--json"], ["api", "call"],
    ]  # fmt: skip
    assert calls[2] == ["block", "close", new_block(1)]
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] == new_block(2)
    assert watch_file(isolate).read_text() == new_block(2) + "\n"


def test_a_second_init_closes_an_earlier_split_block_and_floats(mt, git_repo, isolate, fake_rex, monkeypatch):
    monkeypatch.setenv("FAKE_REX_LAYER_FAIL", "1")
    init(mt, git_repo, "First task")  # an older Rex: the watch went to a split
    monkeypatch.delenv("FAKE_REX_LAYER_FAIL")
    out = init(mt, git_repo, "Second task")
    calls = fake_rex.calls()
    assert [c[0] for c in calls] == ["whoami", "api", "split", "block", "whoami", "api"]
    assert calls[3] == ["block", "close", new_block(2)]
    assert rex_warnings(out) == []
    assert watch_file(isolate).read_text() == new_block(3) + "\n"


def test_init_from_another_block_leaves_the_first_blocks_watch_alone(mt, git_repo, isolate, fake_rex, monkeypatch):
    init(mt, git_repo, "First task")
    monkeypatch.setenv("REX_BLOCK", OTHER_ANCHOR)
    init(mt, git_repo, "Second task")
    calls = fake_rex.calls()
    assert [c[0] for c in calls] == ["whoami", "api", "whoami", "api"]
    assert calls[1][3] == ANCHOR
    assert calls[3][3] == OTHER_ANCHOR
    assert watch_file(isolate).read_text() == new_block(1) + "\n"
    assert watch_file(isolate, OTHER_ANCHOR).read_text() == new_block(2) + "\n"


def test_a_failed_close_of_the_earlier_block_still_opens_the_new_one(mt, git_repo, isolate, fake_rex, monkeypatch):
    init(mt, git_repo, "First task")
    monkeypatch.setenv("FAKE_REX_EXIT", "1")  # the earlier block is gone already; only `block close` fails
    out = init(mt, git_repo, "Second task")
    assert [c[0] for c in fake_rex.calls()] == ["whoami", "api", "block", "whoami", "api"]
    assert rex_warnings(out) == []
    assert watch_file(isolate).read_text() == new_block(2) + "\n"


def test_the_anchor_id_listed_first_is_never_recorded(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    # no block_ids: the id is taken from the text, where the anchor's id comes first
    monkeypatch.setenv("FAKE_REX_LAYER_FAIL", "1")
    monkeypatch.setenv("FAKE_REX_SPLIT_OUT", json.dumps({"anchor_id": ANCHOR, "created": new_block(7)}))
    out = init(mt, git_repo)
    assert rex_warnings(out) == [LAYER_FAILED]
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] == new_block(7)
    assert watch_file(isolate).read_text() == new_block(7) + "\n"


def test_a_new_layer_naming_this_block_first_records_the_new(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    monkeypatch.setenv("FAKE_REX_LAYER_OUT", json.dumps({"block_ids": [ANCHOR, new_block(9)], "revision": 5}))
    out = init(mt, git_repo)
    assert [c[0] for c in fake_rex.calls()] == ["whoami", "api"]
    assert rex_warnings(out) == []
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] == new_block(9)


def test_a_watch_file_naming_this_block_never_closes_it(mt, git_repo, isolate, fake_rex):
    isolate.state_home.mkdir(parents=True, exist_ok=True)
    watch_file(isolate).write_text(ANCHOR + "\n")
    init(mt, git_repo)
    assert [c[0] for c in fake_rex.calls()] == ["whoami", "api"]


def test_a_failing_rex_split_warns_and_init_succeeds(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    monkeypatch.setenv("FAKE_REX_LAYER_FAIL", "1")
    monkeypatch.setenv("FAKE_REX_SPLIT_FAIL", "1")
    out = init(mt, git_repo)
    assert rex_warnings(out) == [LAYER_FAILED, "rex: split failed: rex: block not found; no mt watch block"]
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] is None
    assert not watch_file(isolate).exists()


def test_split_output_without_a_new_block_id_warns(mt, git_repo, isolate, fake_rex, monkeypatch, run_state):
    monkeypatch.setenv("FAKE_REX_LAYER_FAIL", "1")
    monkeypatch.setenv("FAKE_REX_SPLIT_OUT", json.dumps({"anchor_id": ANCHOR, "block_ids": [ANCHOR]}))
    out = init(mt, git_repo)
    warnings = rex_warnings(out)
    assert len(warnings) == 2 and warnings[0] == LAYER_FAILED
    assert "no new block id in the rex split output" in warnings[1]
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] is None
    assert not watch_file(isolate).exists()


@pytest.mark.parametrize(
    "env",
    [
        {"TERM_PROGRAM": None},  # not in Rex
        {"REX_BLOCK": None},
        {"AGTERM_ENABLED": "1", "AGTERM_SESSION_ID": "S1"},  # agterm opens its own dashboard instead
    ],
)
def test_rex_is_not_called_outside_rex_or_in_agterm(mt, git_repo, isolate, fake_rex, monkeypatch, env, run_state):
    for key, value in env.items():
        if value is None:
            monkeypatch.delenv(key)
        else:
            monkeypatch.setenv(key, value)
    out = init(mt, git_repo)
    assert fake_rex.calls() == []
    assert run_state(Path(out["state_dir"]))["rex_watch_block"] is None


def test_in_rex_without_rex_on_path_nothing_runs(mt, git_repo, isolate, monkeypatch):
    monkeypatch.setenv("TERM_PROGRAM", "rex")
    monkeypatch.setenv("REX_BLOCK", ANCHOR)
    monkeypatch.setenv("PATH", str(isolate.tmp / "bin"))  # git is gone too, so only the lookup is checked
    assert MT.rex_block() is None


@pytest.mark.parametrize(
    ("out", "expected"),
    [
        (json.dumps({"anchor_id": ANCHOR, "block_ids": [new_block(1)]}), new_block(1)),
        (json.dumps({"block_ids": [ANCHOR, new_block(2)]}), new_block(2)),
        (json.dumps({"anchor_id": ANCHOR, "block_id": new_block(3)}), new_block(3)),
        (f"anchor {ANCHOR} new {new_block(4)}", new_block(4)),
        (json.dumps({"block_ids": ["block:--help; rm"]}), None),
        (json.dumps({"anchor_id": ANCHOR}), None),
        ("", None),
    ],
)
def test_rex_new_block(out, expected):
    assert MT.rex_new_block(out, ANCHOR) == expected
