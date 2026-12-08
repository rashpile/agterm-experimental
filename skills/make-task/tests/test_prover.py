"""assets/prompts/prover.md, the prover's prompt the orchestrator fills for the Completion proof step."""

from __future__ import annotations

import re

from conftest import MT
from test_profile import mt_command_re

PROVER = MT.ASSETS / "prompts" / "prover.md"
PLACEHOLDERS = {"DESIGN_FILE_PATH", "TOPLEVEL", "PROOF_SHA", "PROOF_FILE_PATH", "PROOF_DIR"}
TOKEN = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|\bTOPLEVEL\b")


def prover_text() -> str:
    return PROVER.read_text(encoding="utf-8")


def test_prover_prompt_is_a_plain_prompt() -> None:
    """Used as written after substitution: no wrapper fence to strip, no fence at all."""
    text = prover_text()
    assert text.strip()
    assert not any(line.lstrip().startswith("```") for line in text.splitlines())


def test_prover_prompt_uses_exactly_the_five_placeholders() -> None:
    """Every placeholder the orchestrator substitutes appears, and no other token would be left unsubstituted."""
    found = set(TOKEN.findall(prover_text()))
    assert found == PLACEHOLDERS


def test_prover_prompt_names_no_mt_command() -> None:
    """The orchestrator owns the `mt` calls (head, checkpoint, artifact); the prover only writes files."""
    pattern = mt_command_re()
    hits = [line for line in prover_text().splitlines() if pattern.search(line)]
    assert hits == []


def test_prover_prompt_carries_the_statuses_safety_and_frames() -> None:
    """The rules the proof's result depends on are in the prompt, worded as the plan says."""
    text = " ".join(prover_text().split())
    for status in ("`pass`", "`fail`", "`blocked`", "`n/a`"):
        assert f"- {status}:" in text
    assert "A scenario you did not get a result for is `blocked`, never `pass`." in text
    assert "Expected" in text and "Got" in text and "Missing:" in text and "Reason:" in text
    assert "PROOF_DIR/pids" in text and "PROOF_DIR/tmp" in text
    assert "no commit, stash, checkout" in text and "no edit of any file in TOPLEVEL" in text
    assert "NEVER ask anyone anything" in text
    assert "At most two per scenario" in text
    assert "`s<k>.png`" in text and "`s<k>-before.png`" in text and "`s<k>-after.png`" in text
    assert "Commit: PROOF_SHA · Checked:" in text
    assert "![1 after](proof/s1-after.png)" in text
    assert "Link frames as `proof/<file>`" in text


def test_prover_prompt_records_each_pid_and_matches_it_by_start_time() -> None:
    """A rerun prover has no memory of the earlier attempt: the pids file records each PID's start time and
    command line, and both the earlier-attempt cleanup (STEP 1) and the final one (STEP 6) stop a PID only when
    its start time still matches, so a reused PID is left alone. The command line only names the process: a
    wrapper that execs into the server, or a server that renames itself, still gets stopped."""
    text = " ".join(prover_text().split())
    step1 = text[text.index("STEP 1 -") : text.index("STEP 2 -")]
    step3 = text[text.index("STEP 3 -") : text.index("Statuses (")]
    step6 = text[text.index("STEP 6 -") : text.index("STEP 7 -")]
    record = "its PID, a tab, its start time as `ps -o lstart= -p <pid>` prints it, a tab, its command line as `ps -o command= -p <pid>` prints it"
    assert record in step3
    assert "A later attempt stops it only when its start time still matches." in step3
    assert "`ps -o lstart= -p <pid>` prints exactly the start time recorded on that line" in step1
    assert "The recorded command line only names the process in the report" in step1
    assert "`ps -o command=" not in step1
    assert "A line without a start time is never stopped" in step1
    assert "by STEP 1's rule (still running, start time as recorded)" in step6
    assert "command line as recorded" not in text and "both still match" not in text
    assert "Stop every process" not in text


def test_prover_prompt_follows_the_worktree_shell_rules() -> None:
    """The prover gets no addendum, so its prompt carries the one-command-per-call rule, the retry after a
    worktree refusal, and a way to read a background PID without `$!`."""
    text = " ".join(prover_text().split())
    step3 = text[text.index("STEP 3 -") : text.index("Statuses (")]
    assert "one plain command per Bash call, with no `;` or `&&` chain and no shell variable" in step3
    assert "When a command is refused because the session is isolated in a worktree, rewrite it" in step3
    assert "a refusal is not a reason for `blocked`" in step3
    assert "`lsof -ti :<port>`" in step3 and "not through a shell variable such as `$!`" in step3


def test_prover_prompt_keeps_real_data_out_of_the_served_proof_dir() -> None:
    """PROOF_DIR sits under the state root the run's pages are served from, so the prover makes demo data there
    and never copies a real config or data directory in."""
    text = " ".join(prover_text().split())
    step3 = text[text.index("STEP 3 -") : text.index("Statuses (")]
    assert "No real user data, and no copy of it" in step3
    assert "create demo data under PROOF_DIR/tmp" in step3
    assert "copy a config" not in text and "disposable copy" not in text


def test_prover_prompt_shape_renders_each_field_as_its_own_paragraph() -> None:
    """The proof.md shape in the prompt, rendered as the Proof view renders it: Status, Command and Observed
    do not run together into one paragraph, and the frame stays an image."""
    lines = prover_text().splitlines()
    start = lines.index("    # Proof")
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("- "))
    shape = "\n".join(line[4:] for line in lines[start:end])
    html, _ = MT.render_markdown(shape)
    for field in ("Status:", "Command:", "Observed:", "Reason:"):
        assert f"<p>{field}" in html
    assert '<img src="proof/s1-after.png"' in html


def test_prover_prompt_examples_are_generic() -> None:
    """No device or project named in the examples."""
    lowered = prover_text().lower()
    for name in ("ipad", "iphone", "agterm-experimental", "make-task", "revmux", "plannotator"):
        assert name not in lowered
