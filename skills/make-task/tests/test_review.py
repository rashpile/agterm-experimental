"""`mt review start|wait|result|verify-final`: rounds, waiting on revmux, review.md, stale-review check."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import FIXTURES, MT, commit, git, init_run

FINDINGS = FIXTURES / "revmux-findings.json"
DEGRADED = FIXTURES / "revmux-degraded.json"
EVENTS = FIXTURES / "events.jsonl"
EVENTS_ROUND = FIXTURES / "events-round.jsonl"
TASK = "session-store"


def start(mt, n: int, name: str, round_dir: Path) -> dict:
    r = mt("review", "start", "--round", str(n), "--run", name, "--round-dir", str(round_dir))
    assert r.code == 0, r.err
    return r.json()


def rnd(state: dict, n: int) -> dict:
    return next(r for r in state["review"] if r["round"] == n)


@pytest.fixture
def review_run(mt, git_repo, tmp_path) -> tuple[Path, Path]:
    """An initialized run with revmux_task set and round 1 started; returns (run dir, round dir)."""
    run = init_run(mt, git_repo)
    assert mt("set", f"revmux_task={TASK}").code == 0
    round_dir = tmp_path / "tasks" / TASK / "01-initial"
    round_dir.mkdir(parents=True)
    start(mt, 1, "01-initial", round_dir)
    return run, round_dir


# ---------------------------------------------------------------- start


def test_start_opens_round_and_prints_report_path(mt, git_repo, tmp_path, run_state):
    run = init_run(mt, git_repo)
    out = start(mt, 1, "01-initial", tmp_path / "rd")
    assert out == {
        "round": 1,
        "run": "01-initial",
        "round_dir": str(tmp_path / "rd"),
        "report": str(run / "revmux" / "round-1.json"),
    }
    assert (run / "revmux").is_dir()
    state = run_state(run)
    r = rnd(state, 1)
    assert r["run"] == "01-initial" and r["round_dir"] == str(tmp_path / "rd")
    assert r["critical"] == r["major"] == r["minor"] == r["open_questions"] == 0
    assert r["degraded"] == [] and r["verdict"] is None and r["milestone"] == "starting"
    assert r["started"] > 0 and r["finished"] is None
    assert state["activity"] == "Review round 1 · starting"
    assert state["events"][-1]["text"] == "Review round 1 started · 01-initial"


def test_start_records_the_head_the_round_reviews(mt, git_repo, tmp_path, run_state):
    run = init_run(mt, git_repo)
    first = git(git_repo, "rev-parse", "HEAD")
    start(mt, 1, "01-initial", tmp_path / "rd")
    assert rnd(run_state(run), 1)["head"] == first
    (git_repo / "README.md").write_text("a commit before the round is reconciled\n")
    git(git_repo, "commit", "-q", "-am", "later")
    start(mt, 1, "01-initial", tmp_path / "rd")
    assert rnd(run_state(run), 1)["head"] == first, "a repeated start keeps the head the launch reviewed"
    start(mt, 2, "02-after-fix", tmp_path / "rd2")
    assert rnd(run_state(run), 2)["head"] == git(git_repo, "rev-parse", "HEAD")
    status = mt("status").json()
    assert [r["head"] for r in status["rounds"]] == [first, rnd(run_state(run), 2)["head"]]


def test_start_outside_the_run_tree_is_refused(mt, git_repo, tmp_path, run_state):
    run = init_run(mt, git_repo)
    before = run_state(run)
    r = mt("--run", str(run), "review", "start", "--round", "1", "--run", "01", "--round-dir", "/x", cwd=tmp_path)
    assert r.code == 1 and "not inside a git work tree" in r.err
    assert run_state(run) == before


def test_start_relative_round_dir_resolved_against_cwd(mt, git_repo, run_state):
    run = init_run(mt, git_repo)
    start(mt, 1, "01-initial", Path("rel/dir"))
    assert rnd(run_state(run), 1)["round_dir"] == str(git_repo / "rel" / "dir")


def test_start_again_same_name_keeps_start_time(mt, git_repo, tmp_path, run_state):
    run = init_run(mt, git_repo)
    start(mt, 1, "01-initial", tmp_path / "rd")
    first = rnd(run_state(run), 1)["started"]
    n_events = len(run_state(run)["events"])
    time.sleep(0.01)
    start(mt, 1, "01-initial", tmp_path / "rd")
    state = run_state(run)
    assert rnd(state, 1)["started"] == first
    assert len(state["events"]) == n_events


def test_start_with_another_name_on_a_started_round_is_refused(mt, git_repo, tmp_path, run_state):
    """revmux cannot reuse a round name: a re-run is always the next round, never a replacement."""
    run = init_run(mt, git_repo)
    start(mt, 1, "01-initial", tmp_path / "rd1")
    before = run_state(run)
    r = mt("review", "start", "--round", "1", "--run", "01b-rerun", "--round-dir", str(tmp_path / "rd2"))
    assert r.code == 1 and "already started as 01-initial" in r.err and "new round 2" in r.err
    assert run_state(run) == before


def test_rounds_kept_in_order(mt, git_repo, tmp_path, run_state):
    run = init_run(mt, git_repo)
    start(mt, 2, "02-after-fix", tmp_path / "rd2")
    start(mt, 1, "01-initial", tmp_path / "rd1")
    assert [r["round"] for r in run_state(run)["review"]] == [1, 2]


def test_start_refused_after_result(mt, review_run, run_state):
    run, _ = review_run
    assert mt("review", "result", str(FINDINGS), "--round", "1").code == 0
    before = run_state(run)
    r = mt("review", "start", "--round", "1", "--run", "01b", "--round-dir", "/x")
    assert r.code == 1 and "already has a result" in r.err
    assert run_state(run) == before


@pytest.mark.parametrize(
    "argv, msg",
    [
        (["--round", "0", "--run", "x", "--round-dir", "/x"], "--round must be 1 or more"),
        (["--round", "1", "--run", " ", "--round-dir", "/x"], "must not be empty"),
    ],
)
def test_start_bad_args(mt, git_repo, argv, msg):
    init_run(mt, git_repo)
    r = mt("review", "start", *argv)
    assert r.code == 1 and msg in r.err


def test_start_without_active_run(mt, git_repo):
    r = mt("review", "start", "--round", "1", "--run", "x", "--round-dir", "/x", cwd=git_repo)
    assert r.code == 1 and "no active run" in r.err


# ---------------------------------------------------------------- result


def test_result_counts_verdict_and_unresolved(mt, review_run, run_state):
    run, _ = review_run
    r = mt("review", "result", str(FINDINGS), "--round", "1")
    assert r.code == 0, r.err
    state = run_state(run)
    r1 = rnd(state, 1)
    assert (r1["critical"], r1["major"], r1["minor"], r1["open_questions"]) == (1, 3, 2, 1)
    assert r1["degraded"] == [] and r1["verdict"] == "4 gating"
    assert r1["duration"] == pytest.approx(361.673)
    assert r1["finished"] >= r1["started"] and r1["milestone"] == "done"
    assert [u["id"] for u in state["unresolved"]] == ["bugs+impl-1", "bugs+impl-2", "adversarial-1", "adversarial-2"]
    assert state["unresolved"][0] == {
        "id": "bugs+impl-1",
        "severity": "critical",
        "file": "src/store.go",
        "line": 88,
        "title": "Session map written without the lock",
    }
    assert state["deferred"] == [] and state["not_gating"] == []
    assert state["activity"] == "Review round 1 · 4 gating"
    assert state["events"][-1]["text"] == "Review round 1: 4 gating"


def test_not_gating_and_deferred_leave_unresolved(mt, review_run, run_state):
    run, _ = review_run
    r = mt(
        "review",
        "result",
        str(FINDINGS),
        "--round",
        "1",
        "--not-gating",
        "adversarial-2=vendored code is outside scope per goal.md",
        "--deferred",
        "adversarial-1=prose-only; batch fix at the end per loop.md",
    )
    assert r.code == 0, r.err
    state = run_state(run)
    assert [u["id"] for u in state["unresolved"]] == ["bugs+impl-1", "bugs+impl-2"]
    assert state["not_gating"] == [{"id": "adversarial-2", "reason": "vendored code is outside scope per goal.md"}]
    assert state["deferred"] == [
        {
            "id": "adversarial-1",
            "severity": "major",
            "file": "README.md",
            "line": 0,
            "title": "README documents the old flag",
            "reason": "prose-only; batch fix at the end per loop.md",
            "round": 1,
        }
    ]
    assert rnd(state, 1)["verdict"] == "2 gating"


def test_all_gating_excluded_is_clean(mt, review_run, run_state):
    run, _ = review_run
    args = ["--not-gating", "bugs+impl-1=x", "--not-gating", "bugs+impl-2=y", "--deferred", "adversarial-1=prose"]
    assert mt("review", "result", str(FINDINGS), "--round", "1", *args, "--not-gating", "adversarial-2=z").code == 0
    state = run_state(run)
    assert state["unresolved"] == [] and rnd(state, 1)["verdict"] == "clean"
    assert [d["id"] for d in state["deferred"]] == ["adversarial-1"]


def test_degraded_fixture(mt, review_run, run_state):
    run, _ = review_run
    assert mt("review", "result", str(DEGRADED), "--round", "1").code == 0
    state = run_state(run)
    r1 = rnd(state, 1)
    assert r1["degraded"] == ["adversarial"] and r1["verdict"] == "degraded"
    assert (r1["critical"], r1["major"], r1["minor"], r1["open_questions"]) == (0, 0, 1, 0)
    assert r1["duration"] == pytest.approx(120.0)
    assert state["unresolved"] == []


def test_clean_report(mt, review_run, tmp_path, run_state):
    run, _ = review_run
    clean = json.loads(FINDINGS.read_text())
    clean["findings"] = [f for f in clean["findings"] if f["severity"] == "minor"]
    path = tmp_path / "clean.json"
    path.write_text(json.dumps(clean))
    assert mt("review", "result", str(path), "--round", "1").code == 0
    state = run_state(run)
    assert rnd(state, 1)["verdict"] == "clean" and state["unresolved"] == []


def test_verdict_is_always_computed(mt, review_run):
    r = mt("review", "result", str(FINDINGS), "--round", "1", "--verdict", "not converging")
    assert r.code == 2 and "unrecognized arguments: --verdict" in r.err


@pytest.mark.parametrize("flag", ["--not-gating", "--deferred"])
def test_minor_findings_cannot_be_listed(mt, review_run, run_state, flag):
    """Only critical/major gate: a deferred minor would block `clean` for the rest of the run."""
    run, _ = review_run
    before = run_state(run)
    r = mt("review", "result", str(FINDINGS), "--round", "1", flag, "bugs+impl-3=minor")
    assert r.code == 1 and "bugs+impl-3 not critical or major" in r.err
    assert run_state(run) == before


def test_result_twice_overwrites(mt, review_run, run_state):
    run, _ = review_run
    mt("review", "result", str(FINDINGS), "--round", "1")
    assert mt("review", "result", str(DEGRADED), "--round", "1").code == 0
    state = run_state(run)
    assert len(state["review"]) == 1 and rnd(state, 1)["verdict"] == "degraded"


def test_gate_rerecord_takes_findings_out_of_the_round(mt, review_run, run_state):
    """SKILL.md Each round step 8: a `review-round` gate that takes findings from the fixer re-runs step 6's call with
    the same lists plus a flag per finding; the second call replaces the round's result."""
    run, _ = review_run
    step6 = ["--round", "1", "--not-gating", "adversarial-2=vendored, outside scope"]
    assert mt("review", "result", str(FINDINGS), *step6).code == 0
    assert rnd(run_state(run), 1)["verdict"] == "3 gating"
    gate = [
        "--not-gating",
        "bugs+impl-2=gate: leave the retry loop",
        "--deferred",
        "adversarial-1=gate: docs at the end",
    ]
    assert mt("review", "result", str(FINDINGS), *step6, *gate).code == 0
    state = run_state(run)
    assert len(state["review"]) == 1 and rnd(state, 1)["verdict"] == "1 gating"
    assert [u["id"] for u in state["unresolved"]] == ["bugs+impl-1"]
    assert state["not_gating"] == [
        {"id": "adversarial-2", "reason": "vendored, outside scope"},
        {"id": "bugs+impl-2", "reason": "gate: leave the retry loop"},
    ]
    assert [(d["id"], d["reason"]) for d in state["deferred"]] == [("adversarial-1", "gate: docs at the end")]
    assert mt("status").json()["unresolved"] == 1
    md = (run / "review.md").read_text()
    assert "(bugs+impl-2) — not gating: gate: leave the retry loop" in md
    assert "(adversarial-1) — deferred: gate: docs at the end" in md
    # the gate took the last gating finding away: the round is clean
    last = ["--not-gating", "bugs+impl-1=gate: not this change"]
    assert mt("review", "result", str(FINDINGS), *step6, *gate, *last).code == 0
    state = run_state(run)
    assert rnd(state, 1)["verdict"] == "clean" and state["unresolved"] == []


