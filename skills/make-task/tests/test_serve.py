"""`mt serve`: serve.json, and the read-only HTTP server over the state root, run in a thread on 127.0.0.1 with a
free port (port 0) and stopped before each test ends; `mt init`'s autostart (serve_launch monkeypatched, never a
real process) and the dashboard addresses of init and `status`."""

from __future__ import annotations

import http.client
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from conftest import MT, MT_PATH, init, init_run

RUN = "repo-task-20261208-0100"


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes


def request(
    port: int,
    path: str,
    method: str = "GET",
    host: str | None = None,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> Reply:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers={"Host": host or f"127.0.0.1:{port}", **(headers or {})})
        resp = conn.getresponse()
        return Reply(resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read())
    finally:
        conn.close()


def own(port: int) -> dict[str, str]:
    """The Referer the run's own page sends with a script it loads (no Sec-Fetch-* on a plain-http address)."""
    return {"Referer": f"http://127.0.0.1:{port}/{RUN}/dashboard.html"}


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[Any, Path]]:
    """(server, root): a state root with index.html, a run with its pages and a wrapup page outside the root."""
    root = (tmp_path / "state").resolve()
    run = root / RUN
    (run / "artifacts").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>runs</title>")
    (root / "index.js").write_text("window.mtIndex({});\n")
    (run / "dashboard.html").write_text("<!doctype html><title>dash</title>")
    (run / "state.js").write_text("window.mtState({});\n")
    (run / "artifacts" / "plan.js").write_text('window.mtArtifact("plan", {});\n')
    wrap = (tmp_path / "wrapups" / "task").resolve()
    (wrap / "img").mkdir(parents=True)
    (wrap / "index.html").write_text("<!doctype html><title>wrapup</title>")
    (wrap / "img" / "a.svg").write_text("<svg/>")
    (wrap / "app.js").write_text("window.mtState({});\n")
    (wrap / "mod.mjs").write_text("export {};\n")
    (tmp_path / "secret.txt").write_text("secret")
    (wrap / "out.txt").symlink_to(tmp_path / "secret.txt")
    (run / "leak.txt").symlink_to(tmp_path / "secret.txt")
    state = {"artifacts": [{"id": "wrapup", "html": str(wrap / "index.html"), "source": str(wrap / "index.html")}]}
    (run / "state.json").write_text(json.dumps(state))
    srv = MT.MtServe(root, ["127.0.0.1"], 0, log=lambda text: None)
    srv.start()
    try:
        yield srv, root
    finally:
        srv.stop()


# ---------------------------------------------------------------- serve.json


def write_config(isolate: Any, data: Any) -> None:
    isolate.config_home.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data)
    (isolate.config_home / "serve.json").write_text(text)


def test_serve_config_defaults_without_a_file(isolate):
    assert MT.serve_config() == {"listen": ["127.0.0.1"], "port": 8733, "autostart": True}


def test_serve_config_lists_loopback_first_once(isolate):
    write_config(isolate, {"listen": ["10.0.0.2", "127.0.0.1", "10.0.0.2"], "port": 9000, "autostart": False})
    assert MT.serve_config() == {"listen": ["127.0.0.1", "10.0.0.2"], "port": 9000, "autostart": False}


@pytest.mark.parametrize(
    ("data", "phrase"),
    [
        ({"listen": ["0.0.0.0"]}, "'0.0.0.0' is not allowed"),
        ({"listen": ["::1"]}, "'::1' is not allowed"),
        ({"listen": ["fe80::1"]}, "is not allowed"),
        ({"listen": [""]}, "'' is not allowed"),
        ({"listen": ["mac.local"]}, "is not allowed"),
        ({"listen": [10]}, "is not allowed"),
        ({"listen": "10.0.0.2"}, "listen must be a list"),
        ({"port": 0}, "port must be"),
        ({"port": 70000}, "port must be"),
        ({"port": "8733"}, "port must be"),
        ({"port": True}, "port must be"),
        ({"autostart": "yes"}, "autostart must be"),
        ({"listn": []}, "unknown key(s) listn"),
        ([], "must be a JSON object"),
        ("{not json", "not valid JSON"),
    ],
)
def test_serve_config_refuses_bad_values(isolate, data, phrase):
    write_config(isolate, data)
    with pytest.raises(MT.MtError) as e:
        MT.serve_config()
    assert phrase in str(e.value) and "serve.json" in str(e.value)


# ---------------------------------------------------------------- answers


def test_serves_pages_and_scripts(served):
    srv, _ = served
    r = request(srv.port, f"/{RUN}/dashboard.html")
    assert r.status == 200 and r.body == b"<!doctype html><title>dash</title>"
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-length"] == str(len(r.body))

    for path in (f"/{RUN}/state.js", f"/{RUN}/state.js?123", f"/{RUN}/state.js?t=1#x"):
        r = request(srv.port, path, headers=own(srv.port))
        assert r.status == 200 and r.body == b"window.mtState({});\n", path
        assert r.headers["content-type"].startswith("text/javascript")
    assert request(srv.port, f"/{RUN}/artifacts/plan.js", headers=own(srv.port)).status == 200

    r = request(srv.port, "/")
    assert r.status == 200 and b"runs" in r.body
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert request(srv.port, "/index.js", headers=own(srv.port)).status == 200


def test_head_has_headers_and_no_body(served):
    srv, _ = served
    r = request(srv.port, f"/{RUN}/dashboard.html", method="HEAD")
    assert r.status == 200 and r.body == b""
    assert r.headers["content-length"] == str(len(b"<!doctype html><title>dash</title>"))
    assert r.headers["content-type"] == "text/html; charset=utf-8"


def test_serves_the_theme_and_the_icon_with_their_types(served):
    srv, root = served
    assert MT.SERVE_TYPES[".css"] == "text/css; charset=utf-8" and MT.SERVE_TYPES[".png"] == "image/png"
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
    (root / "theme.css").write_text("body { color: red; }\n")
    (root / "icon.png").write_bytes(png)
    (root / RUN / "theme.css").write_text("/* run */\n")
    for path, body, ctype in (
        ("/theme.css", b"body { color: red; }\n", "text/css; charset=utf-8"),
        (f"/{RUN}/theme.css", b"/* run */\n", "text/css; charset=utf-8"),
        ("/icon.png", png, "image/png"),
    ):
        r = request(srv.port, path, headers=own(srv.port))
        assert r.status == 200 and r.body == body, path
        assert r.headers["content-type"] == ctype, path
        assert r.headers["x-content-type-options"] == "nosniff", path
    assert request(srv.port, "/icon.png").status == 200, "a home screen fetches the icon without a Referer"


