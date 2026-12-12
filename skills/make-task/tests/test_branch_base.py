"""`mt branch-base`: the base a task's branch starts from, and the move of a fresh worktree branch."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import commit, git, init_run


@pytest.fixture
def origin(git_repo: Path, tmp_path: Path) -> Path:
    """git_repo on `main` with a bare origin holding the same `main`."""
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    git(git_repo, "remote", "set-head", "origin", "main")
    return git_repo


def local_commit(repo: Path, name: str = "local.txt") -> str:
    """A commit on the checked-out branch that origin does not have."""
    (repo / name).write_text(f"{name}\n")
    return commit(repo, f"add {name}")


def origin_commit(repo: Path) -> str:
    """Put a commit on origin/main that local main lacks; return its sha."""
    sha = local_commit(repo, "upstream.txt")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    return sha


def sha(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", ref)


def worktree(mt, repo: Path, tmp_path: Path, start: str, branch: str = "task") -> Path:
    wt = (tmp_path / "wt").resolve()
    git(repo, "worktree", "add", "-q", "-b", branch, str(wt), start)
    assert mt("set", "mode=worktree", f"worktree_path={wt}").code == 0
    return wt


def branch_base(mt, cwd: Path) -> dict:
    """`mt branch-base` in cwd: the four keys SKILL.md reads from its one JSON line."""
    r = mt("branch-base", cwd=cwd)
    assert r.code == 0, r.err
    assert len(r.out.strip().splitlines()) == 1, "one JSON line"
    out = r.json()
    return {k: out[k] for k in ("base_ref", "ahead", "behind", "moved")}


# ---------------------------------------------------------------- worktree mode


def test_worktree_equal_no_move(mt, origin, tmp_path, run_state):
    run = init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    head = sha(wt, "HEAD")
    assert branch_base(mt, wt) == {"base_ref": "origin/main", "ahead": 0, "behind": 0, "moved": False}
    assert sha(wt, "HEAD") == head
    s = run_state(run)
    assert (s["base_ref"], s["base_ahead"], s["base_behind"]) == ("origin/main", 0, 0)
    assert s["events"][-1]["text"] == "Branch base origin/main"


def test_worktree_behind_no_move(mt, origin, tmp_path):
    origin_commit(origin)
    init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    head = sha(wt, "HEAD")
    assert branch_base(mt, wt) == {"base_ref": "origin/main", "ahead": 0, "behind": 1, "moved": False}
    assert sha(wt, "HEAD") == head


def test_worktree_ahead_moves_onto_local_main_and_keeps_untracked(mt, origin, tmp_path, run_state):
    local_commit(origin)
    local_commit(origin, "local2.txt")
    run = init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    plan = wt / "docs" / "plans" / "plan.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# plan\n")
    assert branch_base(mt, wt) == {"base_ref": "main", "ahead": 2, "behind": 0, "moved": True}
    assert sha(wt, "HEAD") == sha(origin, "main")
    assert git(wt, "branch", "--show-current") == "task"
    assert plan.read_text() == "# plan\n"
    assert (wt / "local2.txt").is_file()
    s = run_state(run)
    assert (s["base_ref"], s["base_ahead"], s["base_behind"]) == ("main", 2, 0)
    assert s["events"][-1]["text"] == "Worktree branch moved from origin/main to main: main is 2 ahead of origin/main"


def test_worktree_diverged_moves(mt, origin, tmp_path, run_state):
    origin_commit(origin)
    local_commit(origin)
    run = init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    assert branch_base(mt, wt) == {"base_ref": "main", "ahead": 1, "behind": 1, "moved": True}
    assert sha(wt, "HEAD") == sha(origin, "main")
    assert run_state(run)["events"][-1]["text"].endswith("main is 1 ahead of origin/main, 1 behind")


def test_worktree_started_at_main_no_move(mt, origin, tmp_path, run_state):
    """baseRef=head: the worktree starts at the checkout's HEAD, the local main."""
    local_commit(origin)
    run = init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "main")
    head = sha(wt, "HEAD")
    assert branch_base(mt, wt) == {"base_ref": "main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(wt, "HEAD") == head
    assert run_state(run)["events"][-1]["text"] == "Branch starts from main (1 ahead of origin/main)"


def test_worktree_on_own_branch_no_move(mt, origin, tmp_path):
    git(origin, "branch", "own", "origin/main")
    local_commit(origin)
    init_run(mt, origin)
    wt = (tmp_path / "wt").resolve()
    git(origin, "worktree", "add", "-q", str(wt), "own")
    local_commit(wt, "own.txt")
    assert mt("set", "mode=worktree", f"worktree_path={wt}").code == 0
    head = sha(wt, "HEAD")
    assert branch_base(mt, wt) == {"base_ref": "origin/main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(wt, "HEAD") == head


# ---------------------------------------------------------------- in place


def test_inplace_new_branch_from_ahead_main(mt, origin):
    local_commit(origin)
    init_run(mt, origin)
    git(origin, "checkout", "-q", "-b", "task")
    assert mt("set", "mode=inplace").code == 0
    head = sha(origin, "HEAD")
    assert branch_base(mt, origin) == {"base_ref": "main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(origin, "HEAD") == head


def test_inplace_own_branch_behind_main_tip(mt, origin):
    git(origin, "branch", "own", "origin/main")
    local_commit(origin)
    git(origin, "checkout", "-q", "own")
    init_run(mt, origin)
    assert mt("set", "mode=inplace").code == 0
    head = sha(origin, "HEAD")
    assert head == sha(origin, "origin/main")
    assert branch_base(mt, origin) == {"base_ref": "origin/main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(origin, "HEAD") == head


@pytest.mark.parametrize("checkout", [("-b", "own"), ("--detach",)])
def test_inplace_at_main_tip_starts_from_main(mt, origin, checkout):
    local_commit(origin)
    git(origin, "checkout", "-q", *checkout)
    init_run(mt, origin)
    assert mt("set", "mode=inplace").code == 0
    head = sha(origin, "HEAD")
    assert branch_base(mt, origin) == {"base_ref": "main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(origin, "HEAD") == head


def test_inplace_detached_at_origin_main(mt, origin):
    local_commit(origin)
    git(origin, "checkout", "-q", "--detach", "origin/main")
    init_run(mt, origin)
    assert mt("set", "mode=inplace").code == 0
    head = sha(origin, "HEAD")
    assert branch_base(mt, origin) == {"base_ref": "origin/main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(origin, "HEAD") == head


def test_inplace_inside_linked_worktree_never_moves(mt, origin, tmp_path, run_state):
    """init from a linked worktree sets worktree_path, but mode inplace keeps the user's branch where it is."""
    local_commit(origin)
    wt = (tmp_path / "wt").resolve()
    git(origin, "worktree", "add", "-q", "-b", "own", str(wt), "origin/main")
    run = init_run(mt, wt)
    assert run_state(run)["worktree_path"] == str(wt)
    assert mt("set", "mode=inplace").code == 0
    head = sha(wt, "HEAD")
    assert branch_base(mt, wt) == {"base_ref": "origin/main", "ahead": 1, "behind": 0, "moved": False}
    assert sha(wt, "HEAD") == head


def test_no_origin_leaves_nulls(mt, git_repo, run_state):
    run = init_run(mt, git_repo)
    git(git_repo, "checkout", "-q", "-b", "task")
    assert branch_base(mt, git_repo) == {"base_ref": None, "ahead": None, "behind": None, "moved": False}
    s = run_state(run)
    assert s.get("base_ref") is None and s.get("base_ahead") is None and s.get("base_behind") is None


def test_origin_without_default_branch_leaves_nulls(mt, git_repo, tmp_path, run_state):
    bare = tmp_path / "empty.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(git_repo, "remote", "add", "origin", str(bare))
    run = init_run(mt, git_repo)
    assert run_state(run)["has_origin"] is True
    assert branch_base(mt, git_repo) == {"base_ref": None, "ahead": None, "behind": None, "moved": False}
    assert run_state(run).get("base_ref") is None


# ---------------------------------------------------------------- guards and reruns


def test_refused_once_review_base_is_set(mt, origin, run_state):
    run = init_run(mt, origin)
    assert mt("head", "review_base", cwd=origin).code == 0
    before = run_state(run)
    r = mt("branch-base", cwd=origin)
    assert r.code == 1 and "branch-base runs before review_base is recorded" in r.err
    assert run_state(run) == before


def test_rerun_prints_stored_values_after_main_moved(mt, origin, tmp_path, run_state):
    local_commit(origin)
    run = init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    first = branch_base(mt, wt)
    assert first["moved"] is True
    assert mt("head", "review_base", cwd=wt).code == 0
    before = run_state(run)
    local_commit(origin, "later.txt")
    git(origin, "push", "-q", "origin", "main")  # main now equals origin/main: a fresh decision would differ
    assert branch_base(mt, wt) == {**first, "moved": False}
    assert run_state(run) == before
    assert any(e["text"].startswith("Worktree branch moved") for e in before["events"]), "the event keeps the move"


def test_reset_that_would_lose_a_change_fails_and_keeps_head(mt, origin, tmp_path, run_state):
    (origin / "README.md").write_text("hello\nlocal main\n")
    commit(origin, "edit readme on main")
    run = init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    head = sha(wt, "HEAD")
    (wt / "README.md").write_text("hello\nuncommitted\n")
    r = mt("branch-base", cwd=wt)
    assert r.code == 1 and "git reset -q --keep" in r.err
    assert sha(wt, "HEAD") == head
    assert (wt / "README.md").read_text() == "hello\nuncommitted\n"
    assert run_state(run).get("base_ref") is None


def test_worktree_mode_refuses_cwd_outside_worktree(mt, origin, tmp_path):
    local_commit(origin)
    init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    r = mt("branch-base", cwd=origin)
    assert r.code == 1 and "run mt from inside" in r.err
    assert sha(wt, "HEAD") == sha(origin, "origin/main")


@pytest.mark.parametrize("worktree_path", ["unset", "main checkout"])
def test_worktree_mode_refuses_outside_the_task_worktree(mt, origin, run_state, worktree_path):
    """mode=worktree with no worktree_path yet, or one naming the main checkout: the user's checkout, detached
    at origin/main while local main is ahead, would be reset. It refuses and changes nothing."""
    local_commit(origin)
    git(origin, "checkout", "-q", "--detach", "origin/main")
    run = init_run(mt, origin)
    assert mt("set", "mode=worktree").code == 0
    if worktree_path == "main checkout":
        assert mt("set", f"worktree_path={origin.resolve()}").code == 0
    assert run_state(run).get("worktree_path") == (None if worktree_path == "unset" else str(origin.resolve()))
    before = run_state(run)
    head = sha(origin, "HEAD")
    r = mt("branch-base", cwd=origin)
    assert r.code == 1 and "inside the task's worktree" in r.err
    assert sha(origin, "HEAD") == head == sha(origin, "origin/main")
    assert run_state(run) == before


def test_status_prints_base_keys(mt, origin, tmp_path):
    local_commit(origin)
    init_run(mt, origin)
    wt = worktree(mt, origin, tmp_path, "origin/main")
    branch_base(mt, wt)
    values = mt("status").json()["values"]
    assert (values["base_ref"], values["base_ahead"], values["base_behind"]) == ("main", 1, 0)