def test_unresolved_follows_the_latest_round(mt, review_run, tmp_path, run_state):
    run, _ = review_run
    mt("review", "result", str(FINDINGS), "--round", "1")
    start(mt, 2, "02-after-fix", tmp_path / "rd2")
    assert mt("review", "result", str(DEGRADED), "--round", "2").code == 0
    assert run_state(run)["unresolved"] == []
    # re-recording an older round does not overwrite the latest round's unresolved list
    assert mt("review", "result", str(FINDINGS), "--round", "1", "--deferred", "adversarial-1=prose").code == 0
    state = run_state(run)
    assert state["unresolved"] == []
    assert len(rnd(state, 1)["unresolved"]) == 3


def test_deferred_is_carried_until_a_confirming_round(mt, review_run, tmp_path, run_state):
    """A prose-only major deferred in round 1 must not vanish because round 2's reviewers did not repeat it."""
    run, _ = review_run
    mt("review", "result", str(FINDINGS), "--round", "1", "--deferred", "adversarial-1=prose")
    start(mt, 2, "02-after-fix", tmp_path / "rd2")
    assert mt("review", "result", str(DEGRADED), "--round", "2").code == 0
    state = run_state(run)
    assert [(d["id"], d["round"]) for d in state["deferred"]] == [("adversarial-1", 1)]
    # round 3 defers the same finding again under the same id: one entry, the latest
    start(mt, 3, "03-again", tmp_path / "rd3")
    assert mt("review", "result", str(FINDINGS), "--round", "3", "--deferred", "adversarial-1=still prose").code == 0
    assert [(d["id"], d["round"]) for d in run_state(run)["deferred"]] == [("adversarial-1", 3)]
    assert mt("status").json()["deferred"] == 1
    # the leftovers fix and its confirming round settle what was carried
    start(mt, 4, "04-confirm", tmp_path / "rd4")
    assert mt("review", "result", str(DEGRADED), "--round", "4", "--confirming").code == 0
    state = run_state(run)
    assert state["deferred"] == [] and rnd(state, 4)["confirming"] is True
    assert "Round 4 · 04-confirm · degraded · confirming round" in (run / "review.md").read_text()


def test_review_md_content_and_artifact(mt, review_run, tmp_path, run_state):
    run, _ = review_run
    assert mt("set", "review_base=0123456789abcdef0123").code == 0
    mt(
        "review",
        "result",
        str(FINDINGS),
        "--round",
        "1",
        "--not-gating",
        "adversarial-2=vendored, outside scope",
        "--deferred",
        "adversarial-1=prose-only",
    )
    start(mt, 2, "02-after-fix", tmp_path / "rd2")
    mt("review", "result", str(DEGRADED), "--round", "2")
    md = (run / "review.md").read_text()
    assert md.startswith("# Review · Session store\n")
    assert "Scope: `0123456789ab..HEAD`" in md
    assert md.index("## Round 2 · 02-after-fix · degraded") < md.index("## Round 1 · 01-initial · 2 gating")
    assert "1 critical, 3 major, 2 minor, 1 open question; duration 6m02s; degraded sources: none." in md
    assert "degraded sources: adversarial." in md
    assert "- **critical** `src/store.go:88` Session map written without the lock (bugs+impl-1) — unresolved" in md
    assert "`src/login.go:12-20`" in md
    assert "Logout keeps the cookie \\<script\\>alert(1)\\</script\\>" in md and "<script>" not in md
    assert "`README.md` README documents the old flag (adversarial-1) — deferred: prose-only" in md
    assert "(adversarial-2) — not gating: vendored, outside scope" in md
    assert "- **minor** `src/util.go:7` Unused helper (bugs+impl-4)\n" in md
    assert "### Open questions\n\n- `src/store.go:100` Should sessions expire on restart?" in md

    state = run_state(run)
    art = next(a for a in state["artifacts"] if a["id"] == "review")
    assert art["source"] == str(run / "review.md") and art["hint"] == "revmux review rounds"
    assert art["html"] == str(run / "artifacts" / "review.html")
    assert "Round 2" in Path(art["html"]).read_text()


def test_review_md_skips_rounds_without_result(mt, review_run, tmp_path):
    run, _ = review_run
    mt("review", "result", str(FINDINGS), "--round", "1")
    start(mt, 2, "02-after-fix", tmp_path / "rd2")
    mt("review", "result", str(FINDINGS), "--round", "1")
    assert "## Round 2" not in (run / "review.md").read_text()


# ---------------------------------------------------------------- result errors


@pytest.mark.parametrize(
    "content, msg",
    [
        ("{not json", "is not valid JSON"),
        ("", "is not valid JSON"),
        ("[]", "has no findings list"),
        ('{"findings": [{"severity": "major"}]}', "a finding without an id"),
    ],
)
def test_result_bad_report(mt, review_run, tmp_path, run_state, content, msg):
    run, _ = review_run
    path = tmp_path / "bad.json"
    path.write_text(content)
    before = run_state(run)
    r = mt("review", "result", str(path), "--round", "1")
    assert r.code == 1 and msg in r.err
    assert run_state(run) == before
    assert not (run / "review.md").exists()


def test_result_missing_report(mt, review_run, tmp_path):
    r = mt("review", "result", str(tmp_path / "nope.json"), "--round", "1")
    assert r.code == 1 and "cannot read revmux report" in r.err


def test_result_for_round_never_started(mt, review_run, run_state):
    run, _ = review_run
    before = run_state(run)
    r = mt("review", "result", str(FINDINGS), "--round", "2")
    assert r.code == 1 and "round 2 was never started" in r.err
    assert run_state(run) == before


@pytest.mark.parametrize(
    "extra, msg",
    [
        (["--not-gating", "f99=x"], "no finding f99"),
        (["--deferred", "f98=x", "--not-gating", "f99=y"], "no finding f98, f99"),
        (["--not-gating", "adversarial-1=x", "--deferred", "adversarial-1=y"], "both --not-gating and --deferred"),
        (["--not-gating", "adversarial-1"], "expected --not-gating ID=REASON"),
        (["--deferred", "adversarial-1="], "expected --deferred ID=REASON"),
    ],
)
def test_result_bad_ids(mt, review_run, run_state, extra, msg):
    run, _ = review_run
    before = run_state(run)
    r = mt("review", "result", str(FINDINGS), "--round", "1", *extra)
    assert r.code == 1 and msg in r.err
    assert run_state(run) == before


# ---------------------------------------------------------------- wait


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch):
    monkeypatch.setenv("MT_REVIEW_POLL", "0.05")


@pytest.fixture
def spawn() -> Iterator:
    """Start a sleeping process whose argv carries `--task T --run R ...` like the revmux launch."""
    procs: list[subprocess.Popen] = []

    def run(*argv: str) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", *argv])
        procs.append(p)
        deadline = time.monotonic() + 5
        while not MT.process_alive(argv[1], argv[3]) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert MT.process_alive(argv[1], argv[3]), f"pgrep never saw {argv}"
        return p

    yield run
    for p in procs:
        p.kill()
        p.wait()


def kill(p: subprocess.Popen) -> None:
    p.kill()
    p.wait()


def test_wait_running_then_failed_then_done(mt, review_run, spawn, run_state):
    run, round_dir = review_run
    shutil.copy(EVENTS, round_dir / "events.jsonl")
    p = spawn("--task", TASK, "--run", "01-initial", "--tasks-dir", "/x", "--no-tui")
    r = mt("review", "wait", "--round", "1", "--deadline", "0.3")
    assert (r.code, r.out) == (0, "running\n"), r.err
    state = run_state(run)
    assert rnd(state, 1)["milestone"] == "verify 2/3 · 1 degraded"
    assert state["activity"] == "Review round 1 · verify 2/3 · 1 degraded"

    # valid report while the process lives: still running
    (run / "revmux" / "round-1.json").write_text(FINDINGS.read_text())
    assert mt("review", "wait", "--round", "1", "--deadline", "0.2").out == "running\n"

    kill(p)
    (run / "revmux" / "round-1.json").write_text("")
    r = mt("review", "wait", "--round", "1", "--deadline", "5")
    assert r.out == "failed\n"
    state = run_state(run)
    assert rnd(state, 1)["milestone"] == "failed"
    assert state["events"][-1]["text"] == "Review round 1 failed · no report from 01-initial"

    (run / "revmux" / "round-1.json").write_text(FINDINGS.read_text())
    r = mt("review", "wait", "--round", "1")
    assert r.out == "done\n"
    assert rnd(run_state(run), 1)["milestone"] == "report ready"


def test_wait_returns_done_when_process_exits(mt, review_run, run_state):
    run, _ = review_run
    report = run / "revmux" / "round-1.json"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"import time, pathlib; time.sleep(0.4); pathlib.Path({str(report)!r}).write_text({FINDINGS.read_text()!r})",
            "--task",
            TASK,
            "--run",
            "01-initial",
        ]
    )
    try:
        t0 = time.monotonic()
        r = mt("review", "wait", "--round", "1", "--deadline", "10")
        assert r.out == "done\n", r.err
        assert time.monotonic() - t0 < 8
    finally:
        proc.wait()


