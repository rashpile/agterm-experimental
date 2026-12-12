"""The shared theme: assets/theme.js in node with a stub DOM, theme.css's blocks, the home-screen icon, and the
files `mt init` writes into the run dir and the state root."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, TESTS, init

ASSETS = TESTS.parent / "assets"
THEME_JS = ASSETS / "theme.js"
THEME_CSS = ASSETS / "theme.css"
ICON = ASSETS / "icon.png"

NODE_HARNESS = r"""
const fs = require('fs');
const script = fs.readFileSync(process.argv[2], 'utf8');
const opts = JSON.parse(process.argv[3] || '{}');
// opts.stored: localStorage["mt-theme"] at load (absent when undefined); opts.throws: every storage access throws;
// opts.steps: ["cycle"] | ["storage", key, value] (another page stored value, then the storage event) | ["drop"]
// (the toggle element leaves the page). A snapshot is taken after load and after each step.
const attrs = {};
const root = { setAttribute(k, v) { attrs[k] = String(v); }, removeAttribute(k) { delete attrs[k]; } };
const meta = media => ({ a: { name: 'theme-color', media, content: '' },
  getAttribute(k) { return k in this.a ? this.a[k] : null; }, setAttribute(k, v) { this.a[k] = String(v); } });
const metas = [meta('(prefers-color-scheme: light)'), meta('(prefers-color-scheme: dark)')];
let toggles = [{ textContent: '', title: '' }];
const store = {};
if (opts.stored !== undefined) store['mt-theme'] = opts.stored;
const storage = {
  getItem(k) { if (opts.throws) throw new Error('SecurityError'); return k in store ? store[k] : null; },
  setItem(k, v) { if (opts.throws) throw new Error('SecurityError'); store[k] = String(v); },
};
const listeners = {};
globalThis.window = globalThis;
// opts.standalone: navigator.standalone (iOS home-screen app); opts.display: what matchMedia('(display-mode:
// standalone)') answers (true/false), "throw" to throw, absent for no matchMedia at all
Object.defineProperty(globalThis, 'navigator', {
  value: opts.standalone === undefined ? {} : { standalone: opts.standalone }, configurable: true });
if (opts.display !== undefined) globalThis.matchMedia = q => { if (opts.display === 'throw') throw new Error('no'); return { matches: q === '(display-mode: standalone)' && opts.display === true }; };
Object.defineProperty(globalThis, 'localStorage', { get() { if (opts.throws) throw new Error('SecurityError'); return storage; } });
globalThis.addEventListener = (t, f) => { listeners[t] = f; };
globalThis.document = {
  documentElement: root,
  querySelectorAll(sel) {
    if (sel === '[data-theme-cycle]') return toggles;
    if (sel === 'meta[name="theme-color"]') return metas;
    return [];
  },
};
const snaps = [];
const snap = () => snaps.push({
  get: window.mtTheme.get(), theme: attrs['data-theme'] === undefined ? null : attrs['data-theme'],
  stored: 'mt-theme' in store ? store['mt-theme'] : null, labels: toggles.map(t => t.textContent),
  metas: metas.map(m => m.a.content), button: window.mtTheme.button(),
  standalone: attrs['data-standalone'] === undefined ? null : attrs['data-standalone'] });
