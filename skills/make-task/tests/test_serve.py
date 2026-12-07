"""`mt serve`: serve.json, and the read-only HTTP server over the state root, run in a thread on 127.0.0.1 with a
free port (port 0) and stopped before each test ends."""

from __future__ import annotations

import http.client
import json
import socket
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from conftest import MT

RUN = "repo-task-20261208-0100"


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes


def request(port: int, path: str, method: str = "GET", host: str | None = None) -> Reply:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, headers={"Host": host or f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        return Reply(resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read())
    finally:
        conn.close()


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
        r = request(srv.port, path)
        assert r.status == 200 and r.body == b"window.mtState({});\n", path
        assert r.headers["content-type"].startswith("text/javascript")
    assert request(srv.port, f"/{RUN}/artifacts/plan.js").status == 200

    r = request(srv.port, "/")
    assert r.status == 200 and b"runs" in r.body
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert request(srv.port, "/index.js").status == 200


def test_head_has_headers_and_no_body(served):
    srv, _ = served
    r = request(srv.port, f"/{RUN}/dashboard.html", method="HEAD")
    assert r.status == 200 and r.body == b""
    assert r.headers["content-length"] == str(len(b"<!doctype html><title>dash</title>"))
    assert r.headers["content-type"] == "text/html; charset=utf-8"


def test_marker_names_the_bound_addresses(served):
    srv, _ = served
    r = request(srv.port, "/.mt-serve")
    assert r.status == 200 and r.headers["content-type"] == "application/json"
    marker = json.loads(r.body)
    assert marker == {"mt_serve": 1, "pid": MT.os.getpid(), "listen": ["127.0.0.1"], "port": srv.port}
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
    r = request(srv.port, path)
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


def test_cmd_serve_refuses_a_bad_config(mt, isolate):
    write_config(isolate, {"listen": ["0.0.0.0"]})
    r = mt("serve")
    assert r.code == 1 and "0.0.0.0" in r.err