def test_wait_failed_on_invalid_report(mt, review_run):
    run, _ = review_run
    (run / "revmux" / "round-1.json").write_text('{"scope": {}}')
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "failed\n"


def test_wait_failed_without_report(mt, review_run):
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "failed\n"


def test_wait_ignores_longer_run_name(mt, review_run, spawn):
    run, _ = review_run
    spawn("--task", TASK, "--run", "01-initial-2")
    (run / "revmux" / "round-1.json").write_text(FINDINGS.read_text())
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "done\n"


def test_wait_escapes_regex_in_task_and_run(mt, git_repo, tmp_path, spawn):
    init_run(mt, git_repo)
    mt("set", "revmux_task=pr+1.x")
    start(mt, 1, "01(a)", tmp_path / "rd")
    spawn("--task", "pr+1.x", "--run", "01(a)")
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "running\n"


def test_wait_pattern_is_escaped_not_a_regex(spawn):
    """Unescaped, `pr+1.x` would match `prr1x` and `01(a)` would match `01a`."""
    spawn("--task", "prr1x", "--run", "01a")
    assert MT.process_alive("prr1x", "01a")
    assert not MT.process_alive("pr+1.x", "01(a)")


@pytest.mark.parametrize("bad", ["soon", "0", "-1"])
def test_wait_rejects_a_bad_poll_interval(mt, review_run, monkeypatch, bad):
    monkeypatch.setenv("MT_REVIEW_POLL", bad)
    r = mt("review", "wait", "--round", "1", "--deadline", "0")
    assert r.code == 1 and "MT_REVIEW_POLL must be a positive number" in r.err


def test_default_wait_deadline_stays_under_the_bash_limit():
    """`review wait` runs under the Bash tool's 600 s limit: its default wait ends before it."""
    assert MT.REVIEW_DEADLINE < MT.BASH_LIMIT
    assert MT.build_parser().parse_args(["review", "wait", "--round", "1"]).deadline == MT.REVIEW_DEADLINE


def test_wait_deadline_reached(mt, review_run, spawn):
    spawn("--task", TASK, "--run", "01-initial")
    t0 = time.monotonic()
    r = mt("review", "wait", "--round", "1", "--deadline", "0.5")
    took = time.monotonic() - t0
    assert (r.code, r.out) == (0, "running\n")
    assert 0.4 <= took < 3


def test_wait_milestone_before_any_event_and_partial_line(mt, review_run, spawn, run_state):
    run, round_dir = review_run
    spawn("--task", TASK, "--run", "01-initial")
    mt("review", "wait", "--round", "1", "--deadline", "0")
    assert rnd(run_state(run), 1)["milestone"] == "starting"
    (round_dir / "events.jsonl").write_text(
        '{"kind":"stage","stage":"find"}\n{"kind":"agent_started","agent":"a"}\n{"kind":"agent_do'
    )
    mt("review", "wait", "--round", "1", "--deadline", "0")
    assert rnd(run_state(run), 1)["milestone"] == "find 0/1"


def test_wait_uses_injected_process_check(mt, review_run, isolate, monkeypatch):
    run, _ = review_run
    log = isolate.tmp / "pgrep.log"
    fake = isolate.tmp / "bin" / "fake-pgrep"
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{log}"\nexit "${{FAKE_PGREP_EXIT:-0}}"\n')
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("MT_PGREP", str(fake))
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "running\n"
    assert log.read_text().splitlines()[:3] == ["-f", "--", f"--task {TASK} --run 01-initial( |$)"]
    monkeypatch.setenv("FAKE_PGREP_EXIT", "1")
    (run / "revmux" / "round-1.json").write_text(FINDINGS.read_text())
    assert mt("review", "wait", "--round", "1", "--deadline", "0").out == "done\n"
    monkeypatch.setenv("FAKE_PGREP_EXIT", "3")
    r = mt("review", "wait", "--round", "1", "--deadline", "0")
    assert r.code == 1 and "failed (exit 3)" in r.err


def test_wait_round_never_started(mt, review_run):
    r = mt("review", "wait", "--round", "2", "--deadline", "0")
    assert r.code == 1 and "round 2 was never started" in r.err


def test_wait_without_revmux_task(mt, git_repo, tmp_path):
    init_run(mt, git_repo)
    start(mt, 1, "01-initial", tmp_path / "rd")
    r = mt("review", "wait", "--round", "1", "--deadline", "0")
    assert r.code == 1 and "revmux_task is not set" in r.err


def test_wait_negative_deadline(mt, review_run):
    r = mt("review", "wait", "--round", "1", "--deadline", "-1")
    assert r.code == 1 and "must not be negative" in r.err


def test_milestone_unit():
    events = [json.loads(line) for line in EVENTS.read_text().splitlines()]
    assert MT.milestone([]) == "starting"
    assert MT.milestone(events[:3]) == "find 0/2"
    assert MT.milestone(events[:9]) == "find 2/2"
    assert MT.milestone(events[:12]) == "synthesis 1/1"
    assert MT.milestone(events) == "verify 2/3 · 1 degraded"


# ---------------------------------------------------------------- fold_events


def round_lines() -> list[str]:
    """The real round's events.jsonl (trimmed), as the lines fold_events takes."""
    return EVENTS_ROUND.read_text(encoding="utf-8").splitlines(keepends=True)


def upto(lines: list[str], kind: str, agent: str) -> list[str]:
    """lines up to and including the first event of kind from agent."""
    for i, line in enumerate(lines):
        ev = json.loads(line)
        if ev["kind"] == kind and ev.get("agent") == agent:
            return lines[: i + 1]
    raise AssertionError(f"no {kind} from {agent}")


def fold(*events: object) -> dict:
    """Fold events (objects become JSON lines; a str is taken as a raw line, its "\\n" added)."""
    return MT.fold_events([(e if isinstance(e, str) else json.dumps(e)) + "\n" for e in events])


