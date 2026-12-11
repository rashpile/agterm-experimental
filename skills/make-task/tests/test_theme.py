"""The shared theme: assets/theme.js in node with a stub DOM, theme.css's blocks, the home-screen icon, and the
files `mt init` writes into the run dir and the state root."""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, TESTS, init

ASSETS = TESTS.parent / "assets"
THEME_JS = ASSETS / "theme.js"
THEME_CSS = ASSETS / "theme.css"
ICON = ASSETS / "icon.png"

LIGHT_BG, DARK_BG = "#ffffff", "#16181d"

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
Object.defineProperty(globalThis, 'navigator', { value: opts.noNavigator ? undefined : opts.standalone === undefined ? {} : { standalone: opts.standalone }, configurable: true });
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
  titles: toggles.map(t => t.title), metas: metas.map(m => m.a.content), button: window.mtTheme.button(),
  listens: Object.keys(listeners), standalone: attrs['data-standalone'] === undefined ? null : attrs['data-standalone'] });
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


# ---------------------------------------------------------------- theme.js


def test_no_stored_choice_is_auto(tmp_path):
    [s] = run_theme(tmp_path)
    assert s["get"] == "auto" and s["theme"] is None and s["stored"] is None
    assert s["labels"] == ["Theme: auto"]
    assert s["metas"] == [LIGHT_BG, DARK_BG], "auto keeps each meta on its own media's background"
    assert s["listens"] == ["storage"]


@pytest.mark.parametrize(("stored", "bg"), [("light", LIGHT_BG), ("dark", DARK_BG)])
def test_a_stored_choice_is_applied_at_load(tmp_path, stored, bg):
    [s] = run_theme(tmp_path, stored=stored)
    assert s["get"] == stored and s["theme"] == stored
    assert s["labels"] == [f"Theme: {stored}"]
    assert s["metas"] == [bg, bg], "a chosen theme sets the bar colour whatever the system prefers"


@pytest.mark.parametrize("stored", ["sepia", "", "DARK"])
def test_an_unknown_stored_value_is_auto(tmp_path, stored):
    [s] = run_theme(tmp_path, stored=stored)
    assert s["get"] == "auto" and s["theme"] is None


def test_cycle_goes_auto_light_dark_auto_and_is_stored(tmp_path):
    snaps = run_theme(tmp_path, steps=[["cycle"], ["cycle"], ["cycle"]])
    assert [s["get"] for s in snaps] == ["auto", "light", "dark", "auto"]
    assert [s["theme"] for s in snaps] == [None, "light", "dark", None]
    assert [s["stored"] for s in snaps] == [None, "light", "dark", "auto"]
    assert [s["labels"] for s in snaps] == [["Theme: auto"], ["Theme: light"], ["Theme: dark"], ["Theme: auto"]]
    assert snaps[1]["titles"] == ["Colour theme: light (click for dark)"]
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
    assert snaps[0]["button"] == (
        '<button type="button" class="theme" data-theme-cycle="1" title="Colour theme: light (click for dark)">'
        "Theme: light</button>"
    )
    assert "Theme: dark</button>" in snaps[2]["button"]
    assert snaps[2]["labels"] == [], "no toggle on the page: nothing to relabel, no error"


def test_theme_js_exposes_no_setter_and_never_fetches():
    text = THEME_JS.read_text()
    assert not re.search(r"\bfetch\(", text)
    assert not re.search(r"--agterm-[\w-]+\s*:", text)
    api = re.search(r"window\.mtTheme = \{(.*?)\n  \};", text, re.DOTALL)
    assert api and re.findall(r"^    (\w+):", api.group(1), re.MULTILINE) == ["get", "cycle", "button"]


# ---------------------------------------------------------------- theme.css

PALETTE = {
    "light": {
        "bg": "#ffffff", "fg": "#1f2328", "run": "#0969da", "ok": "#1a7f37",
        "warn": "#9a6700", "bad": "#cf222e", "you": "#8250df",
        # the chart series of the analytics page
        "s1": "#257de0", "s2": "#f47230", "s3": "#00b894", "s4": "#f2a600", "s5": "#ee7fac", "s6": "#008a17",
        "s7": "#6a4ce2",
    },
    "dark": {
        "bg": "#16181d", "fg": "#e6e8eb", "run": "#58a6ff", "ok": "#3fb950",
        "warn": "#d29922", "bad": "#f85149", "you": "#bc8cff",
        "s1": "#338ced", "s2": "#e76624", "s3": "#00a888", "s4": "#d28e05", "s5": "#e24d8b", "s6": "#0aac23",
        "s7": "#9887ef",
    },
}  # fmt: skip


def css_block(selector: str) -> dict[str, str]:
    text = re.sub(r"/\*.*?\*/", "", THEME_CSS.read_text(), flags=re.DOTALL)
    m = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", text)
    assert m, selector
    return dict(re.findall(r"([\w-]+)\s*:\s*([^;]+);", m.group(1)))


def mt_vars(block: dict[str, str]) -> dict[str, str]:
    return {k.removeprefix("--mt-"): v for k, v in block.items() if k.startswith("--mt-")}