def test_serves_a_proof_frame_and_the_proof_view(served):
    """viewer-proof.html loads its frames from <run>/proof/ beside it."""
    srv, root = served
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
    (root / RUN / "proof").mkdir()
    (root / RUN / "proof" / "s1.png").write_bytes(png)
    (root / RUN / "viewer-proof.html").write_text('<!doctype html><body data-tab="proof">')
    viewer = {"Referer": f"http://127.0.0.1:{srv.port}/{RUN}/viewer-proof.html"}
    for headers in (viewer, {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "image"}):
        r = request(srv.port, f"/{RUN}/proof/s1.png", headers=headers)
        assert r.status == 200 and r.body == png, headers
        assert r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff"
    r = request(srv.port, f"/{RUN}/viewer-proof.html")
    assert r.status == 200 and b'data-tab="proof"' in r.body
    assert request(srv.port, f"/{RUN}/proof/missing.png", headers=viewer).status == 404


def test_marker_names_the_bound_addresses(served):
    srv, _ = served
    r = request(srv.port, "/.mt-serve")
    assert r.status == 200 and r.headers["content-type"] == "application/json"
    marker = json.loads(r.body)
    assert marker == {
        "mt_serve": 1,
        "pid": MT.os.getpid(),
        "listen": ["127.0.0.1"],
        "port": srv.port,
        "post_changes": True,
        "changes_js": True,
        "post_wrapup": True,
    }
    assert request(srv.port, "/.mt-serve?x=1").status == 200


@pytest.mark.parametrize(
    "path",
    [
        f"/{RUN}/../../secret.txt",
        "/%2e%2e/secret.txt",
        f"/{RUN}/%2E%2E/%2e%2e/secret.txt",
        f"/{RUN}/%2e%2e%2f%2e%2e%2fsecret.txt",
        f"/{RUN}/./state.js",
        "/.hidden",
        f"/{RUN}/.state.json.tmp",
        f"/{RUN}",
        f"/{RUN}/",
        f"/{RUN}/artifacts",
        f"/{RUN}/missing.js",
        f"/{RUN}/leak.txt",
        f"/{RUN}/state.js%00.html",
        "/%ff",
        "http://127.0.0.1/index.html",
    ],
)
def test_refuses_paths_outside_or_hidden(served, path):
    srv, _ = served
    r = request(srv.port, path, headers=own(srv.port))
    assert r.status == 404, path
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"


def test_refuses_methods_other_than_get_and_head(served):
    srv, _ = served
    for method in ("POST", "PUT", "DELETE", "OPTIONS", "BREW"):
        r = request(srv.port, f"/{RUN}/state.js", method=method)
        assert r.status == 405, method
        assert r.headers["allow"] == "GET, HEAD"


def test_host_must_name_the_server(served):
    srv, _ = served
    assert request(srv.port, "/", host=f"evil.example:{srv.port}").status == 421
    assert request(srv.port, "/.mt-serve", host=f"evil.example:{srv.port}").status == 421
    assert request(srv.port, "/", host="127.0.0.1").status == 421, "the port is part of the host"
    assert request(srv.port, "/", host=f"10.0.0.2:{srv.port}").status == 421, "an address not bound"
    assert request(srv.port, "/", host=f"localhost:{srv.port}").status == 200
    assert request(srv.port, "/", host=f"LocalHost:{srv.port}").status == 200


# JavaScript, which a script tag on another site can run; DATA are files that site cannot read (no CORS, nosniff)
SCRIPTS = [
    "/index.js",
    f"/{RUN}/state.js",
    f"/{RUN}/artifacts/plan.js",
    f"/{RUN}/wrapup/app.js",
    f"/{RUN}/wrapup/mod.mjs",
]
DATA = ["/.mt-serve", f"/{RUN}/state.json", f"/{RUN}/wrapup/img/a.svg"]
PAGES = ["/", "/index.html", f"/{RUN}/dashboard.html", f"/{RUN}/wrapup/index.html"]