def by_stage(snap: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for a in snap["agents"]:
        out.setdefault(a["stage"], []).append(a["name"])
    return out


def agent(snap: dict, name: str) -> dict:
    return next(a for a in snap["agents"] if a["name"] == name)


def finding(fid: str, severity: str = "minor", **extra: object) -> dict:
    return {"id": fid, "severity": severity, "title": f"title {fid}", **extra}


def at(sec: int) -> str:
    return f"2026-11-06T21:51:{sec:02d}+02:00"


def test_fold_round_stages():
    snap = MT.fold_events(round_lines())
    assert snap["format_ok"] is True
    assert (snap["events"], snap["skipped"], snap["unknown"]) == (48, 0, 0)
    assert snap["stage"] == "verify"
    names = [s["name"] for s in snap["stages"]]
    assert names == ["find", "synthesis", "verify"]
    find, synthesis, verify = snap["stages"]
    assert find["finished"] == synthesis["started"] and synthesis["finished"] == verify["started"]
    assert verify["finished"] == agent(snap, "verify go-ask")["finished"] == snap["updated"]
    assert snap["started"] == find["started"] < snap["updated"]


def test_fold_round_agents_per_stage_and_states():
    snap = MT.fold_events(round_lines())
    assert by_stage(snap) == {
        "find": ["bugs+impl", "arch+quality", "docs+tests", "adversarial"],
        "synthesis": ["synthesis"],
        "verify": ["verify docs", "verify go-ask"],
    }
    assert {a["state"] for a in snap["agents"]} == {"done"}
    adv = agent(snap, "adversarial")
    assert adv["lenses"] == "adversarial" and adv["model"] == "gpt-6.1-sol"
    assert (adv["findings"], adv["result"]) == (4, "4 findings")
    assert adv["finished"] > adv["started"]
    assert agent(snap, "synthesis")["findings"] == 10
    vd = agent(snap, "verify docs")
    assert (vd["findings"], vd["result"], vd["lenses"]) == (None, "1 of 1 kept", "mcps/go-ask/docs")
    assert [r["text"] for r in agent(snap, "verify go-ask")["recent"]] == [
        "Reading the scope file and the answer code first.",
        "Done checking; recording verdicts.",
    ]
    assert agent(snap, "verify go-ask")["progress"].startswith("Bash sed -n 322,352p")
    assert snap["activity"]["agent"] == "verify go-ask"
    assert snap["activity"]["text"] == "Done checking; recording verdicts."


def test_fold_round_running_agents_mid_find():
    lines = round_lines()
    snap = MT.fold_events(upto(lines, "agent_done", "arch+quality"))
    assert snap["stage"] == "find" and snap["stages"][0]["finished"] is None
    states = {a["name"]: a["state"] for a in snap["agents"]}
    assert states == {"bugs+impl": "running", "arch+quality": "done", "docs+tests": "running", "adversarial": "running"}
    assert (snap["found"], snap["total"], snap["merged"]) == (1, 1, False)


def test_fold_round_finder_findings_replaced_by_synthesis():
    lines = round_lines()
    before = MT.fold_events(upto(lines, "agent_done", "bugs+impl"))
    assert before["merged"] is False
    assert before["found"] == before["total"] == 13
    assert {f["agent"] for f in before["findings"]} == {"bugs+impl", "arch+quality", "docs+tests", "adversarial"}
    snap = MT.fold_events(lines)
    assert snap["merged"] is True
    assert (snap["found"], snap["total"], len(snap["findings"])) == (13, 10, 10)
    assert {f["agent"] for f in snap["findings"]} == {"synthesis"}
    assert snap["counts"] == {"critical": 0, "major": 1, "minor": 9}
    assert snap["findings"][0]["severity"] == "major"  # most severe first
    first = snap["findings"][0]
    assert first["id"] == "adversarial-1" and first["sources"] == ["adversarial", "bugs+impl"]
    assert set(first) == {*MT.FINDING_TEXT, *MT.FINDING_NUMBER, *MT.FINDING_LIST, "agent"}
    assert snap["dropped"] == [] and snap["dropped_total"] == 0


def test_fold_round_verify_kept_total():
    lines = round_lines()
    mid = MT.fold_events(upto(lines, "agent_done", "verify docs"))
    assert mid["verify"] == {"kept": 1, "total": 1, "agents": 1}
    assert mid["stages"][-1]["finished"] is None
    assert agent(mid, "verify go-ask")["state"] == "running"
    assert MT.fold_events(lines)["verify"] == {"kept": 9, "total": 10, "agents": 2}


def test_fold_empty_input():
    snap = MT.fold_events([])
    assert snap["format_ok"] is True
    assert (snap["stage"], snap["stages"], snap["agents"], snap["findings"]) == ("", [], [], [])
    assert (snap["started"], snap["updated"], snap["activity"]) == (None, None, None)
    assert (snap["found"], snap["total"], snap["merged"]) == (0, 0, False)
    assert snap["counts"] == {"critical": 0, "major": 0, "minor": 0}
    assert snap["verify"] == {"kept": 0, "total": 0, "agents": 0}


def test_fold_skips_a_partial_last_line():
    lines = round_lines()
    whole = json.dumps({"kind": "agent_done", "agent": "verify go-ask", "text": "8 of 9 kept", "at": at(59)})
    partial = MT.fold_events([*upto(lines, "agent_done", "verify docs"), whole])  # complete JSON, no "\n" yet
    assert agent(partial, "verify go-ask")["state"] == "running"
    cut = MT.fold_events([*upto(lines, "agent_done", "verify docs"), whole[:20]])
    assert cut["skipped"] == 0 and cut["format_ok"] is True


def test_fold_skips_and_counts_bad_lines():
    snap = fold(
        "not json",
        "[1, 2]",
        '"text"',
        "3",
        "null",
        "",
        {"kind": "stage", "stage": "find", "at": at(1)},
    )
    assert snap["skipped"] == 5 and snap["events"] == 1  # the blank line is not counted
    assert snap["format_ok"] is True and snap["stage"] == "find"


def test_fold_ignores_and_counts_unknown_kinds():
    snap = fold(
        {"kind": "stage", "stage": "find"},
        {"kind": "agent_teleported", "agent": "a"},
        {"kind": ["agent_started"], "agent": "b"},
        {"agent": "c"},
    )
    assert (snap["events"], snap["unknown"]) == (1, 3)
    assert snap["agents"] == []


@pytest.mark.parametrize(
    "lines",
    [
        ["not json", "[]"],
        [json.dumps({"kind": "teleported"}), json.dumps({"no": "kind"})],
    ],
)
def test_fold_format_not_ok_without_a_known_kind(lines):
    assert MT.fold_events([f"{line}\n" for line in lines])["format_ok"] is False
    assert MT.fold_events([f"{line}\n" for line in [*lines, json.dumps({"kind": "stage"})]])["format_ok"] is True


def test_fold_missing_and_mistyped_fields_read_blank():
    snap = fold(
        {"kind": "stage"},
        {"kind": "agent_started"},  # no agent: no row
        {"kind": "agent_started", "agent": "a", "text": 5, "at": "yesterday"},
        {"kind": "findings", "agent": "a", "findings": [{}, "not a finding", {"id": 7, "line": "12", "sources": "x"}]},
        {"kind": "findings", "agent": "b", "findings": "none"},
        {"kind": "agent_done", "agent": "a"},
    )
    assert snap["stages"] == [{"name": "", "started": None, "finished": None}]
    a = agent(snap, "a")
    assert (a["lenses"], a["started"], a["finished"], a["result"], a["state"]) == ("", None, None, "", "done")
    assert snap["found"] == 2 and agent(snap, "b")["findings"] == 0
    blank = {**{k: "" for k in MT.FINDING_TEXT}, **{k: 0 for k in MT.FINDING_NUMBER}}
    assert snap["findings"] == [
        {**blank, "sources": [], "lenses": [], "agent": "a"},
        {**blank, "sources": [], "lenses": [], "agent": "a"},
    ]
    assert snap["started"] is None and snap["updated"] is None


@pytest.mark.parametrize(
    "text, want",
    [
        (r'"\ud800"', "\ufffd"),  # a lone high surrogate
        (r'"a\udfffb"', "a\ufffdb"),  # a lone low one
        (r'"\uDBFF"', "\ufffd"),  # upper-case hex
        (r'"\udc00\ud800"', "\ufffd\ufffd"),  # low before high: no pair
        (r'"\ud83d\ude00"', "\U0001f600"),  # a pair is one character and stays
        (r'"\\ud800"', "\\ud800"),  # an escaped backslash, then text: no escape
        ('"x\ud800"', "x\ufffd"),  # the code point itself
        (r'{"\ud800k": [1, {"v": "\udc00"}]}', {"\ufffdk": [1, {"v": "\ufffd"}]}),  # keys and nesting
        (r'{"n": 1.5, "b": true, "z": null}', {"n": 1.5, "b": True, "z": None}),
    ],
)
def test_revmux_json_replaces_unpaired_surrogates(text, want):
    got = MT.revmux_json(text)
    assert got == want
    json.dumps(got, ensure_ascii=False).encode("utf-8")  # strict UTF-8 can write it


def test_fold_unpaired_surrogates_read_as_replacement_characters():
    snap = fold(
        r'{"kind":"stage","stage":"find\ud800"}',
        r'{"kind":"agent_started","agent":"a\udc00","text":"bugs"}',
        r'{"kind":"agent_activity","agent":"a\udc00","text":"\ud800 read"}',
        r'{"kind":"findings","agent":"a\udc00","findings":[{"id":"x","severity":"minor","title":"t\udfff"}]}',
    )
    assert snap["stage"] == "find\ufffd" and snap["agents"][0]["name"] == "a\ufffd"
    assert snap["activity"]["text"] == "\ufffd read" and snap["findings"][0]["title"] == "t\ufffd"
    json.dumps(snap, ensure_ascii=False).encode("utf-8")


def test_fold_agent_stays_under_the_stage_of_its_start():
    snap = fold(
        {"kind": "stage", "stage": "find", "at": at(1)},
        {"kind": "agent_activity", "agent": "early", "text": "before its start"},
        {"kind": "agent_started", "agent": "slow", "text": "bugs", "at": at(2)},
        {"kind": "stage", "stage": "synthesis", "at": at(3)},
        {"kind": "agent_activity", "agent": "slow", "text": "late line", "at": at(4)},
        {"kind": "agent_started", "agent": "early", "at": at(5)},
    )
    assert by_stage(snap) == {"find": ["slow"], "synthesis": ["early"]}
    assert agent(snap, "slow")["activity"] == "late line"


def test_fold_retry_then_done():
    snap = fold(
        {"kind": "stage", "stage": "find"},
        {"kind": "agent_started", "agent": "docs+tests", "text": "docs, tests"},
        {"kind": "agent_retried", "agent": "docs+tests", "text": "agent docs+tests stalled for 2m"},
    )
    a = agent(snap, "docs+tests")
    assert (a["state"], a["retries"]) == ("retrying", 1)
    assert a["recent"][-1]["text"] == "retrying: agent docs+tests stalled for 2m"
    assert snap["activity"]["text"] == "retrying: agent docs+tests stalled for 2m"
    snap = fold(
        {"kind": "agent_started", "agent": "docs+tests"},
        {"kind": "agent_retried", "agent": "docs+tests", "text": "stalled"},
        {"kind": "agent_activity", "agent": "docs+tests", "text": "Reading again."},
        {"kind": "agent_retried", "agent": "docs+tests", "text": "stalled"},
        {"kind": "agent_progress", "agent": "docs+tests", "text": "Read a.go"},
        {"kind": "agent_done", "agent": "docs+tests", "text": "3 findings"},
    )
    a = agent(snap, "docs+tests")
    assert (a["state"], a["retries"], a["result"]) == ("done", 2, "3 findings")


def test_fold_degraded_agent_stays_degraded():
    snap = fold(
        {"kind": "stage", "stage": "verify", "at": at(1)},
        {"kind": "agent_started", "agent": "verify docs", "at": at(2)},
        {"kind": "agent_started", "agent": "verify src", "at": at(2)},
        {"kind": "agent_done", "agent": "verify src", "text": "4 of 4 kept", "at": at(5)},
        {"kind": "agent_degraded", "agent": "verify docs", "text": "exit 1", "at": at(6)},
        {"kind": "agent_activity", "agent": "verify docs", "text": "a late line", "at": at(7)},
    )
    a = agent(snap, "verify docs")
    assert (a["state"], a["result"], a["finished"]) == ("degraded", "exit 1", MT.event_time(at(6)))
    assert [r["text"] for r in a["recent"]] == ["degraded: exit 1", "a late line"]
    assert snap["verify"] == {"kept": 4, "total": 4, "agents": 1}  # a degraded group kept nothing
    assert snap["stages"][0]["finished"] == MT.event_time(at(6))


def test_fold_rate_limit():
    snap = fold(
        {"kind": "agent_started", "agent": "adversarial"},
        {"kind": "rate_limit", "agent": "adversarial", "text": "rejected"},
        {"kind": "agent_started", "agent": "bugs"},
        {"kind": "agent_done", "agent": "bugs", "text": "0 findings"},
        {"kind": "rate_limit", "agent": "bugs", "text": "allowed_warning"},
    )
    adv = agent(snap, "adversarial")
    assert adv["state"] == "rate-limited"
    assert adv["recent"] == [{"at": None, "kind": "rate_limit", "text": "rate limited: rejected"}]
    assert agent(snap, "bugs")["state"] == "done"
    snap = fold(
        {"kind": "agent_started", "agent": "adversarial"},
        {"kind": "rate_limit", "agent": "adversarial", "text": "limited"},
        {"kind": "agent_activity", "agent": "adversarial", "text": "carrying on"},
    )
    assert agent(snap, "adversarial")["state"] == "running"


def test_fold_finder_latest_findings_replace_its_list():
    snap = fold(
        {"kind": "stage", "stage": "find"},
        {"kind": "findings", "agent": "a", "findings": [finding("a-1"), finding("a-2")]},
        {"kind": "findings", "agent": "b", "findings": [finding("b-1", "major")]},
        {"kind": "findings", "agent": "a", "findings": [finding("a-3", "critical")]},
    )
    assert [f["id"] for f in snap["findings"]] == ["a-3", "b-1"]
    assert snap["found"] == snap["total"] == 2
    assert snap["counts"] == {"critical": 1, "major": 1, "minor": 0}


def test_fold_dropped_is_kept_apart():
    snap = fold(
        {"kind": "stage", "stage": "find"},
        {"kind": "findings", "agent": "a", "findings": [finding("a-1"), finding("a-2"), finding("a-3")]},
        {"kind": "stage", "stage": "synthesis"},
        {"kind": "agent_started", "agent": "synthesis", "text": "merging 3 findings"},
        {"kind": "dropped", "agent": "synthesis", "text": "1 findings dropped", "findings": [finding("a-3")]},
        {"kind": "findings", "agent": "synthesis", "findings": [finding("a-1")]},
        {"kind": "agent_done", "agent": "synthesis", "text": "1 findings"},
    )
    assert [f["id"] for f in snap["dropped"]] == ["a-3"] and snap["dropped_total"] == 1
    assert [f["id"] for f in snap["findings"]] == ["a-1"]
    assert (snap["found"], snap["total"]) == (3, 1)
    assert agent(snap, "synthesis")["recent"] == []  # a dropped event is no agent line


def test_fold_without_a_synthesis_stage():
    snap = fold(
        {"kind": "stage", "stage": "find"},
        {"kind": "agent_started", "agent": "solo", "text": "bugs"},
        {"kind": "findings", "agent": "solo", "findings": [finding("solo-1"), finding("solo-2", "major")]},
        {"kind": "agent_done", "agent": "solo", "text": "2 findings"},
        {"kind": "stage", "stage": "verify"},
        {"kind": "agent_started", "agent": "verify src"},
        {"kind": "agent_done", "agent": "verify src", "text": "1 of 2 kept, 1 lowered"},
    )
    assert snap["merged"] is False
    assert [f["id"] for f in snap["findings"]] == ["solo-2", "solo-1"]
    assert snap["found"] == snap["total"] == 2
    assert snap["verify"] == {"kept": 1, "total": 2, "agents": 1}


def test_fold_caps():
    many = [finding(f"m-{i}") for i in range(MT.FOLD_FINDINGS + 40)]
    many.append(finding("worst", "critical", body="b" * 5000, fix="f" * 3000))
    talk = [{"kind": "agent_activity", "agent": "a", "text": f"line {i}"} for i in range(8)]
    snap = fold(
        {"kind": "agent_started", "agent": "a", "text": "l" * 400},
        *talk,
        {"kind": "agent_progress", "agent": "a", "text": "p" * 400},
        {"kind": "findings", "agent": "a", "findings": many},
        {"kind": "dropped", "agent": "synthesis", "findings": many},
    )
    assert len(snap["findings"]) == MT.FOLD_FINDINGS and snap["total"] == MT.FOLD_FINDINGS + 41
    worst = snap["findings"][0]
    assert worst["id"] == "worst"  # the cap keeps the most severe
    assert len(worst["body"]) == MT.FOLD_BODY and worst["body"].endswith("…")
    assert len(worst["fix"]) == MT.FOLD_FIX and worst["fix"].endswith("…")
    assert snap["counts"]["minor"] == MT.FOLD_FINDINGS + 40
    assert len(snap["dropped"]) == MT.FOLD_FINDINGS and snap["dropped_total"] == MT.FOLD_FINDINGS + 41
    a = agent(snap, "a")
    assert len(a["lenses"]) == len(a["progress"]) == MT.FOLD_TEXT
    assert [r["text"] for r in a["recent"]] == [f"line {i}" for i in range(3, 8)]
    assert len(snap["activity"]["text"]) == MT.FOLD_TEXT  # the progress line came last


def test_fold_is_pure():
    lines = round_lines()
    assert MT.fold_events(iter(lines)) == MT.fold_events(lines)


# ---------------------------------------------------------------- review data (artifacts/review.js)


def review_data(run: Path) -> dict:
    """The payload in <run>/artifacts/review.js, read without mt's own parser."""
    text = (run / "artifacts" / "review.js").read_text(encoding="utf-8")
    head, tail = 'window.mtArtifact("review", ', ");\n"
    assert text.startswith(head) and text.endswith(tail), text[:80]
    return json.loads(text[len(head) : -len(tail)])


def data_round(run: Path, n: int) -> dict:
    return next(r for r in review_data(run)["rounds"] if r["round"] == n)


@pytest.fixture
def alive(monkeypatch) -> dict:
    """Every revmux process counts as running until alive["now"] is set False."""
    flag = {"now": True}
    monkeypatch.setattr(MT, "process_alive", lambda task, name: flag["now"])
    return flag


def wait(mt, n: int = 1) -> str:
    r = mt("review", "wait", "--round", str(n), "--deadline", "0")
    assert r.code == 0, r.err
    return r.out.strip()


def write_events(round_dir: Path, lines: list[str]) -> None:
    (round_dir / "events.jsonl").write_text("".join(lines), encoding="utf-8")


def snapshot_files(run: Path) -> tuple:
    """review.js and state.json, bytes and mtime: equal before and after a call that writes neither."""
    js, st = run / "artifacts" / "review.js", run / "state.json"
    return js.read_bytes(), js.stat().st_mtime_ns, st.read_bytes(), st.stat().st_mtime_ns


DROPPED = json.dumps({"kind": "dropped", "agent": "synthesis", "findings": [finding("docs+tests-3", body="dup")]})


def test_start_registers_review_and_writes_the_round_running(mt, review_run, run_state):
    run, round_dir = review_run
    state = run_state(run)
    art = next(a for a in state["artifacts"] if a["id"] == "review")
    assert (art["source"], art["hint"], art["html"]) == (str(run / "review.md"), "revmux review rounds", None)
    data = review_data(run)
    assert data["updated"] > 0 and [r["round"] for r in data["rounds"]] == [1]
    r1 = data["rounds"][0]
    assert (r1["run"], r1["state"], r1["milestone"], r1["verdict"]) == ("01-initial", "running", "starting", None)
    assert r1["findings"] == r1["questions"] == r1["dropped"] == []
    assert r1["counts"] == {"critical": 0, "major": 0, "minor": 0}
    assert r1["started"] == rnd(state, 1)["started"] and r1["finished"] is None
    assert r1["events"] == str(round_dir / "events.jsonl")
    assert r1["log"] == str(run / "revmux" / "round-1.log")
    live = r1["live"]
    assert live["format_ok"] is True and (live["events"], live["agents"], live["stage"]) == (0, [], "")
    assert rnd(state, 1)["live"] is None
    # render_changed skips the artifact until `review result` writes review.md
    assert mt("refresh").code == 0
    art = next(a for a in run_state(run)["artifacts"] if a["id"] == "review")
    assert art["html"] is None and not (run / "artifacts" / "review.html").exists()
    assert review_data(run) == data


def test_review_data_write_failure_only_warns(mt, git_repo, tmp_path, alive, monkeypatch, run_state):
    """A review.js that cannot be written never stops the round: start and wait warn and go on."""
    run = init_run(mt, git_repo)
    assert mt("set", f"revmux_task={TASK}").code == 0
    round_dir = tmp_path / "tasks" / TASK / "01-initial"
    round_dir.mkdir(parents=True)

    def fail(run: Path, aid: str, payload: dict) -> bool:
        raise OSError("disk full")

    monkeypatch.setattr(MT, "write_artifact_data", fail)
    r = mt("review", "start", "--round", "1", "--run", "01-initial", "--round-dir", str(round_dir))
    warning = f"mt: warning: artifact review: cannot write {run / 'artifacts' / 'review.js'}: disk full"
    assert r.code == 0 and warning in r.err
    assert rnd(run_state(run), 1)["started"], "the round is open"
    assert not (run / "artifacts" / "review.js").exists()

    write_events(round_dir, upto(round_lines(), "agent_done", "arch+quality"))
    r = mt("review", "wait", "--round", "1", "--deadline", "0")
    assert (r.code, r.out.strip()) == (0, "running") and warning in r.err
    assert rnd(run_state(run), 1)["live"]["agents_done"] >= 1, "the summary is saved all the same"


def test_wait_follows_a_growing_events_file(mt, review_run, alive, run_state):
    run, round_dir = review_run
    lines = round_lines()
    find = upto(lines, "agent_done", "arch+quality")
    write_events(round_dir, find)
    assert wait(mt) == "running"
    data = review_data(run)
    r1 = data["rounds"][0]
    assert (r1["state"], r1["milestone"]) == ("running", "find 1/4")
    assert r1["live"]["stage"] == "find" and r1["live"]["events"] == len(find)
    assert [f["id"] for f in r1["live"]["findings"]] == ["arch+quality-1"]
    state = run_state(run)
    assert rnd(state, 1)["live"] == {
        "format_ok": True,
        "stage": "find",
        "stages": ["find"],
        "agents_done": 1,
        "agents": 4,
        "counts": {"critical": 0, "major": 0, "minor": 1},
        "activity": r1["live"]["activity"],
        "updated": r1["live"]["updated"],
    }
    assert rnd(state, 1)["live"]["activity"]["agent"] == "arch+quality"
    assert state["activity"] == "Review round 1 · find 1/4"

    # more lines, the last one still being written: the data follows the complete ones
    synthesis = upto(lines, "agent_done", "synthesis")
    write_events(round_dir, [*synthesis, '{"kind":"stage","sta'])
    assert wait(mt) == "running"
    later = review_data(run)
    r1 = later["rounds"][0]
    assert later["updated"] > data["updated"]
    assert r1["milestone"] == "synthesis 1/1" and r1["live"]["events"] == len(synthesis)
    assert r1["live"]["merged"] is True and (r1["live"]["found"], r1["live"]["total"]) == (13, 10)
    summary = rnd(run_state(run), 1)["live"]
    assert summary["stages"] == ["find", "synthesis"] and summary["stage"] == "synthesis"
    assert (summary["agents_done"], summary["agents"]) == (5, 5)
    assert summary["counts"] == r1["live"]["counts"]

    # the whole round, polled several times within one wait
    write_events(round_dir, lines)
    assert mt("review", "wait", "--round", "1", "--deadline", "0.2").out == "running\n"
    r1 = data_round(run, 1)
    assert r1["milestone"] == "verify 2/2" and r1["live"]["verify"] == {"kept": 9, "total": 10, "agents": 2}
    assert rnd(run_state(run), 1)["live"]["agents_done"] == 7


def test_wait_with_unchanged_events_writes_nothing(mt, review_run, alive, run_state):
    run, round_dir = review_run
    write_events(round_dir, upto(round_lines(), "agent_done", "docs+tests"))
    assert wait(mt) == "running"
    before = snapshot_files(run)
    assert wait(mt) == "running"
    assert mt("review", "wait", "--round", "1", "--deadline", "0.2").out == "running\n"
    assert snapshot_files(run) == before
    # a line that changes the data but not the round's summary: review.js is rewritten, the state is not
    summary = rnd(run_state(run), 1)["live"]
    with open(round_dir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write('{"kind":"agent_tokens","agent":"bugs+impl","text":"12k"}\n')
    assert wait(mt) == "running"
    after = snapshot_files(run)
    assert after[0] != before[0] and after[2:] == before[2:]
    assert data_round(run, 1)["live"]["unknown"] == 1 and rnd(run_state(run), 1)["live"] == summary


def test_wait_failed_rewrites_the_round_failed(mt, review_run, alive, run_state):
    run, round_dir = review_run
    write_events(round_dir, upto(round_lines(), "agent_done", "arch+quality"))
    assert wait(mt) == "running"
    summary = rnd(run_state(run), 1)["live"]
    alive["now"] = False
    assert wait(mt) == "failed"
    r1 = data_round(run, 1)
    assert (r1["state"], r1["milestone"], r1["live"], r1["findings"]) == ("failed", "failed", None, [])
    assert rnd(run_state(run), 1)["live"] == summary, "the last summary stays; the dashboard reads the milestone"


def test_wait_and_result_save_unpaired_surrogates_as_replacement_characters(mt, review_run, alive, run_state):
    """A lone `\\ud800` escape in revmux's events or report never stops a strict UTF-8 state write."""
    run, round_dir = review_run
    write_events(
        round_dir,
        [
            r'{"kind":"stage","stage":"find\ud800"}' + "\n",
            r'{"kind":"agent_started","agent":"a","text":"bugs"}' + "\n",
            r'{"kind":"agent_activity","agent":"a","text":"read \udc00"}' + "\n",
        ],
    )
    assert wait(mt) == "running"
    r1 = rnd(run_state(run), 1)
    assert r1["live"]["activity"]["text"] == "read \ufffd" and r1["live"]["stages"] == ["find\ufffd"]
    assert r1["milestone"] == "find\ufffd 0/1"
    assert wait(mt) == "running", "a retry over the same log works too"

    report = json.loads(FINDINGS.read_text(encoding="utf-8"))
    report["findings"][0]["title"] = "\ud800 lock"
    path = round_dir / "report.json"
    path.write_text(json.dumps(report), encoding="ascii")  # json.dumps escapes the surrogate as \ud800
    assert "\\ud800 lock" in path.read_text(encoding="ascii")
    r = mt("review", "result", str(path), "--round", "1")
    assert r.code == 0, r.err
    assert rnd(run_state(run), 1)["findings"][0]["title"] == "\ufffd lock"
    assert "\ufffd lock" in (run / "review.md").read_text(encoding="utf-8")


def test_wait_done_keeps_the_round_running_until_its_result(mt, review_run, alive):
    run, round_dir = review_run
    write_events(round_dir, round_lines())
    shutil.copy(FINDINGS, run / "revmux" / "round-1.json")
    alive["now"] = False
    assert wait(mt) == "done"
    r1 = data_round(run, 1)
    assert (r1["state"], r1["milestone"]) == ("running", "report ready") and r1["live"]["events"] == 48


def test_result_writes_the_round_done_with_its_reports_findings(mt, review_run, alive, run_state):
    run, round_dir = review_run
    write_events(round_dir, [*round_lines(), DROPPED + "\n"])
    assert wait(mt) == "running"
    report = json.loads(FINDINGS.read_text())
    report["findings"][0].update(body="b" * 5000, fix="f" * 3000)
    path = run / "revmux" / "round-1.json"
    path.write_text(json.dumps(report))
    alive["now"] = False
    assert wait(mt) == "done"
    r = mt("review", "result", str(path), "--round", "1", "--not-gating", "adversarial-2=vendored")
    assert r.code == 0, r.err
    r1 = data_round(run, 1)
    assert (r1["state"], r1["verdict"], r1["live"]) == ("done", "3 gating", None)
    assert r1["counts"] == {"critical": 1, "major": 3, "minor": 2}
    assert [f["id"] for f in r1["findings"]] == [f["id"] for f in report["findings"]], "the report's order"
    first = r1["findings"][0]
    assert len(first["body"]) == MT.FOLD_BODY and len(first["fix"]) == MT.FOLD_FIX
    assert (first["file"], first["line"], first["confidence"]) == ("src/store.go", 88, 95)
    assert first["sources"] == ["bugs+impl", "adversarial"] and first["verdict"] == "confirmed"
    assert r1["findings"][1]["title"] == "Logout keeps the cookie <script>alert(1)</script>"
    assert [q["id"] for q in r1["questions"]] == ["q1"]
    assert r1["not_gating"] == [{"id": "adversarial-2", "reason": "vendored"}] and r1["deferred"] == []
    assert [f["id"] for f in r1["dropped"]] == ["docs+tests-3"], "dropped comes from the events, for every round"
    assert r1["finished"] == rnd(run_state(run), 1)["finished"] and r1["duration"] == pytest.approx(361.673)
    art = next(a for a in run_state(run)["artifacts"] if a["id"] == "review")
    assert art["html"] == str(run / "artifacts" / "review.html")


def test_a_rerecord_rewrites_the_round(mt, review_run, run_state):
    run, _ = review_run
    assert mt("review", "result", str(FINDINGS), "--round", "1").code == 0
    first = review_data(run)
    assert first["rounds"][0]["verdict"] == "4 gating"
    gate = ["--deferred", "adversarial-1=gate: docs at the end"]
    assert mt("review", "result", str(FINDINGS), "--round", "1", *gate).code == 0
    data = review_data(run)
    r1 = data["rounds"][0]
    assert data["updated"] > first["updated"] and r1["verdict"] == "3 gating"
    assert [(d["id"], d["reason"]) for d in r1["deferred"]] == [("adversarial-1", "gate: docs at the end")]
    # recorded from another report: the round's report is that file, and the tab shows its findings
    assert mt("review", "result", str(DEGRADED), "--round", "1").code == 0
    assert rnd(run_state(run), 1)["report"] == str(DEGRADED)
    r1 = data_round(run, 1)
    assert r1["verdict"] == "degraded" and [f["severity"] for f in r1["findings"]] == ["minor"]
    assert r1["degraded"] == ["adversarial"]


def test_a_second_round_keeps_the_first_rounds_findings(mt, review_run, alive, tmp_path, run_state):
    run, round_dir = review_run
    write_events(round_dir, [*round_lines(), DROPPED + "\n"])
    assert mt("review", "result", str(FINDINGS), "--round", "1").code == 0
    rd2 = tmp_path / "rd2"
    rd2.mkdir()
    start(mt, 2, "02-after-fix", rd2)
    r1, r2 = review_data(run)["rounds"]
    assert r1["state"] == "done" and len(r1["findings"]) == 6 and r1["findings"][0]["body"] == "..."
    assert [f["id"] for f in r1["dropped"]] == ["docs+tests-3"] and r1["live"] is None
    assert (r2["round"], r2["state"], r2["live"]["events"]) == (2, "running", 0)
    write_events(rd2, round_lines()[:5])
    assert wait(mt, 2) == "running"
    again, r2 = review_data(run)["rounds"]
    assert again == r1 and r2["live"]["events"] == 5


def test_render_changed_writes_the_review_payload_not_a_document(mt, review_run, run_state):
    run, _ = review_run
    assert mt("review", "result", str(FINDINGS), "--round", "1").code == 0
    before = review_data(run)
    md, js = run / "review.md", run / "artifacts" / "review.js"
    md.write_text(md.read_text() + "\nEdited by hand.\n")
    st = md.stat()
    os.utime(md, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    js.unlink()
    assert mt("refresh").code == 0
    assert "Edited by hand." in (run / "artifacts" / "review.html").read_text(), "the static page follows review.md"
    data = review_data(run)
    assert "html" not in data and "toc" not in data
    assert {k: v for k, v in data.items() if k != "updated"} == {k: v for k, v in before.items() if k != "updated"}


def test_bodies_and_fixes_stay_out_of_the_state(mt, review_run, alive, tmp_path, run_state):
    run, round_dir = review_run
    marked = finding("bugs+impl-9", "major", body="BODY-MARK", fix="FIX-MARK")
    write_events(round_dir, [json.dumps({"kind": "findings", "agent": "bugs+impl", "findings": [marked]}) + "\n"])
    assert wait(mt) == "running"
    assert "BODY-MARK" in data_round(run, 1)["live"]["findings"][0]["body"]
    report = json.loads(FINDINGS.read_text())
    report["findings"][0].update(body="REPORT-BODY", fix="REPORT-FIX")
    path = tmp_path / "round-1.json"
    path.write_text(json.dumps(report))
    assert mt("review", "result", str(path), "--round", "1").code == 0
    assert data_round(run, 1)["findings"][0]["body"] == "REPORT-BODY"
    for name in ("state.json", "state.js"):
        text = (run / name).read_text()
        assert not any(m in text for m in ("BODY-MARK", "FIX-MARK", "REPORT-BODY", "REPORT-FIX")), name


def test_a_report_that_is_gone_falls_back_to_the_state_summaries(mt, review_run, tmp_path, run_state):
    run, _ = review_run
    path = tmp_path / "r.json"
    shutil.copy(FINDINGS, path)
    assert mt("review", "result", str(path), "--round", "1").code == 0
    path.unlink()
    r1 = MT.review_payload(run, run_state(run))["rounds"][0]
    ids = [f["id"] for f in json.loads(FINDINGS.read_text())["findings"]]
    assert [f["id"] for f in r1["findings"]] == ids and len(ids) == 6
    assert r1["findings"][0]["title"] == "Session map written without the lock" and r1["findings"][0]["line"] == 88
    assert all(f["body"] == f["fix"] == "" for f in r1["findings"])
    assert [q["title"] for q in r1["questions"]] == ["Should sessions expire on restart?"]


def test_a_large_events_file_is_not_read(mt, review_run, alive, monkeypatch, run_state):
    run, round_dir = review_run
    lines = upto(round_lines(), "agent_done", "arch+quality")
    write_events(round_dir, lines)
    monkeypatch.setattr(MT, "EVENTS_CAP", len("".join(lines).encode()) - 1)
    assert wait(mt) == "running"
    r1 = data_round(run, 1)
    assert r1["live"] == {"truncated": True} and r1["dropped"] == []
    assert r1["milestone"] == "find 1/4", "the milestone still reads the file"
    assert rnd(run_state(run), 1)["live"] == {"truncated": True}


def test_round_snapshot_cap_and_missing_file(tmp_path, monkeypatch):
    assert MT.EVENTS_CAP == 8 * 1024 * 1024
    assert MT.round_snapshot(None) == MT.fold_events([]) == MT.round_snapshot(tmp_path / "none.jsonl")
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"kind":"stage","stage":"find"}\r\n{"kind":"stage","stage":"ver\xff')
    snap = MT.round_snapshot(path)
    assert snap["stage"] == "find" and snap["events"] == 1, "a CRLF line is complete, the partial one waits"
    monkeypatch.setattr(MT, "EVENTS_CAP", path.stat().st_size)
    assert MT.round_snapshot(path)["stage"] == "find", "a file of exactly the cap is read"
    monkeypatch.setattr(MT, "EVENTS_CAP", path.stat().st_size - 1)
    assert MT.round_snapshot(path) == {"truncated": True}


def test_live_round_is_only_the_latest_unfinished_round():
    def r(n: int, **kw: object) -> dict:
        return {"round": n, "started": 1.0, "finished": None, "milestone": "find 1/2", **kw}

    assert MT.live_round({}) is None and MT.live_round({"review": []}) is None
    assert MT.live_round({"review": [r(1)]}) == 1
    assert MT.live_round({"review": [r(2), r(1, finished=3.0)]}) == 2, "the highest number, not the list order"
    assert MT.live_round({"review": [r(1), r(2, finished=5.0)]}) is None, "an older round never is"
    assert MT.live_round({"review": [r(1, milestone="failed")]}) is None
    assert MT.live_round({"review": [r(1, milestone="report ready")]}) == 1
    assert MT.live_round({"review": [r(1)], "finished": 9.0}) is None, "a finished run follows nothing"
    assert MT.live_round({"review": [r(1, started=None)]}) is None


def test_a_finished_run_shows_its_unfinished_round_failed(mt, review_run, alive):
    run, _ = review_run
    assert mt("done", "--status", "stopped").code == 0
    assert wait(mt) == "running"
    r1 = data_round(run, 1)
    assert (r1["state"], r1["live"]) == ("failed", None)


# ---------------------------------------------------------------- verify-final


def write_lines(path: Path, lines: list[str]) -> None:
    path.write_text("".join(f"{line}\n" for line in lines))


TEN = [f"line {i}" for i in range(1, 11)]


@pytest.fixture
def origin_repo(git_repo: Path, tmp_path: Path) -> tuple[Path, Path]:
    """git_repo with a bare origin and a second clone `other` that pushes upstream edits."""
    write_lines(git_repo / "f.txt", TEN)
    commit(git_repo, "add f")
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    git(git_repo, "remote", "set-head", "origin", "main")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(bare), str(other))
    return git_repo, other


def feature_edit(repo: Path) -> str:
    """On branch `feature`, change line 5 of f.txt; return the reviewed sha."""
    git(repo, "checkout", "-q", "-b", "feature")
    lines = list(TEN)
    lines[4] = "line 5 changed on the branch"
    write_lines(repo / "f.txt", lines)
    (repo / "new.txt").write_text("branch file\n")
    return commit(repo, "feature work")


def upstream_edit(other: Path, line_index: int | None = None, path: str = "other.txt") -> None:
    if line_index is not None:
        lines = list(TEN)
        lines[line_index] = f"line {line_index + 1} changed upstream"
        write_lines(other / "f.txt", lines)
    else:
        (other / path).write_text("upstream\n")
    commit(other, "upstream")
    git(other, "push", "-q", "origin", "main")


def verify(mt, cwd: Path):
    return mt("review", "verify-final", cwd=cwd)


def test_verify_unchanged_after_clean_rebase_onto_moved_origin(mt, origin_repo, run_state):
    repo, other = origin_repo
    run = init_run(mt, repo)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    upstream_edit(other)
    git(repo, "fetch", "-q", "origin")
    git(repo, "rebase", "-q", "origin/main")
    assert git(repo, "rev-parse", "HEAD") != reviewed
    r = verify(mt, repo)
    assert (r.code, r.out) == (0, "unchanged\n"), r.err
    state = run_state(run)
    assert state["review_stale"] is False
    assert state["events"][-1]["text"].startswith("Reviewed content unchanged after finalize")


def test_verify_unchanged_after_upstream_edit_near_branch_hunk(mt, origin_repo, run_state):
    repo, other = origin_repo
    run = init_run(mt, repo)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    upstream_edit(other, line_index=7)  # line 8: inside the default 3-line context of the line-5 hunk
    git(repo, "fetch", "-q", "origin")
    git(repo, "rebase", "-q", "origin/main")
    # a context-sensitive diff comparison would call this changed; the replay onto the new base does not
    old_base = git(repo, "merge-base", "origin/main", reviewed)
    new_base = git(repo, "merge-base", "origin/main", "HEAD")
    u3 = [
        subprocess.run(
            ["git", "patch-id", "--stable"],
            cwd=repo,
            input=subprocess.run(["git", "diff", b, t], cwd=repo, capture_output=True, check=True).stdout,
            capture_output=True,
            check=True,
        ).stdout.split()[0]
        for b, t in ((old_base, reviewed), (new_base, "HEAD"))
    ]
    assert u3[0] != u3[1]
    assert verify(mt, repo).out == "unchanged\n"
    assert run_state(run)["review_stale"] is False


def test_verify_changed_after_extra_content_commit(mt, origin_repo, run_state):
    repo, _ = origin_repo
    run = init_run(mt, repo)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    (repo / "new.txt").write_text("branch file\nmore after review\n")
    commit(repo, "finalize fix")
    r = verify(mt, repo)
    assert (r.code, r.out) == (0, "changed\n")
    state = run_state(run)
    assert state["review_stale"] is True
    assert state["events"][-1]["text"].startswith("Review stale:")


def test_verify_unchanged_after_squash(mt, origin_repo, run_state):
    repo, _ = origin_repo
    run = init_run(mt, repo)
    feature_edit(repo)
    (repo / "second.txt").write_text("second\n")
    reviewed = commit(repo, "second commit")
    mt("set", f"reviewed_sha={reviewed}")
    git(repo, "reset", "-q", "--soft", "origin/main")
    commit(repo, "squashed")
    assert verify(mt, repo).out == "unchanged\n"
    assert run_state(run)["review_stale"] is False


def test_verify_without_origin(mt, git_repo, run_state):
    write_lines(git_repo / "f.txt", TEN)
    commit(git_repo, "add f")
    run = init_run(mt, git_repo)
    assert run_state(run)["has_origin"] is False
    reviewed = feature_edit(git_repo)
    mt("set", f"reviewed_sha={reviewed}")
    git(git_repo, "checkout", "-q", "main")
    (git_repo / "main.txt").write_text("main moved\n")
    commit(git_repo, "main moves")
    git(git_repo, "checkout", "-q", "feature")
    git(git_repo, "rebase", "-q", "main")
    assert verify(mt, git_repo).out == "unchanged\n"
    (git_repo / "new.txt").write_text("changed after review\n")
    commit(git_repo, "extra")
    assert verify(mt, git_repo).out == "changed\n"
    assert run_state(run)["review_stale"] is True


def local_base_run(mt, repo: Path, run_state) -> tuple[Path, str]:
    """Local main one commit ahead of origin/main, `branch-base` stored base_ref=main; return (run, review_base)."""
    (repo / "local.txt").write_text("unpushed\n")
    commit(repo, "unpushed on main")
    run = init_run(mt, repo)
    r = mt("branch-base", cwd=repo)
    assert r.code == 0, r.err
    assert r.json()["base_ref"] == "main"
    assert run_state(run)["base_ref"] == "main"
    return run, git(repo, "rev-parse", "HEAD")


def move_local_main(repo: Path) -> None:
    """Commit on local main (never pushed), then back to `feature`."""
    git(repo, "checkout", "-q", "main")
    (repo / "main.txt").write_text("main moved\n")
    commit(repo, "main moves")
    git(repo, "checkout", "-q", "feature")


def test_verify_with_local_base_unchanged_after_rebase_onto_moved_local_main(mt, origin_repo, run_state):
    repo, _ = origin_repo
    run, review_base = local_base_run(mt, repo, run_state)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    move_local_main(repo)
    git(repo, "rebase", "-q", "--onto", "main", review_base)
    assert git(repo, "rev-parse", "HEAD") != reviewed
    r = verify(mt, repo)
    assert (r.code, r.out) == (0, "unchanged\n"), r.err
    state = run_state(run)
    assert state["review_stale"] is False
    assert state["events"][-1]["text"].endswith("replay onto main)")
    # without base_ref the target is origin/main: both merge-bases are its tip, so main's new commit reads as changed
    state.pop("base_ref")
    (run / "state.json").write_text(json.dumps(state))
    assert verify(mt, repo).out == "changed\n"


def test_verify_with_local_base_changed_after_extra_content_commit(mt, origin_repo, run_state):
    repo, _ = origin_repo
    run, review_base = local_base_run(mt, repo, run_state)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    move_local_main(repo)
    git(repo, "rebase", "-q", "--onto", "main", review_base)
    (repo / "new.txt").write_text("branch file\nmore after review\n")
    commit(repo, "finalize fix")
    r = verify(mt, repo)
    assert (r.code, r.out) == (0, "changed\n")
    assert run_state(run)["review_stale"] is True


def test_verify_with_local_base_unchanged_after_squash(mt, origin_repo, run_state):
    repo, _ = origin_repo
    run, review_base = local_base_run(mt, repo, run_state)
    feature_edit(repo)
    (repo / "second.txt").write_text("second\n")
    reviewed = commit(repo, "second commit")
    mt("set", f"reviewed_sha={reviewed}")
    move_local_main(repo)
    git(repo, "rebase", "-q", "--onto", "main", review_base)
    git(repo, "reset", "-q", "--soft", "main")
    commit(repo, "squashed")
    assert git(repo, "rev-parse", "HEAD~1") == git(repo, "rev-parse", "main"), "the squash sits on the moved main"
    assert verify(mt, repo).out == "unchanged\n"
    state = run_state(run)
    assert state["review_stale"] is False
    # without base_ref the target is origin/main, so main's new commit under the squash reads as changed
    state.pop("base_ref")
    (run / "state.json").write_text(json.dumps(state))
    assert verify(mt, repo).out == "changed\n"


def test_verify_back_to_unchanged_clears_stale(mt, origin_repo, run_state):
    repo, _ = origin_repo
    run = init_run(mt, repo)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    (repo / "new.txt").write_text("x\n")
    commit(repo, "extra")
    assert verify(mt, repo).out == "changed\n"
    git(repo, "reset", "-q", "--hard", reviewed)
    assert verify(mt, repo).out == "unchanged\n"
    assert run_state(run)["review_stale"] is False


def indent_change(repo: Path) -> None:
    """Move `y()` out of its `if` block: a whitespace-only change that patch-id ignores."""
    (repo / "code.py").write_text("if x:\n    a()\ny()\n")
    commit(repo, "dedent y")


def code_feature(repo: Path) -> str:
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "code.py").write_text("if x:\n    a()\n    y()\n")
    (repo / "blob.bin").write_bytes(bytes(range(256)) * 4)
    return commit(repo, "feature with code and a binary")


def binary_change(repo: Path) -> None:
    data = bytearray(bytes(range(256)) * 4)
    data[100] ^= 0xFF
    (repo / "blob.bin").write_bytes(bytes(data))
    commit(repo, "binary edit")


def moved_line(repo: Path) -> str:
    """Branch adds `X` after line 3 of f.txt; returns the reviewed sha. The change moves it after line 7."""
    git(repo, "checkout", "-q", "-b", "feature")
    write_lines(repo / "f.txt", TEN[:3] + ["X"] + TEN[3:])
    return commit(repo, "add X")


def move_x(repo: Path) -> None:
    write_lines(repo / "f.txt", TEN[:7] + ["X"] + TEN[7:])
    commit(repo, "move X")


@pytest.mark.parametrize("change", [indent_change, binary_change], ids=["indentation", "binary"])
@pytest.mark.parametrize("rebased", [False, True], ids=["same-base", "rebased"])
@pytest.mark.parametrize("replay", [True, False], ids=["merge-tree", "fingerprint"])
def test_verify_sees_indentation_and_binary_changes(mt, origin_repo, run_state, monkeypatch, change, rebased, replay):
    repo, other = origin_repo
    if not replay:
        monkeypatch.setattr(MT, "replay_tree", lambda *a: None)  # a git without merge-tree --merge-base
    run = init_run(mt, repo)
    reviewed = code_feature(repo)
    mt("set", f"reviewed_sha={reviewed}")
    if rebased:
        upstream_edit(other)
        git(repo, "fetch", "-q", "origin")
        git(repo, "rebase", "-q", "origin/main")
        assert verify(mt, repo).out == "unchanged\n", "a clean rebase alone keeps the reviewed content"
    change(repo)
    r = verify(mt, repo)
    assert (r.code, r.out) == (0, "changed\n"), r.err
    assert run_state(run)["review_stale"] is True


@pytest.mark.parametrize("rebased", [False, True], ids=["same-base", "rebased"])
def test_verify_sees_a_line_moved_within_its_file(mt, origin_repo, run_state, rebased):
    repo, other = origin_repo
    run = init_run(mt, repo)
    reviewed = moved_line(repo)
    mt("set", f"reviewed_sha={reviewed}")
    if rebased:
        upstream_edit(other)
        git(repo, "fetch", "-q", "origin")
        git(repo, "rebase", "-q", "origin/main")
    move_x(repo)
    assert verify(mt, repo).out == "changed\n"
    assert run_state(run)["review_stale"] is True


def test_verify_conflicting_replay_is_changed(mt, origin_repo, run_state):
    """Upstream edited the reviewed line: the finalizer resolved a conflict, so HEAD was never reviewed."""
    repo, other = origin_repo
    run = init_run(mt, repo)
    reviewed = feature_edit(repo)
    mt("set", f"reviewed_sha={reviewed}")
    upstream_edit(other, line_index=4)
    git(repo, "fetch", "-q", "origin")
    r = subprocess.run(["git", "rebase", "-q", "origin/main"], cwd=repo, capture_output=True, check=False)
    assert r.returncode != 0
    lines = list(TEN)
    lines[4] = "line 5 changed on the branch"
    write_lines(repo / "f.txt", lines)
    git(repo, "add", "f.txt")
    subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"], cwd=repo, check=True)
    r = verify(mt, repo)
    assert (r.code, r.out) == (0, "changed\n")
    assert "conflicts" in run_state(run)["events"][-1]["text"]


def test_diff_fingerprint_keeps_whitespace_and_binary_and_drops_offsets(git_repo):
    write_lines(git_repo / "f.txt", TEN)
    base = commit(git_repo, "base")
    write_lines(git_repo / "f.txt", TEN[:5] + ["  new"] + TEN[5:])
    tip = commit(git_repo, "add indented")
    write_lines(git_repo / "f.txt", ["top"] + TEN)
    shifted_base = commit(git_repo, "shift")
    write_lines(git_repo / "f.txt", ["top"] + TEN[:5] + ["  new"] + TEN[5:])
    shifted_tip = commit(git_repo, "same change, moved down a line")
    fp = MT.diff_fingerprint
    assert fp(str(git_repo), base, tip) == fp(str(git_repo), shifted_base, shifted_tip)
    write_lines(git_repo / "f.txt", ["top"] + TEN[:5] + ["new"] + TEN[5:])
    dedented = commit(git_repo, "dedented")
    assert fp(str(git_repo), base, tip) != fp(str(git_repo), shifted_base, dedented)


def test_diff_fingerprint_ignores_the_users_diff_config(git_repo):
    """A redacting textconv driver, an external diff, no prefixes, color or copy detection must not reach it:
    the fingerprint is the same with and without them, and still sees the redacted word."""
    write_lines(git_repo / "f.txt", TEN)
    base = commit(git_repo, "base")
    write_lines(git_repo / "f.txt", TEN[:5] + ["SECRET"] + TEN[5:])
    tip = commit(git_repo, "add secret")
    fp = MT.diff_fingerprint
    plain = fp(str(git_repo), base, tip)
    (git_repo / ".git" / "info" / "attributes").write_text("* diff=redact\n")
    for key, value in [
        ("diff.redact.textconv", "sed s/SECRET/XXXXXX/"),
        ("diff.external", "true"),
        ("diff.noprefix", "true"),
        ("diff.mnemonicPrefix", "true"),
        ("color.ui", "always"),
        ("diff.renames", "copies"),
    ]:
        git(git_repo, "config", key, value)
    assert fp(str(git_repo), base, tip) == plain
    write_lines(git_repo / "f.txt", TEN[:5] + ["XXXXXX"] + TEN[5:])
    assert fp(str(git_repo), base, commit(git_repo, "redacted by hand")) != plain


@pytest.mark.parametrize(
    ("dirt", "path"),
    [
        ("modified", "src/a.txt"),
        ("staged", "src/a.txt"),
        ("untracked", "src/fix.txt"),
        ("deleted", "README.md"),
    ],
)
def test_verify_counts_uncommitted_task_changes_as_changed(mt, git_repo, run_state, dirt, path):
    """The finalizer left its fix uncommitted: HEAD equals the reviewed tree, but the tested tree is not HEAD's."""
    run = init_run(mt, git_repo)
    mt("set", f"reviewed_sha={git(git_repo, 'rev-parse', 'HEAD')}")
    target = git_repo / path
    if dirt == "deleted":
        target.unlink()
    else:
        target.write_text("uncommitted fix\n")
    if dirt == "staged":
        git(git_repo, "add", "--", path)
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "changed\n"), r.err
    assert f"uncommitted changes after finalize: {path}" in r.err
    state = run_state(run)
    assert state["review_stale"] is True and state["verified_sha"] == state["reviewed_sha"]
    assert f"uncommitted changes: {path}" in state["events"][-1]["text"]


