"""`mt artifact`, rendering on mtime change, the markdown renderer, the artifact data scripts, and
`mt artifact changes`."""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path

import pytest
from conftest import FIXTURES, MT, git, init_run, write_exec


@pytest.fixture
def renders(monkeypatch) -> list[str]:
    """The markdown text of each render_markdown call, in order (the real renderer still runs)."""
    seen: list[str] = []
    real = MT.render_markdown

    def spy(text: str):
        seen.append(text)
        return real(text)

    monkeypatch.setattr(MT, "render_markdown", spy)
    return seen


def artifact(state: dict, aid: str) -> dict:
    return next(a for a in state["artifacts"] if a["id"] == aid)


def bump_mtime(path: Path, delta: float = 10.0) -> None:
    st = path.stat()
    os.utime(path, (st.st_atime + delta, st.st_mtime + delta))


def artifact_data(run: Path, aid: str) -> dict:
    """The payload in <run>/artifacts/<aid>.js, read without mt's own parser."""
    text = (run / "artifacts" / f"{aid}.js").read_text(encoding="utf-8")
    head, tail = f'window.mtArtifact("{aid}", ', ");\n"
    assert text.startswith(head) and text.endswith(tail), text[:80]
    return json.loads(text[len(head) : -len(tail)])


# ---------------------------------------------------------------- render_markdown and render_inline


def test_render_markdown_table():
    html, toc = MT.render_markdown("| a | b |\n|---|---|\n| 1 | `x` |\n")
    assert "<table>" in html and "<th>a</th>" in html and "<td><code>x</code></td>" in html
    assert toc == []


def test_render_markdown_strikethrough_and_links():
    html, _ = MT.render_markdown("~~gone~~ [ok](https://x.test) [bad](javascript:alert(1))\n")
    assert "<s>gone</s>" in html
    assert '<a href="https://x.test">ok</a>' in html
    assert 'href="javascript' not in html, "markdown-it refuses javascript: links"


def test_render_markdown_task_lists():
    html, _ = MT.render_markdown("- [ ] open\n- [x] done\n  - [ ] nested\n")
    assert '<ul class="contains-task-list">' in html
    assert html.count('class="task-list-item"') == 3
    boxes = [line for line in html.splitlines() if "task-list-item-checkbox" in line]
    assert len(boxes) == 3
    assert "checked" not in boxes[0] and 'checked="checked"' in boxes[1] and "checked" not in boxes[2]
    assert all('disabled="disabled"' in b for b in boxes), "the page shows the boxes, it does not tick them"


def test_render_markdown_footnotes():
    html, _ = MT.render_markdown("Text with a note[^n].\n\n[^n]: The note.\n")
    assert '<sup class="footnote-ref"><a href="#fn1" id="fnref1">[1]</a></sup>' in html
    assert '<section class="footnotes">' in html and "The note." in html
    assert html.index("Text with a note") < html.index('<section class="footnotes">')


def test_render_markdown_heading_ids_and_toc():
    html, toc = MT.render_markdown("# Title\n\n## Goal\n\n### The `mt` call\n\n## Goal\n\n#### Deep\n")
    assert "<h1>Title</h1>" in html, "# carries no id and stays out of the toc"
    assert '<h2 id="doc-goal">Goal</h2>' in html
    assert '<h3 id="doc-the-mt-call">The <code>mt</code> call</h3>' in html
    assert '<h2 id="doc-goal-1">Goal</h2>' in html, "a repeated heading gets its own id"
    assert "<h4>Deep</h4>" in html
    assert toc == [
        {"level": 2, "id": "doc-goal", "text": "Goal"},
        {"level": 3, "id": "doc-the-mt-call", "text": "The mt call"},
        {"level": 2, "id": "doc-goal-1", "text": "Goal"},
    ]


def test_doc_slug():
    assert MT.doc_slug("  Approach and why ") == "doc-approach-and-why"
    assert MT.doc_slug("What `mt` does: (1) <now>") == "doc-what-mt-does-1-now"
    assert MT.doc_slug("Été") == "doc-été"


def test_render_markdown_raw_html_is_text():
    html, _ = MT.render_markdown('<script>alert(1)</script>\n\nInline <b onclick="x">b</b>\n')
    assert "<script>" not in html and "<b " not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;b onclick=&quot;x&quot;&gt;b&lt;/b&gt;" in html


def test_render_markdown_keeps_a_proof_frame():
    html, _ = MT.render_markdown("![1 *after*](proof/s1-after.png)\n\n![frame](proof/s2.png \"t\")\n")
    assert '<img src="proof/s1-after.png" alt="1 after" />' in html
    assert '<img src="proof/s2.png" alt="frame" title="t" />' in html
    assert MT.render_inline("![x](proof/s1.png)") == '<img src="proof/s1.png" alt="x" />'


@pytest.mark.parametrize(
    "src",
    [
        "../x.png",
        "proof/../x.png",
        "proof/%2e%2e/x.png",
        "proof/s1.png?x=1",
        "proof/s1.png#a",
        "proof\\s1.png",
        "proof/a\\..\\b.png",
        "/etc/x.png",
        "/proof/s1.png",
        "https://example.test/x.png",
        "//example.test/proof/x.png",
        "data:image/png;base64,AAAA",
        "x.png",
        "proofs/x.png",
        "./proof/x.png",
    ],
)
def test_render_markdown_drops_any_other_image_for_its_alt_text(src):
    html, _ = MT.render_markdown(f"before ![the <alt>]({src}) after\n")
    assert "<img" not in html, src
    assert "<p>before the &lt;alt&gt; after</p>" in html, html
    assert not MT.proof_image_src(src)


@pytest.mark.parametrize("text", ["", "\n\n", "   \n"])
def test_render_markdown_empty(text):
    assert MT.render_markdown(text) == ("", [])


def test_render_markdown_code_block_escapes():
    html, _ = MT.render_markdown("```text\n<b>x</b> & y\n```\n")
    assert '<pre><code class="language-text">&lt;b&gt;x&lt;/b&gt; &amp; y\n</code></pre>' in html


def test_render_inline():
    assert MT.render_inline("Add `render_markdown` and **bold**") == (
        "Add <code>render_markdown</code> and <strong>bold</strong>"
    )
    assert MT.render_inline("a <i>raw</i> & b") == "a &lt;i&gt;raw&lt;/i&gt; &amp; b"
    assert "<p>" not in MT.render_inline("one line")
    assert MT.render_inline("") == ""