@pytest.mark.parametrize("site", ["same-origin", "none", "Same-Origin"])
@pytest.mark.parametrize("path", SCRIPTS + DATA + PAGES)
def test_own_pages_and_typed_urls_pass_sec_fetch_site(served, site, path):
    srv, _ = served
    for mode in ("no-cors", "navigate", "cors"):
        r = request(srv.port, path, headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": mode})
        assert r.status == 200, (path, site, mode)


@pytest.mark.parametrize("site", ["cross-site", "same-site", "bogus"])
def test_another_site_cannot_load_the_scripts(served, site):
    """A script tag on another site (another port on 127.0.0.1 is same-site) is refused, before the path is
    resolved, so a missing run answers the same; a navigation from that site still opens the page."""
    srv, _ = served
    for path in [*SCRIPTS, *DATA, *PAGES, "/no-such-run/state.js"]:
        for mode in ("no-cors", "cors", ""):
            r = request(srv.port, path, headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": mode, **own(srv.port)})
            assert r.status == 403, (path, site, mode)
            assert b"window.mt" not in r.body
    for path in [*SCRIPTS, *DATA, *PAGES]:
        r = request(srv.port, path, headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "Navigate"})
        assert r.status == 200, (path, site)
    assert (
        request(
            srv.port, "/no-such-run/state.js", headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate"}
        ).status
        == 404
    )


@pytest.mark.parametrize("header", ["Origin", "Referer"])
def test_without_sec_fetch_a_foreign_origin_or_referer_is_refused(served, header):
    srv, _ = served
    origin = f"http://127.0.0.1:{srv.port}"
    for value in (
        "http://evil.example",
        "http://evil.example/page.html",
        f"http://localhost:{srv.port}/x",
        f"http://127.0.0.1:{srv.port + 1}/x",
        "null",
        "",
        "http://[bad",
    ):
        for path in SCRIPTS + DATA:
            assert request(srv.port, path, headers={header: value}).status == 403, (path, value)
        for path in PAGES:
            assert request(srv.port, path, headers={header: value}).status == 200, (path, value)
    for path in SCRIPTS + DATA + PAGES:
        assert request(srv.port, path, headers={header: f"{origin}/{RUN}/dashboard.html"}).status == 200, path
        assert request(srv.port, path, headers={header: origin}).status == 200, path
    host = f"localhost:{srv.port}"
    assert request(srv.port, "/index.js", host=host, headers={header: f"http://LocalHost:{srv.port}/"}).status == 200
    assert request(srv.port, "/index.js", host=host, headers={header: f"{origin}/"}).status == 403


def test_without_sec_fetch_a_script_needs_its_own_host_named(served):
    """A script tag sends no Origin and referrerpolicy=no-referrer drops the Referer, so without Sec-Fetch-Site
    a script with neither header is refused, before the path is resolved (a missing run answers the same), and
    under any spelling resolve() would serve as JavaScript. One own header is enough; a foreign one beside it
    still refuses."""
    srv, _ = served
    origin = f"http://127.0.0.1:{srv.port}"
    for path in [
        *SCRIPTS,
        "/no-such-run/state.js",
        f"/{RUN}/state%2Ejs",
        f"/{RUN}/state%2ejs?x=1",
        f"/{RUN}/STATE.JS",
        f"/{RUN}/artifacts/plan.js%3Fx.html.js",
    ]:
        r = request(srv.port, path)
        assert r.status == 403, path
        assert b"window.mt" not in r.body
    for path in SCRIPTS:
        assert request(srv.port, path, headers={"Origin": origin}).status == 200, path
        assert request(srv.port, path, headers={"Referer": f"{origin}/index.html"}).status == 200, path
        r = request(srv.port, path, headers={"Origin": origin, "Referer": "http://evil.example/"})
        assert r.status == 403, path
        r = request(srv.port, path, headers={"Origin": "http://evil.example", "Referer": f"{origin}/"})
        assert r.status == 403, path
    assert request(srv.port, f"/{RUN}/state%2Ejs", headers=own(srv.port)).status == 200
    assert request(srv.port, "/no-such-run/state.js", headers=own(srv.port)).status == 404


def test_no_browser_headers_pass_for_pages_and_data(served):
    """mt's own probe (http.client, /.mt-serve) and a bookmark in a browser without Sec-Fetch-* reach every
    file but a script."""
    srv, _ = served
    for path in DATA + PAGES + [f"/{RUN}/dash%62oard.html"]:
        assert request(srv.port, path).status == 200, path
    assert MT.serve_probe(srv.port).marker == {
        "mt_serve": 1,
        "pid": MT.os.getpid(),
        "listen": ["127.0.0.1"],
        "port": srv.port,
        "post_changes": True,
        "changes_js": True,
        "post_wrapup": True,
    }


@pytest.mark.parametrize("page", ["dashboard.html", "viewer.html", "index.html", "analytics.html", "doc.html"])
def test_pages_keep_the_default_referrer_policy(page):
    """Over a plain-http listen address the pages' own script loads pass only by their same-origin Referer."""
    assert "referrer" not in (MT.ASSETS / page).read_text().lower()


def test_serve_script_follows_the_served_type():
    for path in ("/a.js", "/a.mjs", "/x/A.JS", "/wrapup/app.Js"):
        assert MT.serve_script(path), path
    for path in ("/", "/a.json", "/a.html", "/a.js.html", "/a.svg", "/a.css", "/a.txt", "/a", "/a.js/"):
        assert not MT.serve_script(path), path


def test_sec_fetch_site_wins_over_referer(served):
    srv, _ = served
    r = request(srv.port, "/index.js", headers={"Sec-Fetch-Site": "same-origin", "Referer": "http://evil.example/"})
    assert r.status == 200
    r = request(
        srv.port, "/index.js", headers={"Sec-Fetch-Site": "cross-site", "Referer": f"http://127.0.0.1:{srv.port}/"}
    )
    assert r.status == 403


def test_missing_index_page_is_404(served):
    srv, root = served
    (root / "index.html").unlink()
    assert request(srv.port, "/").status == 404


def test_wrapup_files_come_from_the_wrapup_page_dir(served, tmp_path):
    srv, root = served
    r = request(srv.port, f"/{RUN}/wrapup/index.html")
    assert r.status == 200 and b"wrapup" in r.body
    r = request(srv.port, f"/{RUN}/wrapup/img/a.svg")
    assert r.status == 200 and r.headers["content-type"] == "image/svg+xml"
    assert request(srv.port, f"/{RUN}/wrapup/out.txt").status == 404, "a symlink out of the page dir"
    assert request(srv.port, f"/{RUN}/wrapup/../secret.txt").status == 404
    assert request(srv.port, f"/{RUN}/wrapup/%2e%2e/secret.txt").status == 404
    assert request(srv.port, f"/{RUN}/wrapup/img").status == 404
    assert request(srv.port, f"/{RUN}/wrapup/missing.html").status == 404

    other = root / "other-run"
    other.mkdir()
    (other / "state.json").write_text(json.dumps({"artifacts": []}))
    assert request(srv.port, "/other-run/wrapup/index.html").status == 404, "a run with no wrapup page"
    (other / "state.json").write_text("{broken")
    assert request(srv.port, "/other-run/wrapup/index.html").status == 404
    assert request(srv.port, "/no-such-run/wrapup/index.html").status == 404


WRAPUP_BACK = f'<nav class="mt-back"><a href="/{RUN}/dashboard.html">← Dashboard</a><a class="mt-runs" href="/">← All runs</a></nav>'


def test_wrapup_page_gets_a_way_back_the_file_does_not(served, tmp_path):
    srv, _ = served
    wrap = tmp_path / "wrapups" / "task"
    page = '<!doctype html><html><head><title>w</title></head>\n<BODY class="x">\n<h1>Done</h1></body></html>'
    (wrap / "index.html").write_text(page)
    (wrap / "more.htm").write_text("<!doctype html><title>more</title><body><p>x</p></body>")
    r = request(srv.port, f"/{RUN}/wrapup/index.html")
    body = r.body.decode()
    assert r.status == 200 and int(r.headers["content-length"]) == len(r.body)
    before, sep, after = body.partition(WRAPUP_BACK)
    assert sep, body
    assert before == page.split("\n<h1>")[0] + MT.WRAPUP_BACK_STYLE, "right after <body>"
    assert after == MT.WRAPUP_BACK_SCRIPT + "\n<h1>Done</h1></body></html>"
    # an iPad home-screen app does not match `display-mode: standalone`: the script marks the links as theme.js does
    assert ".mt-back.mt-standalone{padding-top:calc(env(safe-area-inset-top" in before, "clears the iPad controls"
    assert ".mt-back a{" in before and "border:1px solid" in before and "text-decoration:none" in before, "buttons, not links"
    assert ".mt-back .mt-runs{margin-left:auto}" in before, "All runs on the right, as beside the theme toggle"
    assert "navigator.standalone===true" in after and "display-mode: standalone" in after
    assert (wrap / "index.html").read_text() == page, "the file on disk stays as it is"
    head = request(srv.port, f"/{RUN}/wrapup/index.html", method="HEAD")
    assert head.status == 200 and head.headers["content-length"] == r.headers["content-length"] and head.body == b""
    assert WRAPUP_BACK in request(srv.port, f"/{RUN}/wrapup/more.htm").body.decode(), "any HTML page of the wrapup"

    (wrap / "index.html").write_text("<!doctype html><title>bare</title><p>no body tag</p>")
    body = request(srv.port, f"/{RUN}/wrapup/index.html").body.decode()
    assert body.endswith(WRAPUP_BACK + MT.WRAPUP_BACK_SCRIPT), "no <body> or </head>: at the end, still inside the parsed body"
    (wrap / "index.html").write_text("<!doctype html><head><title>t</title></head><p>x</p>")
    body = request(srv.port, f"/{RUN}/wrapup/index.html").body.decode()
    assert "</head><style>" in body and body.endswith(WRAPUP_BACK + MT.WRAPUP_BACK_SCRIPT + "<p>x</p>"), "after </head> without a <body> tag"

    for page, start in [
        ('<head><script>var s = "<body>";</script><!-- <body> --></head><body><p>x</p>', "<p>x</p>"),
        ('<head></head><body data-x="a>b" class=\'c>d\'><p>x</p>', "<p>x</p>"),
        ("<head></head><body-wrap><body><p>x</p>", "<p>x</p>"),
    ]:
        (wrap / "index.html").write_text(page)
        body = request(srv.port, f"/{RUN}/wrapup/index.html").body.decode()
        assert body.count(WRAPUP_BACK) == 1 and body.endswith(WRAPUP_BACK + MT.WRAPUP_BACK_SCRIPT + start), page
        assert body.replace(MT.WRAPUP_BACK_STYLE + WRAPUP_BACK + MT.WRAPUP_BACK_SCRIPT, "") == page, page


def test_only_wrapup_html_gets_the_way_back(served):
    srv, _ = served
    assert request(srv.port, f"/{RUN}/wrapup/img/a.svg").body == b"<svg/>"
    own = {"Referer": f"http://127.0.0.1:{srv.port}/{RUN}/wrapup/index.html"}
    assert request(srv.port, f"/{RUN}/wrapup/app.js", headers=own).body == b"window.mtState({});\n"
    assert b"mt-back" not in request(srv.port, f"/{RUN}/dashboard.html").body
    assert b"mt-back" not in request(srv.port, "/").body


def test_wrapup_way_back_quotes_the_run_id(tmp_path):
    root = (tmp_path / "state").resolve()
    run = root / 'a b"<x>'
    run.mkdir(parents=True)
    wrap = (tmp_path / "w").resolve()
    wrap.mkdir()
    (wrap / "index.html").write_text("<body></body>")
    (run / "state.json").write_text(json.dumps({"artifacts": [{"id": "wrapup", "html": str(wrap / "index.html")}]}))
    srv = MT.MtServe(root, ["127.0.0.1"], 0, log=lambda text: None)
    srv.start()
    try:
        body = request(srv.port, "/a%20b%22%3Cx%3E/wrapup/index.html").body.decode()
    finally:
        srv.stop()
    assert '<a href="/a%20b%22%3Cx%3E/dashboard.html">← Dashboard</a>' in body, body


def test_logs_failures_only(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    (root / "index.html").write_text("x")
    lines: list[str] = []
    srv = MT.MtServe(root, [], 0, log=lines.append)
    srv.start()
    try:
        assert lines == [f"mt serve: listening on http://127.0.0.1:{srv.port}/"]
        assert request(srv.port, "/").status == 200
        assert request(srv.port, "/missing").status == 404
        assert request(srv.port, "/", host="evil.example").status == 421
    finally:
        srv.stop()
    assert len(lines) == 3, lines
    assert lines[1].endswith(" 404") and "/missing" in lines[1]
    assert lines[2].endswith(" 421")


# ---------------------------------------------------------------- POST /<run>/changes

LISTEN = "10.0.0.2"


@dataclass
class FakeChanges:
    """Stands in for changes_ensure: records the run dirs, answers one port, or raises `error`."""

    port: int = 19555
    error: Exception | None = None
    runs: list[Path] | None = None
    remote: bool = True

    def __call__(self, run: Path) -> dict[str, Any]:
        self.runs = [*(self.runs or []), run]
        if self.error is not None:
            raise self.error
        return {"port": self.port, "pid": 4242, "reused": len(self.runs) > 1, "remote": self.remote}


@pytest.fixture
def changes(served: tuple[Any, Path]) -> FakeChanges:
    """The served server with its changes hook replaced, and LISTEN counted as a bound address (the requests
    still go to 127.0.0.1; only the Host header names LISTEN)."""
    srv, _ = served
    fake = FakeChanges()
    srv.changes = fake
    with srv.lock:
        srv.bound.append(LISTEN)
    return fake


def post(port: int, path: str = f"/{RUN}/changes", host: str | None = None, **kw: Any) -> Reply:
    host = host or f"127.0.0.1:{port}"
    headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded", **kw}
    headers = {k.replace("_", "-"): v for k, v in headers.items() if v is not None}
    return request(port, path, method="POST", host=host, headers=headers, body=b"")


@pytest.mark.parametrize("addr", ["127.0.0.1", LISTEN, "localhost"])
@pytest.mark.parametrize("site", [None, "same-origin"])
def test_post_changes_sends_the_browser_to_the_session(served, changes, addr, site):
    srv, root = served
    r = post(srv.port, host=f"{addr}:{srv.port}", Sec_Fetch_Site=site, Sec_Fetch_Mode="navigate")
    assert r.status == 303, r.body
    assert r.headers["location"] == f"http://{addr}:19555/"
    assert r.headers["content-length"] == "0" and r.body == b""
    assert r.headers["cache-control"] == "no-store"
    assert changes.runs == [root / RUN]


@pytest.mark.parametrize("addr", ["127.0.0.1", LISTEN])
def test_post_changes_to_dashboard_sends_the_window_back_to_the_dashboard(served, changes, addr):
    """The dashboard's form asks for this: the session then shows as a link the page opens in a window of its
    own, which a 303 to plannotator's origin would not give a home-screen web app."""
    srv, root = served
    r = post(srv.port, f"/{RUN}/changes?to=dashboard", host=f"{addr}:{srv.port}")
    assert r.status == 303, r.body
    assert r.headers["location"] == f"/{RUN}/dashboard.html"
    assert changes.runs == [root / RUN]


def changes_js(port: int, run: str = RUN, **headers: str) -> Reply:
    return request(port, f"/{run}/changes.js?1", headers={**own(port), **headers})


def test_changes_js_names_the_live_session_only(served):
    srv, root = served
    run = root / RUN
    r = changes_js(srv.port)
    assert r.status == 200 and r.body == b"window.mtChanges(null);\n"
    assert r.headers["content-type"] == "text/javascript; charset=utf-8"
    assert r.headers["cache-control"] == "no-store"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        MT.changes_dir(run).mkdir(parents=True, exist_ok=True)
        MT.changes_session_path(run).write_text(json.dumps({"pid": os.getpid(), "port": port, "remote": True}))
        r = changes_js(srv.port)
        assert r.body == f'window.mtChanges({{"port": {port}, "remote": true}});\n'.encode()
        # a tree session that outlived its run reaches no one: not linked
        (run / "state.json").write_text(json.dumps({"finished": 1}))
        assert changes_js(srv.port).body == b"window.mtChanges(null);\n"
    # the port went silent: no live session
    assert changes_js(srv.port).body == b"window.mtChanges(null);\n"
    assert changes_js(srv.port, "no-such-run").status == 404
    # another site's page cannot run it
    assert changes_js(srv.port, Referer="http://evil.example/").status == 403
    assert request(srv.port, f"/{RUN}/changes.js").status == 403, "a script with no Origin or Referer"
    head = request(srv.port, f"/{RUN}/changes.js", "HEAD", headers=own(srv.port))
    assert head.status == 200 and head.body == b"" and head.headers["content-length"] == str(len(b"window.mtChanges(null);\n"))


@pytest.mark.parametrize(("addr", "status"), [("127.0.0.1", 303), ("localhost", 303), (LISTEN, 409)])
def test_post_changes_to_a_local_session_from_a_listen_address_is_409(served, changes, addr, status):
    """A local session listens on 127.0.0.1 only: a redirect to <listen address>:<port> would be dead."""
    srv, _ = served
    changes.remote = False
    r = post(srv.port, host=f"{addr}:{srv.port}")
    assert r.status == status, r.body
    if status == 303:
        assert r.headers["location"] == f"http://{addr}:19555/"
    else:
        assert "location" not in r.headers
        assert b"127.0.0.1 only" in r.body and b"serve.json" in r.body and b"mt changes close" in r.body


def test_post_changes_reuse_answers_the_same_port_and_reads_the_body(served, changes):
    srv, _ = served
    host = f"127.0.0.1:{srv.port}"
    body = b"x" * MT.SERVE_POST_MAX
    first = request(srv.port, f"/{RUN}/changes?a=1", "POST", host, {"Origin": f"http://{host}"}, body)
    second = post(srv.port)
    assert first.status == second.status == 303
    assert first.headers["location"] == second.headers["location"] == "http://127.0.0.1:19555/"
    assert changes.runs is not None and len(changes.runs) == 2


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": None},
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:1"},
        {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"},
        {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"},
        {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate"},
        {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"},
    ],
)
def test_post_changes_refuses_another_origin(served, changes, headers):
    srv, _ = served
    r = post(srv.port, **{k.replace("-", "_"): v for k, v in headers.items()})
    assert r.status == 403, headers
    assert changes.runs is None


def test_post_changes_refuses_a_foreign_host(served, changes):
    srv, _ = served
    for host in (f"evil.example:{srv.port}", "127.0.0.1", f"10.9.9.9:{srv.port}"):
        assert post(srv.port, host=host).status == 421, host
    assert changes.runs is None


@pytest.mark.parametrize(
    "path",
    [
        "/no-such-run/changes",
        "/.hidden/changes",
        "/..%2Fstate/changes",
        "/%2e%2e/changes",
        "/./changes",
        "/%2e/changes",
        "/%ff/changes",
        "/artifacts/changes",
    ],
)
def test_post_changes_refuses_what_is_no_run(served, changes, path):
    srv, root = served
    (root / "artifacts").mkdir()  # a dir in the root without state.json
    r = post(srv.port, path)
    assert r.status == 404, path
    assert changes.runs is None


def test_post_changes_refuses_a_run_dir_outside_the_root(served, changes, tmp_path):
    srv, root = served
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "state.json").write_text("{}")
    (root / "linked").symlink_to(outside)
    assert post(srv.port, "/linked/changes").status == 404
    assert changes.runs is None


@pytest.mark.parametrize("path", [f"/{RUN}/state.js", f"/{RUN}/changes/x", f"/{RUN}", "/changes", f"/x/{RUN}/changes"])
@pytest.mark.parametrize("origin", [True, False])
def test_post_to_another_path_is_405(served, changes, path, origin):
    srv, _ = served
    r = post(srv.port, path, Origin=None if not origin else f"http://127.0.0.1:{srv.port}")
    assert r.status == 405, path
    assert r.headers["allow"] == "GET, HEAD"
    assert changes.runs is None


def raw_post(port: int, head: str) -> bytes:
    """Send a POST's request line and headers (no body) and read the answer until the server closes."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(head.encode())
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    return data


@pytest.mark.parametrize(
    ("header", "status"),
    [
        (f"Content-Length: {64 * 1024 + 1}", b"413"),
        ("Content-Length: 1000000000", b"413"),
        ("Content-Length: -1", b"400"),
        ("Content-Length: x", b"400"),
        ("Transfer-Encoding: chunked", b"411"),
    ],
)
def test_post_changes_refuses_a_body_it_will_not_read(served, changes, header, status):
    srv, _ = served
    host = f"127.0.0.1:{srv.port}"
    head = f"POST /{RUN}/changes HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n{header}\r\n\r\n"
    answer = raw_post(srv.port, head)
    assert answer.split(b"\r\n", 1)[0] == b"HTTP/1.0 " + status + b" " + http.HTTPStatus(int(status)).phrase.encode()
    assert changes.runs is None


def test_post_wrapup_starts_it_and_sends_the_window_back_to_the_dashboard(served, changes):
    srv, root = served
    started = FakeChanges()
    srv.wrapup = started
    r = post(srv.port, f"/{RUN}/wrapup", host=f"{LISTEN}:{srv.port}")
    assert r.status == 303, r.body
    assert r.headers["location"] == f"/{RUN}/dashboard.html"
    assert started.runs == [root / RUN] and changes.runs is None
    started.error = MT.MtError("wrapup: the run has not finished")
    r = post(srv.port, f"/{RUN}/wrapup")
    assert r.status == 409 and "the run has not finished" in r.body.decode()
    assert post(srv.port, f"/{RUN}/wrapup", Origin="http://evil.example").status == 403
    assert started.runs == [root / RUN, root / RUN], "a foreign origin starts nothing"


def test_post_changes_answers_409_with_the_mterror_as_a_page(served, changes):
    """A refusal is a page like the run's others: its theme (theme.js marks a home-screen app, theme.css then
    starts the page below iPadOS's window controls), a way back in the same window, the reason escaped."""
    srv, root = served
    (root / RUN / "theme.css").write_text("")
    (root / RUN / "theme.js").write_text("")
    changes.error = MT.MtError("the run's tree is gone: /x <y>")
    r = post(srv.port)
    assert r.status == 409
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    page = r.body.decode()
    assert page.startswith("<!doctype html>")
    assert "the run&#x27;s tree is gone: /x &lt;y&gt;" in page
    assert f'<link rel="stylesheet" href="/{RUN}/theme.css">' in page
    assert f'<script src="/{RUN}/theme.js"></script>' in page
    assert f'<a class="pagebtn" href="/{RUN}/dashboard.html">← Dashboard</a>' in page
    assert '<a class="pagebtn runs" href="/">← All runs</a>' in page
    assert "target=" not in page
    assert '<meta name="apple-mobile-web-app-capable" content="yes">' in page
    assert '<link rel="apple-touch-icon" href="/icon.png">' in page


def test_a_refusal_page_of_a_run_without_theme_files_uses_the_roots(served, changes):
    srv, _ = served
    changes.error = MT.MtError("no")
    page = post(srv.port).body.decode()
    assert '<link rel="stylesheet" href="/theme.css">' in page and '<script src="/theme.js"></script>' in page


def test_a_refusal_page_for_no_run_has_no_dashboard_link(served, changes):
    srv, _ = served
    r = post(srv.port, "/no-such-run/changes")
    assert r.status == 404 and r.headers["content-type"] == "text/html; charset=utf-8"
    assert b"Dashboard" not in r.body and b'href="/">' in r.body


def test_post_changes_answers_500_on_another_error_and_logs_it(tmp_path):
    root = tmp_path / "state"
    (root / RUN).mkdir(parents=True)
    (root / RUN / "state.json").write_text("{}")
    lines: list[str] = []
    srv = MT.MtServe(root, [], 0, log=lines.append, changes=FakeChanges(error=RuntimeError("boom")))
    srv.start()
    try:
        assert post(srv.port).status == 500
        assert post(srv.port).status == 500, "the server keeps answering"
    finally:
        srv.stop()
    assert any(f"changes for {RUN} failed: RuntimeError('boom')" in line for line in lines), lines


def test_post_changes_runs_changes_ensure_by_default(served):
    """The served run has no review_base: the real changes_ensure refuses it, before any plannotator."""
    srv, _ = served
    assert srv.changes is MT.changes_ensure
    r = post(srv.port)
    assert r.status == 409
    assert b"no changes yet" in r.body


def test_post_changes_starts_and_reuses_a_plannotator_session(mt, git_repo, fake_plannotator, isolate):
    """End to end against the fake plannotator: the first POST starts the session, the second reuses it."""
    run = init_run(mt, git_repo)
    assert mt("--run", str(run), "head", "review_base", cwd=git_repo).code == 0
    srv = MT.MtServe(MT.state_root(), [], 0, log=lambda text: None)
    srv.start()
    try:
        path = f"/{run.name}/changes"
        first = post(srv.port, path)
        second = post(srv.port, path)
    finally:
        srv.stop()
    assert first.status == second.status == 303, (first.body, second.body)
    sess = MT.read_changes_session(run)
    assert sess is not None
    assert first.headers["location"] == second.headers["location"] == f"http://127.0.0.1:{sess['port']}/"
    assert len(fake_plannotator.calls()) == 1


# ---------------------------------------------------------------- binding


def test_an_address_that_cannot_bind_does_not_stop_the_server(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    lines: list[str] = []
    srv = MT.MtServe(root, ["192.0.2.1"], 0, retry=60.0, log=lines.append)
    srv.start()
    try:
        deadline = time.monotonic() + 5
        while not any("192.0.2.1" in line for line in lines) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert any(line.startswith("mt serve: cannot listen on 192.0.2.1:") for line in lines), lines
        marker = json.loads(request(srv.port, "/.mt-serve").body)
        assert marker["listen"] == ["127.0.0.1"]
        assert request(srv.port, "/", host=f"192.0.2.1:{srv.port}").status == 421
    finally:
        srv.stop()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_cmd_serve_fails_when_loopback_is_taken(mt, isolate):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        write_config(isolate, {"port": busy.getsockname()[1]})
        r = mt("serve")
    assert r.code == 1
    assert "cannot listen on 127.0.0.1:" in r.err


def test_cmd_serve_ctrl_c_exits_zero(mt, isolate, monkeypatch):
    port = free_port()
    write_config(isolate, {"port": port})
    seen: dict[str, Any] = {}

    def interrupt() -> None:
        seen["marker"] = json.loads(request(port, "/.mt-serve").body)
        raise KeyboardInterrupt

    monkeypatch.setattr(MT, "serve_wait", interrupt)
    r = mt("serve")
    assert r.code == 0, r.err
    assert "Traceback" not in r.err
    assert seen["marker"]["port"] == port and seen["marker"]["listen"] == ["127.0.0.1"]
    assert isolate.state_home.is_dir()
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # the closed connection may sit in TIME_WAIT
        s.bind(("127.0.0.1", port))
        s.listen()  # the server let the port go


# ---------------------------------------------------------------- the root pages at serve start


def root_run(root: Path, name: str = "repo-task-20261208-0100") -> Path:
    run = root / name
    run.mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"title": "A task", "phases": []}))
    return run


def test_ensure_root_pages_writes_what_is_missing(tmp_path):
    root = tmp_path / "state"
    run = root_run(root)
    MT.ensure_root_pages(root)
    for name in ("index.html", *MT.ROOT_PAGE_FILES):
        assert (root / name).read_bytes() == (MT.ASSETS / name).read_bytes(), name
    assert run.name in (root / "index.js").read_text()
    assert run.name in json.loads((root / "index.json").read_text())


def test_ensure_root_pages_keeps_existing_files(tmp_path):
    root = tmp_path / "state"
    root_run(root)
    for name in ("index.html", "index.js", "index.json", *MT.ROOT_PAGE_FILES):
        (root / name).write_text(f"/* own {name} */")
    MT.ensure_root_pages(root)
    for name in ("index.html", "index.js", "index.json", *MT.ROOT_PAGE_FILES):
        assert (root / name).read_text() == f"/* own {name} */", name


def test_ensure_root_pages_only_warns_when_it_cannot_write(tmp_path, monkeypatch, capsys):
    root = tmp_path / "state"
    root.mkdir()

    def fail(path: Path, data: Any) -> None:
        raise OSError(f"read-only: {path.name}")

    monkeypatch.setattr(MT, "atomic_write", fail)
    MT.ensure_root_pages(root)
    err = capsys.readouterr().err
    assert "mt: warning:" in err and "index.html" in err and "index.js" in err


def test_ensure_root_pages_survives_an_odd_state_json(tmp_path, capsys):
    root = tmp_path / "state"
    run = root_run(root)
    (run / "state.json").write_text(json.dumps({"phases": 5}))  # valid JSON, not the shape run_summary reads
    MT.ensure_root_pages(root)  # must not raise: serve starts anyway
    assert (root / "index.html").is_file()
    assert "mt: warning: serve: cannot write index.js" in capsys.readouterr().err


def test_ensure_root_pages_leaves_the_index_to_the_lock_holder(tmp_path, monkeypatch, capsys):
    root = tmp_path / "state"
    root_run(root)

    @MT.contextlib.contextmanager
    def busy(_root: Path) -> Iterator[bool]:
        yield False

    monkeypatch.setattr(MT, "index_lock", busy)
    MT.ensure_root_pages(root)
    assert (root / "index.html").is_file() and not (root / "index.js").exists()
    assert "index.lock" in capsys.readouterr().err


def test_cmd_serve_writes_the_root_pages_before_it_serves(mt, isolate, monkeypatch):
    port = free_port()
    write_config(isolate, {"port": port})
    run = root_run(isolate.state_home)
    seen: dict[str, Any] = {}

    def interrupt() -> None:
        seen["root"] = request(port, "/").status
        raise KeyboardInterrupt

    monkeypatch.setattr(MT, "serve_wait", interrupt)
    assert mt("serve").code == 0
    assert seen["root"] == 200, "/ answers before any mt init"
    assert run.name in (isolate.state_home / "index.js").read_text()


def test_cmd_serve_refuses_a_bad_config(mt, isolate):
    write_config(isolate, {"listen": ["0.0.0.0"]})
    r = mt("serve")
    assert r.code == 1 and "0.0.0.0" in r.err


# ---------------------------------------------------------------- autostart from `mt init`, `status`


@pytest.fixture
def no_launch(monkeypatch) -> list[Path]:
    """Record serve_launch calls instead of starting anything."""
    calls: list[Path] = []
    monkeypatch.setattr(MT, "serve_launch", calls.append)
    return calls


@pytest.fixture
def server(isolate) -> Iterator[Any]:
    """An mt serve over the test's state root on a free port, configured to also listen on an address it cannot
    bind (192.0.2.1); serve.json names its port."""
    isolate.state_home.mkdir(parents=True, exist_ok=True)
    srv = MT.MtServe(isolate.state_home, ["192.0.2.1"], 0, retry=60.0, log=lambda text: None)
    srv.start()
    write_config(isolate, {"listen": ["192.0.2.1"], "port": srv.port})
    try:
        yield srv
    finally:
        srv.stop()


def urls(port: int, run: Path) -> list[str]:
    return [f"http://127.0.0.1:{port}/{run.name}/dashboard.html"]


def test_autostart_off_by_env(mt, git_repo, isolate, no_launch, run_state):
    info = init(mt, git_repo)
    assert info["serve"] == "off" and info["dashboard_urls"] == []
    assert no_launch == [] and not (isolate.state_home / "serve.log").exists()
    st = run_state(Path(info["state_dir"]))
    assert st["serve"] == "off" and st["dashboard_urls"] == []


def test_autostart_off_by_config(mt, git_repo, isolate, no_launch, monkeypatch):
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    write_config(isolate, {"autostart": False})
    info = init(mt, git_repo)
    assert info["serve"] == "off" and info["dashboard_urls"] == [] and no_launch == []


def test_autostart_finds_a_running_server(mt, git_repo, isolate, no_launch, server, monkeypatch, run_state):
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    info = init(mt, git_repo)
    run = Path(info["state_dir"])
    assert info["serve"] == "running"
    assert info["dashboard_urls"] == urls(server.port, run), "only the bound address, not 192.0.2.1"
    assert no_launch == []
    assert run_state(run)["dashboard_urls"] == info["dashboard_urls"]
    assert request(server.port, f"/{run.name}/dashboard.html").status == 200
    assert not any("predates" in w for w in info["warnings"]), info["warnings"]


def test_autostart_warns_about_a_server_without_the_changes_route(
    mt, git_repo, isolate, no_launch, server, monkeypatch
):
    """A server started before POST /<run>/changes (its marker lacks post_changes) is kept, with a warning."""
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    monkeypatch.setattr(
        server, "marker", lambda: {"mt_serve": 1, "pid": 4242, "listen": ["127.0.0.1"], "port": server.port}
    )
    info = init(mt, git_repo)
    assert info["serve"] == "running" and no_launch == []
    assert info["dashboard_urls"] == urls(server.port, Path(info["state_dir"]))
    assert any("predates the browser Changes button" in w and "pid 4242" in w for w in info["warnings"]), info[
        "warnings"
    ]


def test_autostart_warns_about_a_server_without_changes_js(mt, git_repo, isolate, no_launch, server, monkeypatch):
    """A server started before changes.js 303s the dashboard's form to plannotator in the same window."""
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    marker = {"mt_serve": 1, "pid": 4242, "listen": ["127.0.0.1"], "port": server.port, "post_changes": True}
    monkeypatch.setattr(server, "marker", lambda: marker)
    info = init(mt, git_repo)
    assert info["serve"] == "running"
    assert any("predates the Changes link" in w and "pid 4242" in w for w in info["warnings"]), info["warnings"]


class Hello(http.server.BaseHTTPRequestHandler):
    """A server on the port that is not mt serve."""

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"hi")

    def log_message(self, format: str, *args: Any) -> None:
        pass