def test_verify_ignores_revmux_and_the_restored_stash_paths(mt, git_repo, run_state):
    """In place `.revmux/` stays dirty (untracked files, edits put back), and once the restore is recorded
    (stash_restored) the user's stash_paths are dirty again: neither is the task's."""
    (git_repo / ".revmux").mkdir()
    (git_repo / ".revmux" / "profile.md").write_text("profile\n")
    commit(git_repo, "profile")
    run = init_run(mt, git_repo)
    mt("set", f"reviewed_sha={git(git_repo, 'rev-parse', 'HEAD')}")
    (git_repo / ".revmux" / "profile.md").write_text("the user's edit\n")
    (git_repo / ".revmux" / "tasks").mkdir()
    (git_repo / ".revmux" / "tasks" / "x.md").write_text("task\n")
    state = run_state(run)
    state["stash_paths"] = ["README.md"]
    state["stash_ref"] = "0" * 40
    (run / "state.json").write_text(json.dumps(state))
    (git_repo / "README.md").write_text("the user's stashed edit\n")
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "changed\n"), "while the stash holds README.md, a change to it is the task's"
    assert "uncommitted changes after finalize: README.md" in r.err
    assert mt("set", "stash_ref=", "stash_restored=ok").code == 0
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "unchanged\n"), r.err
    assert run_state(run)["review_stale"] is False