# ---------------------------------------------------------------- the page


def test_doc_page_fills_title_toc_and_body():
    toc = [{"level": 2, "id": "doc-a", "text": "A <b>"}, {"level": 3, "id": "doc-b", "text": "B"}]
    page = MT.doc_page("Design · <x>.md", "<p>body <!-- mt:toc --></p>", toc)
    assert "<title>Design · &lt;x&gt;.md</title>" in page
    assert '<article class="doc"><p>body <!-- mt:toc --></p></article>' in page, "inserted text is not read again"
    assert '<nav class="toc"><a class="l2" href="#doc-a">A &lt;b&gt;</a><a class="l3" href="#doc-b">B</a></nav>' in page
    assert "<!-- mt:title -->" not in page and "<!-- mt:body -->" not in page


def test_doc_page_without_headings_has_no_toc():
    page = MT.doc_page("t", "<p>x</p>", [])
    assert 'class="toc"' not in page and "<!-- mt:toc -->" not in page


# ---------------------------------------------------------------- rendering


def test_artifact_renders_markdown(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("# Design\n\n## Goal\n\nbody\n")
    r = mt("artifact", "design", str(design), "--hint", "design.md", cwd=git_repo)
    assert r.code == 0, r.err
    art = artifact(run_state(run), "design")
    assert art["html"] == str(run / "artifacts" / "design.html")
    page = Path(art["html"]).read_text()
    assert "<title>Design · design.md</title>" in page
    assert '<h2 id="doc-goal">Goal</h2>' in page and "<p>body</p>" in page
    assert '<a class="l2" href="#doc-goal">Goal</a>' in page
    # the colours come from the run dir's theme files, one level up from artifacts/
    assert '<link rel="stylesheet" href="../theme.css">' in page and '<script src="../theme.js"></script>' in page
    assert (run / "theme.css").is_file() and (run / "theme.js").is_file()
    assert art["hint"] == "design.md" and art["source"] == str(design)
    assert art["mtime"] == design.stat().st_mtime and art["updated"] > 0
    assert art["command"] is None and art["cwd"] is None
    assert renders == [design.read_text()], "the page and the data script share one render"
    # page and data script went through temp files renamed into place: nothing else is left behind
    assert sorted(p.name for p in (run / "artifacts").iterdir()) == ["design.html", "design.js"]


@pytest.mark.parametrize("missing", [("theme.css",), ("theme.js",), ("theme.css", "theme.js")])
def test_render_writes_missing_theme_files(mt, git_repo, run_state, missing):
    """A run started before mt init wrote the theme files gets them on its next doc-page render."""
    run = init_run(mt, git_repo)
    for name in missing:
        (run / name).unlink()
    design = run / "design.md"
    design.write_text("# D\n")
    r = mt("artifact", "design", str(design), cwd=git_repo)
    assert r.code == 0 and r.err == ""
    for name in MT.RUN_PAGE_FILES:
        assert (run / name).read_bytes() == (MT.ASSETS / name).read_bytes()
    assert '<link rel="stylesheet" href="../theme.css">' in Path(artifact(run_state(run), "design")["html"]).read_text()


def test_render_keeps_present_theme_files(mt, git_repo, run_state):
    run = init_run(mt, git_repo)
    (run / "theme.css").write_text("/* the run's own copy */\n")
    design = run / "design.md"
    design.write_text("# D\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    assert (run / "theme.css").read_text() == "/* the run's own copy */\n"


def test_theme_file_write_failure_warns_and_renders(mt, git_repo, run_state, monkeypatch):
    run = init_run(mt, git_repo)
    (run / "theme.css").unlink()

    def fail(*a, **kw):
        raise OSError("read-only")

    monkeypatch.setattr(MT, "write_page_files", fail)
    design = run / "design.md"
    design.write_text("# D\n")
    r = mt("artifact", "design", str(design), cwd=git_repo)
    assert r.code == 0
    assert "mt: warning: artifact design: cannot write the theme files into the run dir: read-only" in r.err
    art = artifact(run_state(run), "design")
    assert art["html"] == str(run / "artifacts" / "design.html") and Path(art["html"]).is_file()
    assert art["mtime"] == design.stat().st_mtime


def test_render_once_per_mtime(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("v1\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    first = artifact(run_state(run), "design")

    assert mt("artifact", "design", str(design)).code == 0
    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 1
    assert artifact(run_state(run), "design")["updated"] == first["updated"]

    design.write_text("v2\n")
    bump_mtime(design)
    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 2
    art = artifact(run_state(run), "design")
    assert art["mtime"] == design.stat().st_mtime and art["updated"] >= first["updated"]
    assert "v2" in Path(art["html"]).read_text()

    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 2


def test_deleted_html_is_rendered_again(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("v1\n")
    mt("artifact", "design", str(design), cwd=git_repo)
    Path(artifact(run_state(run), "design")["html"]).unlink()
    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 2
    assert Path(artifact(run_state(run), "design")["html"]).is_file()


def test_text_source_wrapped_in_fence(mt, git_repo, run_state, renders, tmp_path):
    run = init_run(mt, git_repo)
    progress = tmp_path / "progress-x.txt"
    progress.write_text("# progress\n[decision] keep <it>\n```\nnot a fence end\n```\n")
    assert mt("artifact", "progress", str(progress), cwd=git_repo).code == 0
    assert renders == [
        "# progress-x.txt\n\n````text\n# progress\n[decision] keep <it>\n```\nnot a fence end\n```\n````\n"
    ]
    page = Path(artifact(run_state(run), "progress")["html"]).read_text()
    assert "<title>Progress log · progress-x.txt</title>" in page
    assert "<h1>progress-x.txt</h1>" in page
    assert (
        '<pre><code class="language-text"># progress\n[decision] keep &lt;it&gt;\n```\nnot a fence end\n```\n' in page
    )
    assert sorted(p.name for p in (run / "artifacts").iterdir()) == ["progress.html", "progress.js"]


def test_text_as_markdown_plain():
    assert MT.text_as_markdown("log", "a\nb\n\n") == "# log\n\n```text\na\nb\n```\n"


def test_relative_path_and_default_hint(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    sub = git_repo / "src"
    assert mt("artifact", "stats", "../README.md", cwd=sub).code == 0
    art = artifact(run_state(run), "stats")
    assert art["source"] == str(git_repo / "README.md")
    assert art["hint"] == MT.tilde(str(git_repo / "README.md"))


def test_new_source_path_renders_again(mt, git_repo, run_state, renders, tmp_path):
    run = init_run(mt, git_repo)
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_text("a\n")
    b.write_text("b\n")
    os.utime(b, (a.stat().st_atime, a.stat().st_mtime))  # same mtime, different file
    mt("artifact", "stats", str(a), cwd=git_repo)
    mt("artifact", "stats", str(b))
    assert len(renders) == 2
    state = run_state(run)
    assert [x["id"] for x in state["artifacts"]].count("stats") == 1
    assert "<p>b</p>" in Path(artifact(state, "stats")["html"]).read_text()


def test_plan_and_refresh_render_plan_and_progress(mt, git_repo, run_state, renders, tmp_path):
    run = init_run(mt, git_repo)
    plan = git_repo / "docs" / "plans" / "p.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("### Task 1: A\n- [ ] one\n")
    progress = tmp_path / "progress.txt"  # not written yet
    assert mt("plan", str(plan), "--progress", str(progress), cwd=git_repo).code == 0
    state = run_state(run)
    assert artifact(state, "plan")["html"] == str(run / "artifacts" / "plan.html")
    assert 'class="task-list-item-checkbox"' in Path(artifact(state, "plan")["html"]).read_text()
    assert artifact(state, "progress")["html"] is None  # no source yet, no failure
    progress.write_text("started\n")
    r = mt("refresh", cwd=git_repo)
    assert r.code == 0 and r.err == ""
    assert artifact(run_state(run), "progress")["html"] == str(run / "artifacts" / "progress.html")
    assert len(renders) == 2


def test_render_artifact_missing_source_warns(tmp_path):
    art = {"id": "design", "source": str(tmp_path / "gone.md"), "html": None, "mtime": 0, "updated": 0}
    warning = MT.render_artifact(tmp_path, {}, art)
    assert warning == f"artifact design: cannot stat {tmp_path / 'gone.md'}: No such file or directory"
    assert art["html"] is None and art["mtime"] == 0
    assert not (tmp_path / "artifacts").exists()


# ---------------------------------------------------------------- data scripts


def test_design_payload(mt, git_repo, run_state):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("# Session store: `mt` & co\n\n## Goal\n\nbody\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    data = artifact_data(run, "design")
    assert sorted(data) == ["html", "source", "title", "toc", "updated"]
    html, toc = MT.render_markdown(design.read_text())
    assert data["title"] == "Session store: mt & co", "the first # heading as plain text"
    assert data["html"] == html and data["toc"] == toc == [{"level": 2, "id": "doc-goal", "text": "Goal"}]
    assert data["source"] == str(design)
    assert isinstance(data["updated"], float) and data["updated"] > 0


def test_stats_payload_title_falls_back_to_the_label(mt, git_repo, run_state, tmp_path):
    run = init_run(mt, git_repo)
    stats = tmp_path / "stats.md"
    stats.write_text("## Totals\n\n- tasks: 3\n")
    assert mt("artifact", "stats", str(stats), cwd=git_repo).code == 0
    data = artifact_data(run, "stats")
    assert data["title"] == "Stats" and "<h2" in data["html"]
    assert sorted(p.name for p in (run / "artifacts").iterdir()) == ["stats.html", "stats.js"]


PROOF_MD = (
    "# Proof\nCommit: abc123 · Checked: 2026-12-08T21:00:00Z\n\n## 1. The menu has Proof\nStatus: pass\n\n"
    "![1 after](proof/s1.png)\n\n![remote](https://example.test/x.png) ![up](../x.png)\n"
)


def test_proof_artifact_keeps_its_frames_relative_to_each_page(mt, git_repo, run_state, tmp_path):
    """The payload (read by viewer-proof.html in the run dir) keeps proof/s1.png; the doc page under
    artifacts/ points one level up."""
    run = init_run(mt, git_repo)
    proof = run / "proof.md"
    proof.write_text(PROOF_MD)
    assert mt("artifact", "proof", str(proof), cwd=git_repo).code == 0
    art = artifact(run_state(run), "proof")
    assert art["html"] == str(run / "artifacts" / "proof.html")
    data = artifact_data(run, "proof")
    assert data["title"] == "Proof" and data["toc"][0]["text"] == "1. The menu has Proof"
    assert '<img src="proof/s1.png" alt="1 after" />' in data["html"]
    assert "../x.png" not in data["html"] and "example.test" not in data["html"]
    assert "remote up" in data["html"], "a dropped image leaves its alt text"
    page = (run / "artifacts" / "proof.html").read_text()
    assert '<img src="../proof/s1.png" alt="1 after" />' in page and 'src="proof/' not in page
    assert "../x.png" not in page and "example.test" not in page


def test_proof_artifact_writes_a_missing_viewer_page(mt, git_repo, tmp_path):
    """A run started before the Proof tab has no viewer-proof.html; `mt artifact proof` writes it."""
    run = init_run(mt, git_repo)
    viewer = run / "viewer-proof.html"
    assert viewer.is_file(), "mt init writes it"
    viewer.unlink()
    design = run / "viewer-design.html"
    before = design.read_text()
    proof = tmp_path / "proof.md"
    proof.write_text(PROOF_MD)
    assert mt("artifact", "proof", str(proof), cwd=git_repo).code == 0
    assert viewer.read_text() == before.replace('<body data-tab="design">', '<body data-tab="proof">')
    assert design.read_text() == before


def test_proof_artifact_warns_when_its_viewer_page_cannot_be_written(git_repo, mt, monkeypatch, tmp_path):
    run = init_run(mt, git_repo)
    (run / "viewer-proof.html").unlink()

    def fail(run: Path, tab: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(MT, "write_viewer_page", fail)
    proof = tmp_path / "proof.md"
    proof.write_text(PROOF_MD)
    art = {"id": "proof", "source": str(proof)}
    assert MT.render_artifact(run, {}, art) == "artifact proof: cannot write viewer-proof.html: disk full"
    assert Path(art["html"]).is_file(), "the doc page is still rendered"


@pytest.mark.parametrize(
    ("html", "title"),
    [
        ("<h1>Plain</h1>", "Plain"),
        (
            '<p>x</p>\n<h2 id="doc-a">A</h2>\n<h1>Later <code>mt</code> &amp; <a href="x">link</a></h1>',
            "Later mt & link",
        ),
        ("<h1>a &lt;b&gt;</h1><h1>second</h1>", "a <b>"),
        ("<h1></h1>", None),
        ('<h2 id="doc-x">X</h2>', None),
        ("", None),
    ],
)
def test_first_heading(html, title):
    assert MT.first_heading(html) == title


def test_document_payload_of_a_text_file(tmp_path):
    log = tmp_path / "notes.txt"
    log.write_text("# not a heading here\n")
    doc = MT.document_payload({"id": "stats", "source": str(log)})
    assert doc["title"] == "notes.txt", "a text file is titled by text_as_markdown's heading"
    assert "<pre><code" in doc["html"] and doc["toc"] == [] and doc["source"] == str(log)


def test_document_payload_setext_heading(tmp_path):
    design = tmp_path / "d.md"
    design.write_text("Big title\n=========\n\ntext\n")
    assert MT.document_payload({"id": "design", "source": str(design)})["title"] == "Big title"


def test_artifact_payload_only_for_payload_ids(tmp_path):
    source = tmp_path / "x.md"
    source.write_text("# X\n")
    for aid in MT.ARTIFACT_IDS:
        payload = MT.artifact_payload(tmp_path, {}, {"id": aid, "source": str(source)})
        assert (payload is not None) == (aid in MT.PAYLOAD_IDS), aid
    assert set(MT.PAYLOAD_IDS) >= {"design", "stats"}
    assert "changes" not in MT.PAYLOAD_IDS


def test_artifact_payload_reuses_a_rendered_document(tmp_path, renders):
    doc = {"title": "T", "html": "<p>x</p>", "toc": [], "source": "/s.md"}
    payload = MT.artifact_payload(tmp_path, {}, {"id": "design", "source": "/s.md"}, doc)
    assert payload == doc and payload is not doc
    assert renders == []


def test_data_script_is_ascii_and_escapes_markup(mt, git_repo, run_state):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("# Été </script> & “quotes” 🚀\n\n<!-- x --> ü\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    raw = (run / "artifacts" / "design.js").read_bytes()
    assert raw.isascii(), "non-ASCII is \\u-escaped: the script reads the same in any charset"
    text = raw.decode()
    body = text.removeprefix('window.mtArtifact("design", ').removesuffix(");\n")
    assert "<" not in body and ">" not in body and "&" not in body
    assert "\\u003c/script\\u003e" in body and "\\u0026" in body and "\\u00e9" in body and "\\ud83d\\ude80" in body
    data = artifact_data(run, "design")
    assert data["title"] == "Été </script> & “quotes” 🚀", "the title is plain text, unescaped"
    assert "&lt;!-- x --&gt; ü" in data["html"]


def test_unchanged_content_keeps_the_data_script(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("# D\n\nv1\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    js = run / "artifacts" / "design.js"
    first, first_ns = js.read_text(), js.stat().st_mtime_ns
    updated = artifact_data(run, "design")["updated"]

    # a new mtime, the same content: the source renders again, the data script stays as it was
    bump_mtime(design)
    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 2
    assert js.read_text() == first and js.stat().st_mtime_ns == first_ns
    assert artifact_data(run, "design")["updated"] == updated

    # changed content: written again with a new `updated`
    design.write_text("# D\n\nv2\n")
    bump_mtime(design, 20)
    assert mt("refresh", cwd=git_repo).code == 0
    data = artifact_data(run, "design")
    assert data["updated"] > updated and "<p>v2</p>" in data["html"]


def test_deleted_data_script_is_written_again(mt, git_repo, run_state, renders, tmp_path):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("# D\n")
    progress = tmp_path / "progress.txt"
    progress.write_text("task 1: a\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    assert mt("artifact", "progress", str(progress), cwd=git_repo).code == 0
    assert len(renders) == 2
    (run / "artifacts" / "design.js").unlink()

    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 3, "design renders again; progress still has its data script"
    assert artifact_data(run, "design")["title"] == "D"

    (run / "artifacts" / "progress.js").unlink()
    assert mt("refresh", cwd=git_repo).code == 0
    assert len(renders) == 4
    assert artifact_data(run, "progress")["entries"][0]["title"] == "a"


def test_write_artifact_data(tmp_path, monkeypatch):
    clock = iter([100.0, 200.0, 300.0])
    monkeypatch.setattr(MT, "now", lambda: next(clock))
    js = tmp_path / "artifacts" / "design.js"

    assert MT.write_artifact_data(tmp_path, "design", {"title": "A", "toc": []}) is True
    assert js.read_text() == 'window.mtArtifact("design", {"title": "A", "toc": [], "updated": 100.0});\n'

    # the same rest, whatever `updated` the caller passes: nothing written
    assert MT.write_artifact_data(tmp_path, "design", {"title": "A", "toc": [], "updated": 5}) is False
    assert MT.write_artifact_data(tmp_path, "design", {"toc": (), "title": "A"}) is False, "key order, tuple"
    assert MT.read_artifact_data(js) == {"title": "A", "toc": [], "updated": 100.0}

    assert MT.write_artifact_data(tmp_path, "design", {"title": "B", "toc": []}) is True
    assert MT.read_artifact_data(js) == {"title": "B", "toc": [], "updated": 200.0}

    # a file mt cannot read back is replaced
    js.write_text("garbage")
    assert MT.write_artifact_data(tmp_path, "design", {"title": "B", "toc": []}) is True
    assert MT.read_artifact_data(js) == {"title": "B", "toc": [], "updated": 300.0}
    assert sorted(p.name for p in js.parent.iterdir()) == ["design.js"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "garbage",
        'window.mtArtifact("design", [1]);\n',
        'window.mtArtifact("design", {"a": );\n',
        'window.mtArtifact("design", {"a": 1});',
    ],
)
def test_read_artifact_data_refuses(tmp_path, text):
    js = tmp_path / "x.js"
    js.write_text(text)
    assert MT.read_artifact_data(js) is None


def test_read_artifact_data_missing(tmp_path):
    assert MT.read_artifact_data(tmp_path / "none.js") is None


def test_data_script_write_failure_keeps_the_entry(mt, git_repo, run_state, monkeypatch):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("# D\n")

    real, full = MT.write_artifact_data, [True]

    def write(*a, **kw):
        if full[0]:
            raise OSError("disk full")
        return real(*a, **kw)

    monkeypatch.setattr(MT, "write_artifact_data", write)
    r = mt("artifact", "design", str(design), cwd=git_repo)
    assert r.code == 0 and f"mt: warning: artifact design: cannot render {design}: disk full" in r.err
    art = artifact(run_state(run), "design")
    assert art["html"] is None and art["mtime"] == 0, "the next call retries"

    full[0] = False
    assert mt("refresh", cwd=git_repo).code == 0
    assert artifact_data(run, "design")["title"] == "D"


# ---------------------------------------------------------------- the progress log


def line(kind: str, text: str, at: str | None = None, children: list | None = None) -> dict:
    return {"at": at, "kind": kind, "text": text, "children": children or []}


def entry(task: int | None, title: str, lines: list, at: str | None = None) -> dict:
    return {"at": at, "task": task, "title": title, "lines": lines}


def kinds(e: dict) -> list[str]:
    return [x["kind"] for x in e["lines"]]


def test_parse_progress_fixture():
    text = (FIXTURES / "progress.txt").read_text()
    parsed = MT.parse_progress(text)
    assert parsed["header"] == {
        "plan": "docs/plans/20261106-go-ask-answer-tool.md",
        "branch": "go-ask-answer-tool",
        "started": "2026-11-06 20:46:02",
    }
    entries = parsed["entries"]
    assert [(e["at"], e["task"], e["title"]) for e in entries] == [
        ("2026-11-06 20:50:16", 1, "State dir, normalization and turn journal"),
        ("2026-11-06 21:13:39", 6, "Verify acceptance criteria"),
        ("2026-11-06 21:20:01", 7, "[Final] Update documentation"),
        (None, None, "Review"),
        ("2026-11-06 23:14:36", None, "finalize: completed"),
    ]
    task1, task6, task7, review, final = entries

    assert kinds(task1) == ["item"] * 4 + ["decision"] * 3
    assert task1["lines"][0] == line(
        "item",
        "modified: mcps/go-ask/turns.go (new), mcps/go-ask/turns_test.go (new), "
        "docs/plans/20261106-go-ask-answer-tool.md",
    )
    assert task1["lines"][4]["text"].startswith("task 1: stateDir falls back to os.TempDir()")
    assert task1["lines"][4]["at"] is None, "piped decisions carry no stamp"

    # nested items stay with their parent
    assert kinds(task6) == ["item"] * 5 + ["deviation", "decision", "decision"]
    e2e = task6["lines"][4]
    assert e2e["text"].startswith("live e2e (Claude Code 2.1.319")
    assert [c["kind"] for c in e2e["children"]] == ["item"] * 7
    assert e2e["children"][0]["text"].startswith("AGTERM_PANE_ID in the hook env: yes")
    assert e2e["children"][1] == line(
        "item", "(a) short message: answer right after ask = pending; after the turn = done 'ALPHA'"
    )
    assert all(c["children"] == [] for c in e2e["children"])
    assert task6["lines"][5]["text"].startswith("task 6: the plan's assumption")

    assert kinds(task7) == ["item"] * 4 + ["decision"] * 3 + ["deviation"]
    assert "~/.local/bin/go-ask" in task7["lines"][5]["text"], "home paths are scrubbed in the fixture"

    # the review rounds and the fixers' lines after them, not under task 7
    reviews = [x for x in review["lines"] if x["kind"] == "review"]
    prefixes = [
        "review round 1: 3 major",
        "review round 2: 1 major",
        "review round 3 (final): 3 major",
        "review round 3 fix (commit 1579e77), the user's rule",
        "review round 4 (confirming, final): 0 gating",
    ]
    assert len(reviews) == len(prefixes)
    assert all(x["text"].startswith(p) for x, p in zip(reviews, prefixes, strict=True))
    assert all(x["at"] is None for x in reviews)
    fixer = [x for x in review["lines"] if x["kind"] in ("decision", "deviation")]
    assert len(fixer) == 15 and all(x["text"].startswith("fixer: ") for x in fixer)
    assert fixer[0]["at"] == "2026-11-06 21:49:33" and fixer[0]["kind"] == "decision"
    assert fixer[5]["at"] == "2026-11-06 21:49:33" and fixer[5]["kind"] == "deviation"
    assert fixer[10]["at"] is None, "with and without the stamp"
    assert review["lines"][1] == line(
        "item",
        "confirmed: adversarial-1 (queued prompt read as a turn boundary; queued message got the host turn's reply, "
        "stored final), adversarial-2 and …",
    )

    assert kinds(final) == ["item"] * 4 + ["decision", "text"]
    assert final["lines"][4]["text"].startswith("finalize: squashed the three review-fix rounds")
    assert final["lines"][-1] == line("text", "completed", "2026-11-06 23:17:52")


def test_parse_progress_keeps_every_line():
    """Every non-blank line after the header is an entry's start, a line or a child: nothing is dropped."""
    text = (FIXTURES / "progress.txt").read_text()
    entries = MT.parse_progress(text)["entries"]
    starts = sum(e["title"] != "Review" for e in entries)
    rows = sum(1 + len(x["children"]) for e in entries for x in e["lines"])
    body = [x for x in text.split("\n")[5:] if x.strip()]
    assert starts + rows == len(body)


def test_parse_progress_entries_and_lines():
    text = "\n".join(
        [
            "# progress",
            "Plan: p.md",
            "---",
            "[2026-01-02 03:04:05] task 1: First <b>",
            "- modified: a.py",
            "  - nested one",
            "    - deeper",
            "[decision] task 1: plain",
            "[2026-01-02 03:04:06] [deviation] task 1: stamped",
            "[2026-01-02 03:04:07] - stamped item",
            "Task 2: Capital",
            "[known-limitation] review round 1 minor: kept as text",
            "--- review phase 1: findings ---",
            "   indented prose",
            "",
            "review round 1: 0 critical, 1 major; 1 gating",
            "- confirmed: x",
            "[decision] fixer: why",
            "review round 1 fixes (commit ea36651)",
            "review fix round 2 (commit d190256)",
            "review leftovers (2 minor): fixer",
            "review round 3 (confirming, final): 0 findings clean",
            "fixer: leftovers",
            "- fixes: y",
            "review round 4: clean",
            "[2026-01-02 05:00:00] finalize: completed",
            "- rebase: success",
            "[decision] finalize: no squash",
            "[2026-01-02 05:01:00] completed",
        ]
    )
    parsed = MT.parse_progress(text)
    assert parsed["header"] == {"plan": "p.md"}
    assert parsed["entries"] == [
        entry(
            1,
            "First <b>",
            [
                line("item", "modified: a.py", children=[line("item", "nested one"), line("item", "deeper")]),
                line("decision", "task 1: plain"),
                line("deviation", "task 1: stamped", "2026-01-02 03:04:06"),
                line("item", "stamped item", "2026-01-02 03:04:07"),
            ],
            "2026-01-02 03:04:05",
        ),
        entry(
            2,
            "Capital",
            [
                line("text", "[known-limitation] review round 1 minor: kept as text"),
                line("text", "--- review phase 1: findings ---"),
                line("text", "indented prose"),
            ],
        ),
        entry(
            None,
            "Review",
            [
                line("review", "review round 1: 0 critical, 1 major; 1 gating"),
                line("item", "confirmed: x"),
                line("decision", "fixer: why"),
                line("review", "review round 1 fixes (commit ea36651)"),
                line("review", "review fix round 2 (commit d190256)"),
                line("review", "review leftovers (2 minor): fixer"),
                line("review", "review round 3 (confirming, final): 0 findings clean"),
            ],
        ),
        entry(None, "fixer: leftovers", [line("item", "fixes: y")]),
        entry(None, "Review", [line("review", "review round 4: clean")]),
        entry(
            None,
            "finalize: completed",
            [
                line("item", "rebase: success"),
                line("decision", "finalize: no squash"),
                line("text", "completed", "2026-01-02 05:01:00"),
            ],
            "2026-01-02 05:00:00",
        ),
    ]


def test_parse_progress_lines_before_the_first_entry():
    text = "- orphan item\n  - nested orphan\n[decision] early\nprose\ntask 1: A\n"
    assert MT.parse_progress(text) == {
        "header": {},
        "entries": [
            entry(
                None,
                "",
                [
                    line("item", "orphan item", children=[line("item", "nested orphan")]),
                    line("decision", "early"),
                    line("text", "prose"),
                ],
            ),
            entry(1, "A", []),
        ],
    }
    # a nested item with no line before it in its entry is a line of its own
    assert MT.parse_progress("task 1: A\n  - first\n")["entries"][0]["lines"] == [line("item", "first")]


@pytest.mark.parametrize(
    ("text", "header", "first"),
    [
        ("# progress\nPlan: a.md\nBranch: b\nStarted: 2026-01-02 03:04:05\n---\ntask 1: A\n", None, "task"),
        ("# progress\n---\ntask 1: A\n", {}, "task"),
        ("Plan: a.md\n---\ntask 1: A\n", {}, "text"),  # no `# ` title: no header
        ("# progress\nPlan: a.md\ntask 1: A\n", {}, "text"),  # no `---`
        ("# progress\nPlan: a.md\nsome prose\n---\ntask 1: A\n", {}, "text"),  # a line that is no field
        ("# progress\ntask 1: A\n---\n", {}, "text"),  # an entry inside the block
    ],
)
def test_parse_progress_header(text, header, first):
    parsed = MT.parse_progress(text)
    if header is None:
        header = {"plan": "a.md", "branch": "b", "started": "2026-01-02 03:04:05"}
    assert parsed["header"] == header
    head = parsed["entries"][0]
    if first == "task":
        assert head["task"] == 1 and len(parsed["entries"]) == 1
    else:
        assert head["task"] is None and head["lines"][0] == line("text", text.split("\n")[0])


@pytest.mark.parametrize("text", ["", "\n", "  \n\n", "# progress\nPlan: a\n---\n"])
def test_parse_progress_empty(text):
    parsed = MT.parse_progress(text)
    assert parsed["entries"] == []
    assert parsed["header"] == ({"plan": "a"} if "Plan" in text else {})


def test_parse_progress_line_ends():
    # a lone \r inside a logged line stays in it; CRLF line ends are dropped
    parsed = MT.parse_progress("task 1: A\r\n- drop \r, unwrap\r\n[decision] task 1: d\r\n")
    assert parsed["entries"] == [entry(1, "A", [line("item", "drop \r, unwrap"), line("decision", "task 1: d")])]


def test_progress_payload(mt, git_repo, run_state, tmp_path):
    run = init_run(mt, git_repo)
    log = tmp_path / "progress-x.txt"
    log.write_bytes(b"# progress\nPlan: p.md\n---\n[2026-01-02 03:04:05] task 1: A <script>\n- drop \r, unwrap\n")
    assert mt("artifact", "progress", str(log), cwd=git_repo).code == 0
    data = artifact_data(run, "progress")
    assert sorted(data) == ["entries", "header", "raw", "source", "updated"]
    assert data["source"] == str(log)
    assert data["raw"] == log.read_bytes().decode(), "the whole file, its \\r kept"
    assert data["header"] == {"plan": "p.md"}
    assert data["entries"] == [
        entry(1, "A <script>", [line("item", "drop \r, unwrap")], "2026-01-02 03:04:05"),
    ]
    raw = (run / "artifacts" / "progress.js").read_bytes()
    assert raw.isascii() and b"<script>" not in raw
    # the static page is the log as a code block, as before
    page = Path(artifact(run_state(run), "progress")["html"]).read_text()
    assert '<pre><code class="language-text"># progress' in page and "A &lt;script&gt;" in page


def test_progress_payload_follows_the_log(mt, git_repo, run_state, tmp_path):
    run = init_run(mt, git_repo)
    plan = git_repo / "docs" / "plans" / "p.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("### Task 1: A\n- [ ] one\n")
    log = tmp_path / "progress.txt"
    assert mt("plan", str(plan), "--progress", str(log), cwd=git_repo).code == 0
    assert not (run / "artifacts" / "progress.js").exists(), "no log yet, no payload"

    log.write_text("# progress\n---\n[2026-01-02 03:04:05] task 1: A\n- modified: a\n")
    assert mt("refresh", cwd=git_repo).code == 0
    first = artifact_data(run, "progress")
    assert [e["title"] for e in first["entries"]] == ["A"]

    with log.open("a") as f:
        f.write("review round 1: clean\n")
    bump_mtime(log)
    assert mt("refresh", cwd=git_repo).code == 0
    data = artifact_data(run, "progress")
    assert [e["title"] for e in data["entries"]] == ["A", "Review"]
    assert data["updated"] > first["updated"] and data["raw"].endswith("review round 1: clean\n")


def test_artifact_payload_progress_reads_the_source(tmp_path):
    log = tmp_path / "progress.txt"
    log.write_text("task 3: C\n")
    art = {"id": "progress", "source": str(log)}
    payload = MT.artifact_payload(tmp_path, {}, art)
    assert payload == {"source": str(log), "header": {}, "entries": [entry(3, "C", [])], "raw": "task 3: C\n"}
    # the caller's text wins over the file: the page and the payload come from one read
    assert MT.artifact_payload(tmp_path, {}, art, text="task 4: D\n")["entries"] == [entry(4, "D", [])]


# ---------------------------------------------------------------- changes


def feature_branch(repo: Path) -> tuple[str, str]:
    """Branch `feat` off main with one commit; returns (merge-base, head)."""
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "src" / "b.txt").write_text("b\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "feat")
    return base, git(repo, "rev-parse", "HEAD")


@pytest.fixture
def plannotator(isolate, monkeypatch) -> Path:
    """A plannotator in a directory with a space, first on PATH (set_changes only looks it up)."""
    path = write_exec(isolate.tmp / "my bin" / "plannotator", "#!/bin/sh\nexit 1\n")
    monkeypatch.setenv("PATH", f"{path.parent}{os.pathsep}{os.environ['PATH']}")
    return path


def open_command(run: Path) -> list[str]:
    """The changes artifact's command, split: `mt --run <run> changes open --agterm` with mt's interpreter."""
    mt_path = str(Path(MT.__file__).resolve())
    return [MT.sys.executable, mt_path, "--run", str(run), "changes", "open", "--agterm"]


def test_changes_uses_merge_base(mt, git_repo, run_state, plannotator):
    base, _ = feature_branch(git_repo)
    run = init_run(mt, git_repo)
    r = mt("artifact", "changes", cwd=git_repo / "src")
    assert r.code == 0, r.err
    state = run_state(run)
    art = artifact(state, "changes")
    assert art["cwd"] == str(git_repo)
    assert shlex.split(art["command"]) == open_command(run)
    assert art["html"] is None and art["source"] is None and art["updated"] > 0
    assert art["hint"] == f"plannotator review {base[:12]}"
    assert state["plannotator"] == str(plannotator), "the agent's PATH finds it; an agterm overlay would not"


def test_changes_command_is_shell_quoted(tmp_path, plannotator):
    run = tmp_path / "state dir" / "it's a run"
    state: dict = {}
    MT.set_changes(run, state, "/wt", "abc")
    assert shlex.split(state["artifacts"][0]["command"]) == open_command(run)


def test_changes_prefers_review_base(mt, git_repo, run_state, plannotator):
    _, head = feature_branch(git_repo)
    run = init_run(mt, git_repo)
    assert mt("set", f"review_base={head}").code == 0
    assert mt("artifact", "changes", "--hint", "Changes", cwd=git_repo).code == 0
    art = artifact(run_state(run), "changes")
    assert shlex.split(art["command"]) == open_command(run) and art["hint"] == "Changes"

    # registering again updates the one entry
    assert mt("set", "review_base=HEAD~1").code == 0
    assert mt("artifact", "changes", cwd=git_repo).code == 0
    state = run_state(run)
    assert [a["id"] for a in state["artifacts"]] == ["changes"]
    assert artifact(state, "changes")["hint"] == "plannotator review HEAD~1"


def test_changes_appear_once_review_base_is_set(mt, git_repo, run_state, plannotator):
    base, _ = feature_branch(git_repo)
    run = init_run(mt, git_repo)
    plan = git_repo / "plan.md"
    plan.write_text("### Task 1: a\n- [ ] x\n")
    assert mt("plan", str(plan), cwd=git_repo).code == 0
    assert all(a["id"] != "changes" for a in run_state(run)["artifacts"]), "no review_base yet: Changes stays off"

    assert mt("set", f"review_base={base}").code == 0
    assert mt("refresh", cwd=git_repo).code == 0
    art = artifact(run_state(run), "changes")
    assert shlex.split(art["command"]) == open_command(run) and art["cwd"] == str(git_repo)
    assert art["hint"] == f"plannotator review {base[:12]}"

    # later refreshes keep the entry as registered; `mt artifact changes` still updates it
    updated = art["updated"]
    assert mt("refresh", cwd=git_repo).code == 0
    assert artifact(run_state(run), "changes")["updated"] == updated


def test_changes_without_plannotator(mt, git_repo, run_state, monkeypatch):
    which = MT.shutil.which
    monkeypatch.setattr(
        MT.shutil, "which", lambda name, *a, **kw: None if name == "plannotator" else which(name, *a, **kw)
    )
    feature_branch(git_repo)
    run = init_run(mt, git_repo)
    assert mt("artifact", "changes", cwd=git_repo).code == 0
    state = run_state(run)
    art = artifact(state, "changes")
    assert art["command"] is None and art["cwd"] == str(git_repo)
    assert art["hint"] == "plannotator is not installed"
    assert state["plannotator"] is None


def test_changes_in_worktree_runs_there(mt, git_repo, run_state, plannotator):
    base, _ = feature_branch(git_repo)
    git(git_repo, "checkout", "-q", "main")
    wt = git_repo.parent / "wt"
    git(git_repo, "worktree", "add", "-q", str(wt), "feat")
    run = init_run(mt, wt)
    assert mt("artifact", "changes", cwd=wt).code == 0
    art = artifact(run_state(run), "changes")
    assert art["cwd"] == str(wt) and art["hint"] == f"plannotator review {base[:12]}"
    # from the main checkout the worktree check refuses
    r = mt("artifact", "changes", cwd=git_repo)
    assert r.code == 1 and "worktree" in r.err


# ---------------------------------------------------------------- errors


def test_missing_source_file(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    r = mt("artifact", "design", str(run / "nope.md"), cwd=git_repo)
    assert r.code == 1 and "no such file" in r.err
    assert run_state(run)["artifacts"] == []
    assert renders == []


def test_unreadable_source_keeps_previous_html(mt, git_repo, run_state, renders):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("good\n")
    assert mt("artifact", "design", str(design), cwd=git_repo).code == 0
    before = artifact(run_state(run), "design")
    html_before = Path(before["html"]).read_text()

    # the source turns into something mt cannot read: the page and the entry stay as they were
    design.unlink()
    design.mkdir()
    bump_mtime(design)
    r = mt("refresh", cwd=git_repo)
    assert r.code == 0
    assert f"mt: warning: artifact design: cannot render {design}" in r.err
    after = artifact(run_state(run), "design")
    assert after["html"] == before["html"] and after["mtime"] == before["mtime"]
    assert after["updated"] == before["updated"]
    assert Path(after["html"]).read_text() == html_before
    assert sorted(p.name for p in (run / "artifacts").iterdir()) == ["design.html", "design.js"]

    # readable again: the next refresh retries and succeeds
    design.rmdir()
    design.write_text("bad\n")
    bump_mtime(design, 20)
    assert mt("refresh", cwd=git_repo).code == 0
    assert "<p>bad</p>" in Path(artifact(run_state(run), "design")["html"]).read_text()


def test_unreadable_source_on_first_render(mt, git_repo, run_state, monkeypatch):
    run = init_run(mt, git_repo)
    design = run / "design.md"
    design.write_text("x\n")
    monkeypatch.setattr(MT, "ASSETS", run / "no-assets")  # doc.html missing
    r = mt("artifact", "design", str(design), cwd=git_repo)
    assert r.code == 0 and "mt: warning: artifact design: cannot render" in r.err
    art = artifact(run_state(run), "design")
    assert art["html"] is None and art["mtime"] == 0


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("bogus", "x.md"), "unknown id 'bogus'"),
        (("changes", "x.md"), "takes no PATH"),
        (("design",), "PATH is required"),
    ],
)
def test_bad_arguments(mt, git_repo, run_state, args, message):
    run = init_run(mt, git_repo)
    r = mt("artifact", *args, cwd=git_repo)
    assert r.code == 1 and message in r.err
    assert run_state(run)["artifacts"] == []


def test_artifact_without_run(mt, git_repo):
    r = mt("artifact", "design", "README.md", cwd=git_repo)
    assert r.code == 1 and "no active run" in r.err


def test_changes_without_merge_base(mt, git_repo, run_state, plannotator):
    run = init_run(mt, git_repo)
    git(git_repo, "checkout", "-q", "--orphan", "lonely")
    (git_repo / "x").write_text("x\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "orphan")
    r = mt("artifact", "changes", cwd=git_repo)
    assert r.code == 1 and "no merge-base" in r.err
    assert run_state(run)["artifacts"] == []


def test_changes_falls_back_to_origin_default(mt, git_repo, run_state, plannotator, tmp_path):
    """No local default branch (only origin/main): the merge-base comes from origin/<default>."""
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "origin", "main")
    git(git_repo, "remote", "set-head", "origin", "main")
    base, _ = feature_branch(git_repo)
    git(git_repo, "branch", "-q", "-D", "main")
    run = init_run(mt, git_repo)
    assert mt("artifact", "changes", cwd=git_repo).code == 0
    assert artifact(run_state(run), "changes")["hint"] == f"plannotator review {base[:12]}"


def test_wrapup_registers_the_page_as_it_is(mt, git_repo, run_state, tmp_path):
    """`artifact wrapup` takes a finished HTML page: no render, no copy, its directory as cwd."""
    run = init_run(mt, git_repo)
    page = tmp_path / "tasks" / "2026-01-01-x" / "index.html"
    page.parent.mkdir(parents=True)
    page.write_text("<!doctype html><h1>X</h1>\n")
    assert mt("artifact", "wrapup", str(page), cwd=git_repo).code == 0
    art = artifact(run_state(run), "wrapup")
    assert art["html"] == art["source"] == str(page) and art["cwd"] == str(page.parent)
    assert art["command"] is None and art["updated"] > 0
    assert not (run / "artifacts" / "wrapup.html").exists() and not (run / "artifacts" / "wrapup.js").exists()
    assert page.read_text() == "<!doctype html><h1>X</h1>\n"
    assert "wrapup" not in MT.PAYLOAD_IDS and "wrapup" not in MT.VIEWER_TABS


def test_wrapup_survives_a_refresh_and_follows_the_page(mt, git_repo, run_state, tmp_path):
    """render_changed never renders the page as a code block; `updated` moves only with the file."""
    run = init_run(mt, git_repo)
    page = tmp_path / "index.html"
    page.write_text("<h1>X</h1>\n")
    assert mt("artifact", "wrapup", str(page), cwd=git_repo).code == 0
    before = artifact(run_state(run), "wrapup")
    assert mt("refresh", cwd=git_repo).code == 0
    assert artifact(run_state(run), "wrapup") == before
    bump_mtime(page)
    assert mt("refresh", cwd=git_repo).code == 0
    after = artifact(run_state(run), "wrapup")
    assert after["html"] == str(page) and after["mtime"] != before["mtime"]
    assert not (run / "artifacts" / "wrapup.html").exists()


def test_wrapup_needs_an_existing_page(mt, git_repo, run_state, tmp_path):
    run = init_run(mt, git_repo)
    r = mt("artifact", "wrapup", cwd=git_repo)
    assert r.code == 1 and "PATH is required" in r.err
    r = mt("artifact", "wrapup", str(tmp_path / "missing.html"), cwd=git_repo)
    assert r.code == 1 and "no such file" in r.err
    assert all(a["id"] != "wrapup" for a in run_state(run).get("artifacts", []))


def test_wrapup_registers_after_the_run_is_done(mt, git_repo, run_state, tmp_path):
    """SKILL.md Completion runs the profile's `## finalize` section after `mt done`."""
    run = init_run(mt, git_repo)
    assert mt("done", "--status", "stopped", cwd=git_repo).code == 0
    page = tmp_path / "index.html"
    page.write_text("<h1>X</h1>\n")
    assert mt("artifact", "wrapup", str(page), cwd=git_repo).code == 0
    state = run_state(run)
    assert artifact(state, "wrapup")["html"] == str(page) and state["final_status"] == "stopped"