def test_autostart_refuses_a_port_taken_by_another_server(mt, git_repo, isolate, no_launch, monkeypatch):
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    other = http.server.HTTPServer(("127.0.0.1", 0), Hello)
    threading.Thread(target=other.serve_forever, args=(0.05,), daemon=True).start()
    try:
        write_config(isolate, {"port": other.server_address[1]})
        info = init(mt, git_repo)
    finally:
        other.shutdown()
        other.server_close()
    assert info["serve"] == "failed" and info["dashboard_urls"] == []
    assert any("not as mt serve" in w for w in info["warnings"]), info["warnings"]
    assert no_launch == []


def test_autostart_starts_the_server(mt, git_repo, isolate, monkeypatch):
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    port = free_port()
    write_config(isolate, {"port": port})
    started: list[tuple[Path, Any]] = []

    def launch(root: Path) -> None:
        cfg = MT.serve_config()
        srv = MT.MtServe(root, cfg["listen"], cfg["port"], log=lambda text: None)
        srv.start()
        started.append((root, srv))

    monkeypatch.setattr(MT, "serve_launch", launch)
    try:
        info = init(mt, git_repo)
    finally:
        for _, srv in started:
            srv.stop()
    assert [root for root, _ in started] == [MT.state_root()]
    assert info["serve"] == "started"
    assert info["dashboard_urls"] == urls(port, Path(info["state_dir"]))