def test_verify_counts_stash_paths_changed_when_nothing_was_stashed(mt, git_repo, run_state):
    """`git rm --cached` left the path clean after the reset, so no stash was made and stash_ref was never
    set: an empty stash_ref is not a restore. A finalizer edit to that path is the task's until
    `stash_restored` records the restore."""
    run = init_run(mt, git_repo)
    mt("set", f"reviewed_sha={git(git_repo, 'rev-parse', 'HEAD')}")
    state = run_state(run)
    state["stash_paths"] = ["src/a.txt"]
    (run / "state.json").write_text(json.dumps(state))
    assert run_state(run)["stash_ref"] is None
    (git_repo / "src" / "a.txt").write_text("uncommitted finalizer fix\n")
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "changed\n"), r.err
    assert "uncommitted changes after finalize: src/a.txt" in r.err
    git(git_repo, "checkout", "-q", "--", "src/a.txt")
    git(git_repo, "rm", "-q", "--cached", "src/a.txt")  # restore=none staged the deletion again
    assert mt("set", "stash_restored=none").code == 0
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "unchanged\n"), r.err


# ---------------------------------------------------------------- verify-final errors


def test_verify_without_reviewed_sha(mt, git_repo, run_state):
    run = init_run(mt, git_repo)
    before = run_state(run)
    r = verify(mt, git_repo)
    assert r.code == 1 and "reviewed_sha is not set" in r.err
    assert run_state(run) == before


