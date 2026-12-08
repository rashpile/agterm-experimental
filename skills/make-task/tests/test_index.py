"""The run index: <state root>/index.json and index.js, kept by save(), and the page of all runs
(assets/index.html) that mt init copies into the state root, run in node with a stub DOM."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, TESTS, init, init_run

INDEX_PAGE = TESTS.parent / "assets" / "index.html"


def read_index(root: Path) -> dict[str, Any]:
    return json.loads((root / "index.json").read_text())


def index_from_js(root: Path) -> dict[str, Any]:
    m = re.fullmatch(r"window\.mtIndex\((.*)\);\n", (root / "index.js").read_text(), re.DOTALL)
    assert m, "index.js is one window.mtIndex(<json>) call"
    return json.loads(m.group(1))


# ---------------------------------------------------------------- the summary


def test_init_and_save_put_the_run_into_the_index(mt, git_repo, isolate):
    run = init_run(mt, git_repo, "Session store")
    root = isolate.state_home
    index = read_index(root)
    assert list(index) == [run.name]
    row = index[run.name]
    assert row["id"] == run.name and row["title"] == "Session store"
    assert row["branch"] == "main" and row["repo"].endswith("repo")
    assert row["phase"] is None and row["final_status"] is None and row["finished"] is None
    assert row["tasks_done"] == 0 and row["tasks_total"] == 0
    assert set(row) == {
        "id", "title", "repo", "branch", "phase", "activity", "now_kind", "error", "final_status",
        "started", "finished", "tasks_done", "tasks_total", "all_runs_hash",
    }  # fmt: skip
    assert row["all_runs_hash"] is True, "init copied the dashboard that honors #all-runs"
    assert index_from_js(root) == index

    assert mt("phase", "brainstorm").code == 0
    assert mt("activity", "Asking about storage", "--wait").code == 0
    row = read_index(root)[run.name]
    assert row["phase"] == "brainstorm" and row["activity"] == "Asking about storage" and row["now_kind"] == "wait"
    assert index_from_js(root)[run.name] == row


def test_run_summary_phase_and_tasks():
    state = {
        "phases": [
            {"id": "brainstorm", "status": "done"},
            {"id": "plan", "status": "done"},
            {"id": "exec", "status": "pending"},
        ],
        "tasks": [{"status": "done"}, {"status": "done"}, {"status": "run"}, {"status": "pending"}],
    }
    s = MT.run_summary(Path("/x/r1"), state)
    assert s["phase"] == "plan", "no running phase: the last one done"
    assert (s["tasks_done"], s["tasks_total"]) == (2, 4)
    state["phases"][2]["status"] = "error"
    assert MT.run_summary(Path("/x/r1"), state)["phase"] == "exec", "a failed phase is the current one"


def test_run_summary_of_an_old_run_without_keys():
    s = MT.run_summary(Path("/x/old"), {"title": "Old"})
    assert s["id"] == "old" and s["title"] == "Old"
    assert s["phase"] is None and s["started"] is None and s["final_status"] is None
    assert (s["tasks_done"], s["tasks_total"]) == (0, 0)
    assert s["all_runs_hash"] is False, "its copied dashboard predates #all-runs"


@pytest.mark.parametrize(("value", "want"), [(True, True), (False, False), (None, False), ("yes", False), (1, False)])
def test_run_summary_all_runs_hash_only_when_true(value, want):
    assert MT.run_summary(Path("/x/r"), {"all_runs_hash": value})["all_runs_hash"] is want


def test_index_js_is_ascii_and_escapes_markup():
    js = MT.index_js({"r": {"title": "</script><!-- & é"}})
    assert js.isascii()
    assert "<" not in js and ">" not in js and "&" not in js
    assert json.loads(js.removeprefix("window.mtIndex(").removesuffix(");\n")) == {"r": {"title": "</script><!-- & é"}}


# ---------------------------------------------------------------- writing it


def test_same_summary_writes_nothing(mt, git_repo, isolate, run_state):
    run = init_run(mt, git_repo)
    root = isolate.state_home
    before = ((root / "index.json").stat().st_ino, (root / "index.js").stat().st_ino)
    MT.save(run, run_state(run))  # the same state: the same summary
    assert ((root / "index.json").stat().st_ino, (root / "index.js").stat().st_ino) == before
    assert mt("event", "something happened").code == 0, "an event is not in the summary"
    assert ((root / "index.json").stat().st_ino, (root / "index.js").stat().st_ino) == before
    assert mt("activity", "Working").code == 0
    assert (root / "index.json").stat().st_ino != before[0]


@pytest.mark.parametrize("damage", ["missing", "garbage", "list"])
def test_index_rebuilt_from_every_run(mt, git_repo, isolate, damage):
    first = init_run(mt, git_repo, "First")
    second = init_run(mt, git_repo, "Second")
    root = isolate.state_home
    unreadable = root / "broken-run"
    unreadable.mkdir()
    (unreadable / "state.json").write_text("{not json")
    (root / "no-state").mkdir()
    if damage == "missing":
        (root / "index.json").unlink()
    else:
        (root / "index.json").write_text("{oops" if damage == "garbage" else "[1, 2]")
    assert mt("--run", str(second), "activity", "Working").code == 0
    index = read_index(root)
    assert sorted(index) == sorted([first.name, second.name]), "unreadable and state-less dirs are left out"
    assert index[first.name]["title"] == "First" and index[second.name]["activity"] == "Working"
    assert index_from_js(root) == index


def test_removed_run_leaves_the_index(mt, git_repo, isolate):
    first = init_run(mt, git_repo, "First")
    second = init_run(mt, git_repo, "Second")
    shutil.rmtree(first)
    assert mt("--run", str(second), "activity", "Working").code == 0
    assert list(read_index(isolate.state_home)) == [second.name]


def test_old_run_without_keys_is_indexed(mt, git_repo, isolate):
    root = isolate.state_home
    old = root / "old-run"
    old.mkdir(parents=True)
    MT.save(old, {"title": "Old run"})
    row = read_index(root)["old-run"]
    assert row["title"] == "Old run" and row["phase"] is None and row["tasks_total"] == 0
    assert row["all_runs_hash"] is False


def test_busy_lock_only_warns(mt, git_repo, isolate, monkeypatch, run_state):
    run = init_run(mt, git_repo)
    root = isolate.state_home
    before = (root / "index.json").read_text()
    monkeypatch.setattr(MT, "INDEX_LOCK_WAIT", 0.1)
    fd = os.open(root / "index.lock", os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        r = mt("activity", "Working")
    finally:
        os.close(fd)
    assert r.code == 0
    assert "run index not updated: another make-task command held" in r.err
    assert run_state(run)["activity"] == "Working", "the state is saved"
    assert (root / "index.json").read_text() == before


def test_index_failure_only_warns(mt, git_repo, isolate, monkeypatch, run_state):
    run = init_run(mt, git_repo)

    def boom(*a: Any) -> bool:
        raise RuntimeError("index exploded")

    monkeypatch.setattr(MT, "write_index", boom)
    r = mt("activity", "Working")
    assert r.code == 0 and "run index not updated: index exploded" in r.err
    assert run_state(run)["activity"] == "Working"


def test_run_outside_the_state_root_is_not_indexed(mt, git_repo, isolate):
    run = init_run(mt, git_repo)
    elsewhere = isolate.tmp / "elsewhere" / run.name
    shutil.copytree(run, elsewhere)
    before = (isolate.state_home / "index.json").read_text()
    r = mt("--run", str(elsewhere), "activity", "Working")
    assert r.code == 0 and "run index" not in r.err
    assert not (elsewhere.parent / "index.json").exists()
    assert (isolate.state_home / "index.json").read_text() == before, "the state root's index is not touched"


def test_init_puts_index_html_into_the_state_root(mt, git_repo, isolate):
    init(mt, git_repo)
    assert (isolate.state_home / "index.html").read_bytes() == INDEX_PAGE.read_bytes()


def test_init_warns_when_index_html_cannot_be_written(mt, git_repo, isolate, monkeypatch, run_state):
    real = MT.atomic_write

    def fail(path: Path, text: str) -> None:
        if path.name == "index.html":
            raise OSError("disk full")
        real(path, text)

    monkeypatch.setattr(MT, "atomic_write", fail)
    info = init(mt, git_repo)
    assert "cannot copy index.html: disk full" in info["warnings"]
    assert "cannot copy index.html: disk full" in run_state(Path(info["state_dir"]))["warnings"]


def test_init_without_the_dashboard_copy_leaves_all_runs_hash_unset(mt, git_repo, isolate, monkeypatch, run_state):
    real = MT.shutil.copyfile

    def fail(src: Any, dst: Any) -> Any:
        if Path(dst).name == "dashboard.html":
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(MT.shutil, "copyfile", fail)
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    assert "all_runs_hash" not in run_state(run)
    assert read_index(isolate.state_home)[run.name]["all_runs_hash"] is False


# ---------------------------------------------------------------- the page

NODE_HARNESS = r"""
const fs = require('fs');
const [script, input] = [fs.readFileSync(process.argv[2], 'utf8'), fs.readFileSync(process.argv[3], 'utf8')];
// opts.agterm: a window.agterm is there; opts.theme: the path of theme.js, evaluated before the page as its
// <head> loads it; opts.stored: the stored choice it reads; opts.clicks: selectors clicked after input.
// loading: the page's markup before the input runs.
const opts = JSON.parse(process.argv[4] || '{}');
const app = { innerHTML: '', listeners: {}, addEventListener(t, f) { this.listeners[t] = f; } };
const appended = [], rootAttrs = {}, store = {};
if (opts.stored) store['mt-theme'] = opts.stored;
globalThis.window = globalThis;
globalThis.document = {
  title: '', head: { appendChild(el) { appended.push(el.src); } },
  documentElement: { setAttribute(k, v) { rootAttrs[k] = String(v); }, removeAttribute(k) { delete rootAttrs[k]; } },
  getElementById: id => (id === 'app' ? app : null), createElement: () => ({ remove() {} }), querySelectorAll: () => [],
};
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: k => (k in store ? store[k] : null), setItem(k, v) { store[k] = String(v); } } });
globalThis.addEventListener = () => {};
globalThis.setInterval = () => 0;
if (opts.agterm) globalThis.agterm = { request: () => Promise.resolve({}) };
if (opts.theme) (0, eval)(fs.readFileSync(opts.theme, 'utf8'));
(0, eval)(script);
const loading = app.innerHTML;
(0, eval)(input);
for (const sel of opts.clicks || []) {
  const el = { dataset: {} };
  if (app.listeners.click) app.listeners.click({ target: { closest: s => (s === sel ? el : null) } });
}
process.stdout.write(JSON.stringify({ html: app.innerHTML, appended, loading,
  theme: rootAttrs['data-theme'] || null, stored: store['mt-theme'] || null }));
