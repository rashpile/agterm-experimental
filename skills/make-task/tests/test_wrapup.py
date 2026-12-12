"""mt wrapup: a finished run's wrapup page, written on demand by a background claude (sonnet, effort low)."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, Env, init_run, write_exec

# records its argv and the prompt (stdin); writes a page and names it, or with FAKE_CLAUDE_FAIL names none
FAKE_CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_CLAUDE_OUT/argv"
cat > "$FAKE_CLAUDE_OUT/prompt"
if [ -n "$FAKE_CLAUDE_FAIL" ]; then echo "no page today"; exit 0; fi
mkdir -p "$FAKE_CLAUDE_OUT/page"
echo '<!doctype html><title>wrapup</title>' > "$FAKE_CLAUDE_OUT/page/index.html"
echo "Wrote the page."
echo "WRAPUP_PAGE: $FAKE_CLAUDE_OUT/page/index.html"
"""


@pytest.fixture
def finished(
    mt: Callable[..., Any], git_repo: Path, isolate: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A run finished `not clean` whose profile has a wrapup companion, and a fake claude reachable only through
    the run's agent_path (not on this process's PATH, as from an agterm overlay or mt serve)."""
    skill = isolate.profile_dir / "companions" / "wrapup" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text("# wrapup\n")
    run = init_run(mt, git_repo)
    agent_bin = tmp_path / "agent-bin"
    write_exec(agent_bin / "claude", FAKE_CLAUDE)
    out = tmp_path / "claude-out"
    out.mkdir()
    monkeypatch.setenv("FAKE_CLAUDE_OUT", str(out))
    state = MT.load(run)
    state["agent_path"] = f"{agent_bin}{os.pathsep}{os.environ['PATH']}"
    MT.save(run, state)
    assert mt("--run", str(run), "done", "--status", "not clean").code == 0
    return run, out


def wrapup_art(run: Path) -> dict[str, Any] | None:
    return next((a for a in MT.load(run).get("artifacts") or [] if a.get("id") == "wrapup"), None)


def wait_job(run: Path) -> dict[str, Any]:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = MT.load(run).get("wrapup_job") or {}
        if job.get("status") != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("the wrapup worker did not finish")


def test_done_offers_the_wrapup_and_starting_it_writes_the_page(finished: tuple[Path, Path], isolate: Env) -> None:
    run, out = finished
    art = wrapup_art(run)
    assert art is not None and art["html"] is None
    assert art["command"] == MT.wrapup_command(run), "the dashboard's button runs `mt --run <run> wrapup`"

    started = MT.wrapup_start(run)
    assert started["status"] == "started"
    job = wait_job(run)
    assert job["status"] == "done", job
    page = (out / "page" / "index.html").resolve()
    assert job["page"] == str(page)
    art = wrapup_art(run)
    assert art is not None and art["html"] == str(page), "the button now opens the page"

    argv = (out / "argv").read_text().splitlines()
    assert argv[:7] == ["-p", "--model", "sonnet", "--effort", "low", "--permission-mode", "acceptEdits"]
    pages = MT.wrapup_pages_root()
    assert pages.is_dir() and pages.is_relative_to(isolate.tmp), "created, and never the real ~/workspace/tasks"
    assert argv[argv.index("--add-dir") + 1] == str(pages), "acceptEdits may write the pages root"
    prompt = (out / "prompt").read_text()
    assert str(Path(MT.load(run)["profile_dir"]) / "companions" / "wrapup" / "SKILL.md") in prompt
    assert "WRAPUP_PAGE: <absolute path" in prompt


def test_a_reply_without_a_page_fails_the_job_and_a_second_start_writes_it(
    finished: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, _ = finished
    monkeypatch.setenv("FAKE_CLAUDE_FAIL", "1")
    MT.wrapup_start(run)
    job = wait_job(run)
    assert job["status"] == "failed" and "WRAPUP_PAGE" in job["error"], job
    art = wrapup_art(run)
    assert art is not None and art["html"] is None and art["command"], "the button still offers to write it"

    monkeypatch.delenv("FAKE_CLAUDE_FAIL")
    assert MT.wrapup_start(run)["status"] == "started"
    assert wait_job(run)["status"] == "done"


def test_wrapup_refuses_an_unfinished_run(mt: Callable[..., Any], git_repo: Path, isolate: Env) -> None:
    skill = isolate.profile_dir / "companions" / "wrapup" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text("# wrapup\n")
    run = init_run(mt, git_repo)
    with pytest.raises(MT.MtError, match="has not finished"):
        MT.wrapup_start(run)


@pytest.mark.parametrize("why", ["stopped", "no wrapup companion"])
def test_done_offers_no_wrapup(mt: Callable[..., Any], git_repo: Path, isolate: Env, why: str) -> None:
    if why == "stopped":
        skill = isolate.profile_dir / "companions" / "wrapup" / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text("# wrapup\n")
    run = init_run(mt, git_repo)
    status = "stopped" if why == "stopped" else "not clean"
    assert mt("--run", str(run), "done", "--status", status).code == 0
    assert wrapup_art(run) is None