(0, eval)(script);
snap();
for (const step of opts.steps || []) {
  if (step[0] === 'cycle') window.mtTheme.cycle();
  else if (step[0] === 'storage') { if (step[2] === null) delete store[step[1]]; else store[step[1]] = step[2]; listeners.storage({ key: step[1] }); }
  else if (step[0] === 'drop') toggles = [];
  snap();
}
process.stdout.write(JSON.stringify(snaps));
"""


def run_theme(tmp_path: Path, **opts: Any) -> list[dict[str, Any]]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness = tmp_path / "theme-harness.js"
    harness.write_text(NODE_HARNESS)
    r = subprocess.run(
        [node, str(harness), str(THEME_JS), json.dumps(opts)], capture_output=True, text=True, check=False, timeout=30
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def css_block(selector: str) -> dict[str, str]:
    text = re.sub(r"/\*.*?\*/", "", THEME_CSS.read_text(), flags=re.DOTALL)
    m = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", text)
    assert m, selector
    return dict(re.findall(r"([\w-]+)\s*:\s*([^;]+);", m.group(1)))


def mt_vars(block: dict[str, str]) -> dict[str, str]:
    return {k.removeprefix("--mt-"): v for k, v in block.items() if k.startswith("--mt-")}


# the page backgrounds, read from theme.css: theme.js and every page's theme-color metas must carry the same two
LIGHT_BG = mt_vars(css_block(":root"))["bg"]
DARK_BG = mt_vars(css_block(':root[data-theme="dark"]'))["bg"]


# ---------------------------------------------------------------- theme.js


def test_no_stored_choice_is_auto(tmp_path):
    [s] = run_theme(tmp_path)
    assert s["get"] == "auto" and s["theme"] is None and s["stored"] is None
    assert s["labels"] == ["Theme: auto"]
    assert s["metas"] == [LIGHT_BG, DARK_BG], "auto keeps each meta on its own media's background"


@pytest.mark.parametrize(("stored", "bg"), [("light", LIGHT_BG), ("dark", DARK_BG)])
def test_a_stored_choice_is_applied_at_load(tmp_path, stored, bg):
    [s] = run_theme(tmp_path, stored=stored)
    assert s["get"] == stored and s["theme"] == stored
    assert s["labels"] == [f"Theme: {stored}"]
    assert s["metas"] == [bg, bg], "a chosen theme sets the bar colour whatever the system prefers"


@pytest.mark.parametrize("stored", ["sepia", ""])
def test_an_unknown_stored_value_is_auto(tmp_path, stored):
    [s] = run_theme(tmp_path, stored=stored)
    assert s["get"] == "auto" and s["theme"] is None


def test_cycle_goes_auto_light_dark_auto_and_is_stored(tmp_path):
    snaps = run_theme(tmp_path, steps=[["cycle"], ["cycle"], ["cycle"]])
    assert [s["get"] for s in snaps] == ["auto", "light", "dark", "auto"]
    assert [s["theme"] for s in snaps] == [None, "light", "dark", None]
    assert [s["stored"] for s in snaps] == [None, "light", "dark", "auto"]
    assert [s["labels"] for s in snaps] == [["Theme: auto"], ["Theme: light"], ["Theme: dark"], ["Theme: auto"]]
    assert [s["metas"] for s in snaps] == [
        [LIGHT_BG, DARK_BG],
        [LIGHT_BG, LIGHT_BG],
        [DARK_BG, DARK_BG],
        [LIGHT_BG, DARK_BG],
    ]


def test_throwing_storage_stays_auto_and_cycles_for_the_page(tmp_path):
    snaps = run_theme(tmp_path, stored="dark", throws=True, steps=[["cycle"]])
    assert snaps[0]["get"] == "auto" and snaps[0]["theme"] is None, "an unreadable store is auto"
    assert snaps[1]["get"] == "light" and snaps[1]["theme"] == "light", "the choice still applies to this page"


def test_storage_event_applies_another_pages_choice(tmp_path):
    snaps = run_theme(
        tmp_path,
        steps=[["storage", "mt-theme", "dark"], ["storage", "other", "light"], ["storage", "mt-theme", None]],
    )
    assert snaps[1]["get"] == "dark" and snaps[1]["theme"] == "dark"
    assert snaps[1]["labels"] == ["Theme: dark"] and snaps[1]["metas"] == [DARK_BG, DARK_BG]
    assert snaps[2]["get"] == "dark", "another key is ignored"
    assert snaps[3]["get"] == "auto" and snaps[3]["theme"] is None, "a removed choice is auto again"


def test_button_names_the_current_choice(tmp_path):
    snaps = run_theme(tmp_path, stored="light", steps=[["drop"], ["cycle"]])
    # the pages route clicks on [data-theme-cycle] to mtTheme.cycle()
    assert "data-theme-cycle" in snaps[0]["button"] and "Theme: light" in snaps[0]["button"]
    assert "Theme: dark" in snaps[2]["button"]
    assert snaps[2]["labels"] == [], "no toggle on the page: nothing to relabel, no error"


# ---------------------------------------------------------------- theme.css

# the names every page uses through theme.css's mapping on body
PALETTE_NAMES = ("bg", "fg", "run", "ok", "warn", "bad", "you")


def test_theme_css_palette_blocks_agree():
    light = mt_vars(css_block(":root"))
    assert set(PALETTE_NAMES) <= set(light)
    assert "@media (prefers-color-scheme: dark)" in THEME_CSS.read_text()
    dark = mt_vars(css_block(':root:not([data-theme="light"])'))  # the system's dark, unless light was chosen
    assert set(dark) == set(light) and dark != light, "the dark palette restates every colour"
    chosen_dark = css_block(':root[data-theme="dark"]')
    chosen_light = css_block(':root[data-theme="light"]')
    assert mt_vars(chosen_dark) == dark and chosen_dark["color-scheme"] == "dark"
    assert mt_vars(chosen_light) == light and chosen_light["color-scheme"] == "light"


def test_theme_css_maps_agterm_over_the_palette_on_body():
    body = css_block("body")
    for name in PALETTE_NAMES:
        assert re.fullmatch(rf"var\(--agterm-[\w-]+, var\(--mt-{name}\)\)", body[f"--{name}"]), name
    for name in ("dim", "faint", "wash", "mono"):
        assert f"--{name}" in body, name


# ---------------------------------------------------------------- the pages

# each page and where it sits: the run dir (dashboard, viewer), the state root (index), <run>/artifacts (doc)
PAGES = {"dashboard.html": "", "viewer.html": "", "index.html": "", "analytics.html": "", "doc.html": "../"}
WEB_APP_TAGS = (
    '<meta name="apple-mobile-web-app-capable" content="yes">',
    '<meta name="mobile-web-app-capable" content="yes">',
    '<meta name="apple-mobile-web-app-title" content="make-task">',
    '<meta name="apple-mobile-web-app-status-bar-style" content="default">',
    f'<meta name="theme-color" media="(prefers-color-scheme: light)" content="{LIGHT_BG}">',
    f'<meta name="theme-color" media="(prefers-color-scheme: dark)" content="{DARK_BG}">',
    '<link rel="apple-touch-icon" href="/icon.png">',
)


def head(page: str) -> str:
    m = re.search(r"<head>(.*?)</head>", (ASSETS / page).read_text(), re.DOTALL)
    assert m, page
    return m.group(1)


@pytest.mark.parametrize("page", sorted(PAGES))
def test_page_links_the_theme_files(page):
    up = PAGES[page]
    h = head(page)
    assert re.findall(r'<link rel="stylesheet" href="([^"]*)">', h) == [f"{up}theme.css"]
    assert re.findall(r'<script src="([^"]*)"></script>', h) == [f"{up}theme.js"]
    # theme.js runs before paint and finds the theme-color metas already in the document; theme.css comes
    # before the page's own <style>
    assert h.index('name="theme-color"') < h.index(f'<script src="{up}theme.js">')
    assert h.index(f'href="{up}theme.css"') < h.index("<style>")


@pytest.mark.parametrize("page", sorted(PAGES))
def test_page_declares_none_of_the_palette(page):
    text = (ASSETS / page).read_text()
    assert not re.search(r"--mt-[\w-]+\s*:", text), "the palette lives in theme.css"
    assert not re.search(r"--(bg|fg|dim|faint|wash|run|ok|warn|bad|you|mono)\s*:", text), "the mapping too"
    assert "var(--agterm-" not in text, "agterm's colours are read in theme.css only"


def test_theme_css_clears_the_window_controls_only_on_the_home_screen():
    # an iPad home-screen web app: iPadOS draws its window controls over the top-left corner. theme.js marks <html>
    # with data-standalone there; `display-mode: standalone` alone does not match in an iPad web app
    text = re.sub(r"/\*.*?\*/", "", THEME_CSS.read_text(), flags=re.DOTALL)
    marked = r":root\[data-standalone\]\s+body"
    rule = re.search(marked + r"\s*\{([^}]*)\}", text)
    assert rule and "padding-top" in rule.group(1)
    plain = re.sub(marked + r"[^{]*\{[^}]*\}", "", text)  # drop the marked rules, then look at the plain body ones
    body_rules = re.findall(r"(?<![\w.-])body\s*\{([^}]*)\}", plain)
    assert body_rules and not [r for r in body_rules if "padding" in r], "agterm and a browser tab keep the page where it was"


@pytest.mark.parametrize(
    ("opts", "marked"),
    [
        ({"standalone": True}, "1"),  # iOS / iPadOS home-screen web app
        ({"display": True}, "1"),  # a standalone app elsewhere (manifest)
        ({"standalone": False, "display": False}, None),  # a Safari tab
        ({}, None),  # no navigator.standalone and no matchMedia (old browsers)
        ({"display": "throw"}, None),
    ],
)
def test_theme_js_marks_a_home_screen_app(tmp_path, opts, marked):
    assert run_theme(tmp_path, **opts)[0]["standalone"] == marked


@pytest.mark.parametrize("page", sorted(PAGES))
def test_page_carries_the_web_app_tags(page):
    h = head(page)
    for tag in WEB_APP_TAGS:
        assert h.count(tag) == 1, tag


def test_theme_color_metas_carry_the_palette_backgrounds():
    # the pages' metas are checked against the same two in test_page_carries_the_web_app_tags
    js = THEME_JS.read_text()
    assert LIGHT_BG != DARK_BG and LIGHT_BG in js and DARK_BG in js, "theme.js sets theme.css's backgrounds"


# ---------------------------------------------------------------- mt init


def test_init_writes_the_theme_into_the_run_dir_and_the_root(mt, git_repo, isolate):
    info = init(mt, git_repo)
    run, root = Path(info["state_dir"]), isolate.state_home
    for name in ("theme.css", "theme.js"):
        assert (run / name).read_bytes() == (ASSETS / name).read_bytes(), name
        assert (root / name).read_bytes() == (ASSETS / name).read_bytes(), name
    assert (root / "icon.png").read_bytes() == ICON.read_bytes()
    assert not (run / "icon.png").exists(), "the icon is linked as /icon.png: the root only"
    assert not any("theme" in w for w in info["warnings"])


@pytest.mark.parametrize(
    ("where", "warning"),
    [
        ("run", "cannot write the theme files into the run dir: disk full"),
        ("root", "cannot write the theme files and icon into the state root: disk full"),
    ],
)
def test_init_warns_when_the_theme_files_cannot_be_written(
    mt, git_repo, isolate, monkeypatch, run_state, where, warning
):
    real = MT.atomic_write

    def fail(path: Path, text: str | bytes) -> None:
        in_root = path.parent.resolve() == isolate.state_home.resolve()
        if path.name == "theme.css" and in_root == (where == "root"):
            raise OSError("disk full")
        real(path, text)

    monkeypatch.setattr(MT, "atomic_write", fail)
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    assert warning in info["warnings"]
    assert warning in run_state(run)["warnings"]
    assert (run / "dashboard.html").is_file() and (isolate.state_home / "index.html").is_file(), "the run goes on"