def test_theme_css_has_the_four_palette_blocks():
    text = THEME_CSS.read_text()
    assert mt_vars(css_block(":root")) == PALETTE["light"]
    assert "@media (prefers-color-scheme: dark)" in text
    media = text.split("@media (prefers-color-scheme: dark)", 1)[1]
    assert re.match(r'\s*\{\s*:root:not\(\[data-theme="light"\]\)', media)
    assert mt_vars(css_block(':root:not([data-theme="light"])')) == PALETTE["dark"]
    dark = css_block(':root[data-theme="dark"]')
    light = css_block(':root[data-theme="light"]')
    assert mt_vars(dark) == PALETTE["dark"] and dark["color-scheme"] == "dark"
    assert mt_vars(light) == PALETTE["light"] and light["color-scheme"] == "light"
    assert "color-scheme" not in css_block(":root"), "color-scheme follows data-theme only when it is set"


def test_theme_css_maps_agterm_over_the_palette_on_body():
    body = css_block("body")
    assert body["--bg"] == "var(--agterm-background, var(--mt-bg))"
    assert body["--fg"] == "var(--agterm-foreground, var(--mt-fg))"
    for name, n in (("run", 4), ("ok", 2), ("warn", 3), ("bad", 1), ("you", 5)):
        assert body[f"--{name}"] == f"var(--agterm-color-{n}, var(--mt-{name}))"
    assert body["--dim"] == "color-mix(in srgb, var(--fg) 58%, transparent)"
    assert body["--faint"] == "color-mix(in srgb, var(--fg) 14%, transparent)"
    assert body["--wash"] == "color-mix(in srgb, var(--fg) 5%, transparent)"
    assert "--mono" in body
    assert body["background"] == "var(--bg)" and body["color"] == "var(--fg)"


def test_theme_css_declares_no_agterm_variable():
    assert not re.search(r"--agterm-[\w-]+\s*:", THEME_CSS.read_text()), "agterm injects these; only read here"


# ---------------------------------------------------------------- the pages

# each page and where it sits: the run dir (dashboard, viewer), the state root (index), <run>/artifacts (doc)
PAGES = {"dashboard.html": "", "viewer.html": "", "index.html": "", "analytics.html": "", "doc.html": "../"}
GRUVBOX = ("#1d2021", "#ebdbb2", "#83a598", "#b8bb26", "#fabd2f", "#fb4934", "#d3869b")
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
    assert not [c for c in GRUVBOX if c in text.lower()], "the old fallbacks are gone"
    assert "var(--agterm-" not in text, "agterm's colours are read in theme.css only"
    assert not re.search(r"\.theme\b", text), "the toggle's look lives in theme.css beside mtTheme.button()"


def test_theme_css_styles_the_toggle():
    assert css_block(".theme, .pagebtn")["cursor"] == "pointer"
    assert ".theme:hover" in THEME_CSS.read_text() and ".theme:focus-visible" in THEME_CSS.read_text()


def test_theme_css_draws_all_runs_like_the_toggle_beside_it():
    # "← All runs" is a page button in the toggle's look, the two grouped at the right end of the .where line
    shared = css_block(".theme, .pagebtn")
    assert shared["border-radius"] == "6px" and shared["background"] == "var(--wash)"
    assert css_block("a.pagebtn")["text-decoration"] == "none"
    assert ".pagebtn:hover" in THEME_CSS.read_text() and ".pagebtn:focus-visible" in THEME_CSS.read_text()
    assert css_block(".ctl")["margin-left"] == "auto"
    assert css_block(".ctl .theme")["margin-left"] == "0", "the group, not the toggle, takes the free space"


def test_theme_css_clears_the_window_controls_only_on_the_home_screen():
    # an iPad home-screen web app: iPadOS draws its window controls over the top-left corner. theme.js marks <html>
    # with data-standalone there; `display-mode: standalone` alone does not match in an iPad web app
    text = re.sub(r"/\*.*?\*/", "", THEME_CSS.read_text(), flags=re.DOTALL)
    marked = r":root\[data-standalone\]\s+body"
    rule = re.search(marked + r"\s*\{([^}]*)\}", text)
    assert rule and re.search(r"padding-top:\s*calc\(env\(safe-area-inset-top[^;]*\+\s*32px\)", rule.group(1))
    assert re.search(marked + r"\s+\.doc\s+\[id\]\s*\{[^}]*scroll-margin-top:", text)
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
        ({"noNavigator": True, "display": False}, None),  # no navigator at all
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
    light = mt_vars(css_block(":root"))["bg"]
    dark = mt_vars(css_block(':root[data-theme="dark"]'))["bg"]
    assert (light, dark) == (LIGHT_BG, DARK_BG)
    assert f"light: '{LIGHT_BG}', dark: '{DARK_BG}'" in THEME_JS.read_text(), "theme.js sets the same colours"


def test_viewer_entry_pages_keep_the_theme_links(mt, git_repo):
    run = Path(init(mt, git_repo)["state_dir"])
    for tab in MT.VIEWER_TABS:
        text = (run / f"viewer-{tab}.html").read_text()
        assert '<link rel="stylesheet" href="theme.css">' in text and '<script src="theme.js"></script>' in text
    assert (run / "theme.css").is_file() and (run / "theme.js").is_file(), "the files they link sit beside them"


# ---------------------------------------------------------------- icon.png


def test_icon_is_a_180_square_png():
    data = ICON.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    length, kind = struct.unpack(">I4s", data[8:16])
    assert kind == b"IHDR" and length == 13
    assert struct.unpack(">II", data[16:24]) == (180, 180)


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
    assert [w for w in info["warnings"] if "theme" in w] == [warning]
    assert warning in run_state(run)["warnings"]
    assert (run / "dashboard.html").is_file() and (isolate.state_home / "index.html").is_file(), "the run goes on"