"""


def page_script() -> str:
    m = re.search(r"<script>(.*?)</script>", INDEX_PAGE.read_text(), re.DOTALL)
    assert m
    return m.group(1)


def run_index_page(
    tmp_path: Path,
    index_js: str,
    agterm: bool = False,
    theme: bool = False,
    stored: str = "",
    clicks: list[str] | None = None,
) -> dict[str, Any]:
    """Run the index page's script, then `index_js`, then each selector in `clicks`. theme: evaluate
    assets/theme.js first, as the page's <head> does, with `stored` as the stored choice. The result's
    `loading` is the page's markup before `index_js` ran."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness, script, inp = tmp_path / "harness.js", tmp_path / "page.js", tmp_path / "input.js"
    harness.write_text(NODE_HARNESS)
    script.write_text(page_script())
    inp.write_text(index_js)
    opts = {
        "agterm": agterm,
        "theme": str(INDEX_PAGE.parent / "theme.js") if theme else "",
        "stored": stored,
        "clicks": clicks or [],
    }
    r = subprocess.run(
        [node, str(harness), str(script), str(inp), json.dumps(opts)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def summary(rid: str, **kw: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "id": rid, "title": rid.title(), "repo": "~/workspace/api", "branch": "main", "phase": "exec",
        "activity": "Task 2", "now_kind": "", "error": None, "final_status": None, "started": 1000.0,
        "finished": None, "tasks_done": 2, "tasks_total": 5, "all_runs_hash": True,
    }  # fmt: skip
    s.update(kw)
    return s


def rows(html: str) -> list[str]:
    return re.findall(r'<a class="row" href="([^"]*)"', html)


def test_page_lists_runs_newest_first_with_links(tmp_path):
    index = {
        "old": summary("old", started=1000.0, finished=1600.0, final_status="clean", phase="finalize"),
        "new": summary("new", started=3000.0),
        "mid": summary("mid", started=2000.0, now_kind="wait", activity="Pick a mode"),
    }
    out = run_index_page(tmp_path, MT.index_js(index))
    html = out["html"]
    # #all-runs: a dashboard opened from here in agterm acts on no session
    assert rows(html) == ["new/dashboard.html#all-runs", "mid/dashboard.html#all-runs", "old/dashboard.html#all-runs"]
    assert out["appended"] and out["appended"][0].startswith("index.js?")
    assert 'Execute<span class="tasks">2/5</span>' in html
    assert '<span class="tag ok">clean</span>' in html and "Finalize" in html
    assert '<span class="tag wait">waiting for you</span>' in html and "Pick a mode" in html
    assert "10m 00s" in html, "a finished run shows how long it took"
    assert 'data-since="3000"' in html, "a running run ticks"
    assert ">api<" in html, "the project is the repo's name"


def test_page_rows_open_in_the_same_window(tmp_path):
    # the dashboard's "All runs" links back here, so a row needs no new window
    index = {"a": summary("a"), "b": summary("b", finished=1600.0, final_status="clean")}
    for agterm in (False, True):
        html = run_index_page(tmp_path, MT.index_js(index), agterm=agterm, theme=True)["html"]
        assert len(rows(html)) == 2 and "target=" not in html, agterm


def test_page_escapes_every_string(tmp_path):
    evil = "<img src=x onerror=alert(1)>"
    index = {
        'x"><b>': summary('x"><b>', title=evil, repo="~/<i>repo</i>", branch='"><u>', activity="</a><h1>pwn",
                           phase="<s>p</s>"),
    }  # fmt: skip
    html = run_index_page(tmp_path, MT.index_js(index))["html"]
    for raw in ("<img", "<i>repo", '"><u>', "<h1>pwn", "<s>p", '"><b>'):
        assert raw not in html, raw
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert rows(html) == ["x%22%3E%3Cb%3E/dashboard.html#all-runs"]


def test_page_shows_error_and_empty_index(tmp_path):
    html = run_index_page(tmp_path, MT.index_js({"r": summary("r", error="task 2 failed")}))["html"]
    assert '<span class="tag bad">error</span>' in html and "task 2 failed" in html
    html = run_index_page(tmp_path, MT.index_js({}))["html"]
    assert "No runs yet." in html and not rows(html)


def test_page_of_a_real_index(mt, git_repo, isolate, tmp_path):
    run = init_run(mt, git_repo, "Real run")
    assert mt("phase", "brainstorm").code == 0
    html = run_index_page(tmp_path, (isolate.state_home / "index.js").read_text())["html"]
    assert rows(html) == [f"{run.name}/dashboard.html#all-runs"]
    assert "Real run" in html and "Brainstorm" in html


def stale(html: str) -> list[str]:
    return re.findall(
        r'<div class="row stale"[^>]*><span class="project">[^<]*</span><span class="title">([^<]*)<', html
    )


@pytest.mark.parametrize("agterm", [False, True])
def test_page_opens_a_pre_all_runs_dashboard_only_in_a_browser(tmp_path, agterm):
    # a dashboard copied before #all-runs ignores the hash; in agterm it would close or focus the session its
    # state names, so the index opens nothing for it there
    index = {
        "new": summary("new", started=3000.0),
        "old": summary("old", started=2000.0, all_runs_hash=False),
        "older": {k: v for k, v in summary("older", started=1000.0).items() if k != "all_runs_hash"},
    }
    html = run_index_page(tmp_path, MT.index_js(index), agterm=agterm)["html"]
    if agterm:
        assert rows(html) == ["new/dashboard.html#all-runs"]
        assert stale(html) == ["Old", "Older"]
        assert "old/dashboard.html" not in html and "older/dashboard.html" not in html
        assert "predates All runs" in html
    else:
        assert rows(html) == [
            "new/dashboard.html#all-runs",
            "old/dashboard.html#all-runs",
            "older/dashboard.html#all-runs",
        ]
        assert not stale(html)


def test_page_in_agterm_escapes_a_stale_row(tmp_path):
    evil = "<img src=x onerror=alert(1)>"
    index = {"x": summary("x", title=evil, repo='"><b>', all_runs_hash=False)}
    html = run_index_page(tmp_path, MT.index_js(index), agterm=True)["html"]
    assert "<img" not in html and '"><b>' not in html
    assert stale(html) == ["&lt;img src=x onerror=alert(1)&gt;"]


def test_page_in_agterm_of_a_real_index(mt, git_repo, isolate, tmp_path):
    run = init_run(mt, git_repo, "Real run")
    old = isolate.state_home / "old-run"
    old.mkdir()
    MT.save(old, {"title": "Old run", "started": 1.0})
    html = run_index_page(tmp_path, (isolate.state_home / "index.js").read_text(), agterm=True)["html"]
    assert rows(html) == [f"{run.name}/dashboard.html#all-runs"]
    assert stale(html) == ["Old run"]


# ---------------------------------------------------------------- the theme toggle

TOGGLE = re.compile(r'<button type="button" class="theme" data-theme-cycle="1" title="[^"]*">Theme: (\w+)</button>')
HEADING = re.compile(r'<div class="top"><h1>make-task runs</h1><button [^>]*data-theme-cycle="1"')


def test_page_draws_the_theme_toggle_beside_the_title_in_a_browser(tmp_path):
    out = run_index_page(tmp_path, MT.index_js({"r": summary("r")}), theme=True, stored="light")
    assert HEADING.search(out["html"]) and TOGGLE.findall(out["html"]) == ["light"]
    assert out["theme"] == "light"
    # before index.js loads, and when it does not load at all
    assert HEADING.search(out["loading"]) and "Loading runs…" in out["loading"]
    failed = run_index_page(tmp_path, "", theme=True)
    assert TOGGLE.findall(failed["loading"]) == ["auto"]


def test_page_theme_toggle_click_cycles_the_choice(tmp_path):
    out = run_index_page(tmp_path, MT.index_js({}), theme=True, clicks=["[data-theme-cycle]"])
    assert out["stored"] == "light" and out["theme"] == "light"
    out = run_index_page(tmp_path, MT.index_js({}), clicks=["[data-theme-cycle]"])
    assert out["stored"] is None, "without theme.js a click does nothing and throws nothing"


def test_page_in_agterm_draws_no_toggle_and_keeps_its_markup(tmp_path):
    index = MT.index_js({"r": summary("r"), "old": summary("old", all_runs_hash=False)})
    plain = run_index_page(tmp_path, index, agterm=True)
    themed = run_index_page(tmp_path, index, agterm=True, theme=True, stored="dark")
    assert "data-theme-cycle" not in themed["html"] and "data-theme-cycle" not in themed["loading"]
    assert themed["html"] == plain["html"] and themed["html"].startswith("<h1>make-task runs</h1>")
    assert themed["loading"] == plain["loading"] == "", "the static Loading markup stays as it was"


def test_page_without_theme_js_draws_no_toggle(tmp_path):
    # an index.html copied before theme.js has no <script src="theme.js">
    out = run_index_page(tmp_path, MT.index_js({"r": summary("r")}))
    assert "data-theme-cycle" not in out["html"] and out["html"].startswith("<h1>make-task runs</h1>")
    assert rows(out["html"]) == ["r/dashboard.html#all-runs"]