def test_verify_unknown_reviewed_sha(mt, git_repo):
    init_run(mt, git_repo)
    mt("set", "reviewed_sha=" + "f" * 40)
    r = verify(mt, git_repo)
    assert r.code == 1 and "is not a commit here" in r.err


@pytest.mark.parametrize(
    ("has_origin", "refs"), [(True, ["origin/trunk", "trunk"]), (False, ["trunk"])], ids=["origin", "no-origin"]
)
def test_default_branch_refs_one_order_for_merge_base_and_rebase_target(has_origin, refs):
    """`artifact changes` (merge_base) and verify-final (rebase_target) try the same refs in the same order."""
    assert MT.default_branch_refs({"default_branch": "trunk", "has_origin": has_origin}) == refs
    assert MT.default_branch_refs({"default_branch": "trunk", "has_origin": has_origin, "base_ref": None}) == refs


@pytest.mark.parametrize(
    ("base_ref", "refs"),
    [("trunk", ["trunk", "origin/trunk"]), ("origin/trunk", ["origin/trunk", "trunk"])],
    ids=["local", "origin"],
)
def test_default_branch_refs_put_base_ref_first(base_ref, refs):
    """A stored base_ref is tried first and not again."""
    assert MT.default_branch_refs({"default_branch": "trunk", "has_origin": True, "base_ref": base_ref}) == refs