def test_autostart_fails_when_the_started_server_never_answers(mt, git_repo, isolate, no_launch, monkeypatch):
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    monkeypatch.setattr(MT, "SERVE_START_WAIT", 0.3)
    write_config(isolate, {"port": free_port()})
    info = init(mt, git_repo)
    assert len(no_launch) == 1
    assert info["serve"] == "failed" and info["dashboard_urls"] == []
    assert any("did not answer" in w and "serve.log" in w for w in info["warnings"]), info["warnings"]


def test_autostart_failures_only_warn(mt, git_repo, isolate, monkeypatch):
    monkeypatch.delenv("MT_SERVE_AUTOSTART")
    write_config(isolate, {"port": free_port()})

    def broken(root: Path) -> None:
        raise OSError("no such interpreter")

    monkeypatch.setattr(MT, "serve_launch", broken)
    info = init(mt, git_repo)
    assert info["serve"] == "failed"
    assert any("cannot start mt serve: no such interpreter" in w for w in info["warnings"])

    write_config(isolate, {"listen": ["0.0.0.0"]})
    info = init(mt, git_repo, title="second")
    assert info["serve"] == "failed" and any("0.0.0.0" in w for w in info["warnings"])


def test_serve_launch_runs_mt_serve_detached(isolate, monkeypatch):
    seen: dict[str, Any] = {}

    def popen(argv: list[str], **kw: Any) -> None:
        seen.update(argv=argv, **kw)

    monkeypatch.setattr(MT.subprocess, "Popen", popen)
    root = isolate.state_home
    root.mkdir(parents=True)
    (root / "serve.log").write_text("an old run's log\n")
    MT.serve_launch(root)
    assert seen["argv"] == [sys.executable, str(MT_PATH.resolve()), "serve"]
    assert seen["cwd"] == root and seen["start_new_session"] is True
    assert seen["stdin"] == subprocess.DEVNULL
    assert seen["stdout"] is seen["stderr"] and seen["stdout"].name == str(root / "serve.log")
    assert (root / "serve.log").read_text() == "", "the log starts empty at each launch"


def test_status_prints_the_dashboard_urls_of_a_live_server(mt, git_repo, isolate, server):
    run = Path(init(mt, git_repo)["state_dir"])
    assert mt("status").json()["dashboard_urls"] == urls(server.port, run)


def test_status_prints_no_urls_without_a_server(mt, git_repo, isolate):
    init(mt, git_repo)
    write_config(isolate, {"port": free_port()})
    r = mt("status")
    assert r.code == 0 and r.json()["dashboard_urls"] == []
    write_config(isolate, "{broken")
    r = mt("status")
    assert r.code == 0 and r.json()["dashboard_urls"] == [] and "serve.json" in r.err


def test_dashboard_urls_loopback_first_and_only_for_runs_in_the_root(isolate, tmp_path):
    marker = {"mt_serve": 1, "pid": 1, "listen": ["10.0.0.2", "127.0.0.1"], "port": 8733}
    run = isolate.state_home / "r1"
    assert MT.dashboard_urls(marker, run) == [
        "http://127.0.0.1:8733/r1/dashboard.html",
        "http://10.0.0.2:8733/r1/dashboard.html",
    ]
    assert MT.dashboard_urls(marker, tmp_path / "elsewhere" / "r1") == []
    assert MT.dashboard_urls(None, run) == []