def test_verify_without_any_rebase_target_compares_trees(mt, git_repo, run_state):
    """No origin/<default> and no <default>: nothing could be rebased, so the trees decide (exit 0, not a stop)."""
    run = init_run(mt, git_repo)
    state = run_state(run)
    state["default_branch"] = "trunk"
    (run / "state.json").write_text(json.dumps(state))
    reviewed = git(git_repo, "rev-parse", "HEAD")
    mt("set", f"reviewed_sha={reviewed}")
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "unchanged\n")
    assert "no rebase target (trunk)" in r.err
    assert run_state(run)["verified_sha"] == reviewed
    (git_repo / "README.md").write_text("after review\n")
    commit(git_repo, "extra")
    r = verify(mt, git_repo)
    assert (r.code, r.out) == (0, "changed\n")
    state = run_state(run)
    assert state["review_stale"] is True and state["verified_sha"] == reviewed


def test_verify_origin_without_its_default_falls_back_to_the_local_default(mt, git_repo, tmp_path, run_state):
    """origin added but never pushed (or a failed fetch): origin/main is missing, local main is the base."""
    write_lines(git_repo / "f.txt", TEN)
    commit(git_repo, "add f")
    bare = tmp_path / "never-pushed.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(git_repo, "remote", "add", "origin", str(bare))
    run = init_run(mt, git_repo)
    assert run_state(run)["has_origin"] is True
    reviewed = feature_edit(git_repo)
    mt("set", f"reviewed_sha={reviewed}")
    r = verify(mt, git_repo)
    assert (r.code, r.out, r.err) == (0, "unchanged\n", "")
    (git_repo / "new.txt").write_text("changed after review\n")
    commit(git_repo, "extra")
    assert verify(mt, git_repo).out == "changed\n"


def test_verify_from_main_checkout_in_worktree_mode(mt, git_repo, tmp_path):
    init_run(mt, git_repo)
    wt = tmp_path / "wt"
    git(git_repo, "worktree", "add", "-q", "-b", "wtb", str(wt))
    mt("set", f"worktree_path={wt.resolve()}", "reviewed_sha=" + git(git_repo, "rev-parse", "HEAD"))
    r = verify(mt, git_repo)
    assert r.code == 1 and "works in the worktree" in r.err
    assert verify(mt, wt).out == "unchanged\n"


def test_result_duration_falls_back_to_the_start_time(mt, review_run, tmp_path, run_state):
    run, _ = review_run
    report = json.loads(FINDINGS.read_text())
    del report["stats"]
    path = tmp_path / "nostats.json"
    path.write_text(json.dumps(report))
    assert mt("review", "result", str(path), "--round", "1").code == 0
    r1 = rnd(run_state(run), 1)
    assert r1["duration"] == pytest.approx(r1["finished"] - r1["started"])
