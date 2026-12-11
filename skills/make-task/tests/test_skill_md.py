"""SKILL.md and references/profiles.md must name only `mt` commands, flags and values the real `mt` accepts.

The tests here guard invariants: the text against `mt`'s parser and constants, prompts that fill completely,
cross-references that land on a real step, and the git and data safety rules. They do not pin wording,
paragraph order or step numbers.
"""

from __future__ import annotations

import argparse
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import MT, subparsers

SKILL = Path(__file__).resolve().parent.parent / "SKILL.md"
TEXT = SKILL.read_text(encoding="utf-8")
RESOLUTION_LINE = (
    "Paths below are relative to this skill's directory (the one containing this SKILL.md) — "
    "resolve them against it, not the current working directory."
)
# read by the orchestrator only during setup (a new named profile, --update) and by maintainers
PROFILES = SKILL.parent / "references" / "profiles.md"
PROFILES_TEXT = PROFILES.read_text(encoding="utf-8")
PROFILES_RESOLUTION_LINE = (
    "Paths below are relative to this skill's directory, the one containing `SKILL.md` (the parent of this "
    "`references/` directory). Resolve them against it, not the current working directory or this file's "
    "directory."
)
STOP_TOKENS = {"&&", "||", "|", ";", ")", "→", ">", "2>"}


def code_spans(text: str) -> list[str]:
    """Inline code spans plus every line of fenced blocks."""
    spans: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            spans.append(line)
        else:
            spans.extend(re.findall(r"`([^`\n]+)`", line))
    return spans


def mt_calls(text: str) -> list[list[str]]:
    """Token lists after each `mt` word in code, cut at shell separators or the next `mt`."""
    calls: list[list[str]] = []
    for span in code_spans(text):
        for m in re.finditer(r"(?<![\w/.-])mt\s+(.*)", span):
            tokens: list[str] = []
            for tok in m.group(1).split():
                if tok in STOP_TOKENS or tok == "mt":
                    break
                tokens.append(tok.lstrip("[").rstrip(")`;]"))
            if tokens:
                calls.append(tokens)
    return calls


def placeholder(tok: str) -> bool:
    return tok.startswith(("<", '"<', "$", '"$'))


def flat(text: str) -> str:
    """The text with every run of whitespace (line breaks and indents included) as one space."""
    return " ".join(text.split())


def unfenced(text: str) -> list[tuple[str, bool]]:
    """(line, inside a fenced block) for every line; the fence lines themselves count as fenced."""
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            out.append((line, True))
            fenced = not fenced
            continue
        out.append((line, fenced))
    return out


def section(text: str, head: str) -> str:
    """The section whose heading line is `head` (or starts with `head` and a space), up to the next heading of
    the same or a higher level outside fenced blocks."""
    level = len(head) - len(head.lstrip("#"))
    lines = unfenced(text)
    starts = [i for i, (ln, f) in enumerate(lines) if not f and (ln == head or ln.startswith(head + " "))]
    assert len(starts) == 1, f"{len(starts)} headings match {head!r}"
    out = [lines[starts[0]][0]]
    for ln, f in lines[starts[0] + 1 :]:
        m = re.match(r"(#+) ", ln)
        if not f and m and len(m.group(1)) <= level:
            break
        out.append(ln)
    return "\n".join(out) + "\n"


def steps(text: str) -> dict[int, str]:
    """The top-level numbered steps of a section (`N. ` at column 0, outside fenced blocks): number → text up to
    the next top-level step or the section's end."""
    found: dict[int, list[str]] = {}
    cur = None
    for ln, f in unfenced(text):
        m = None if f else re.match(r"(\d+)\. ", ln)
        if m:
            cur = int(m.group(1))
            found[cur] = []
        if cur is not None:
            found[cur].append(ln)
    return {n: "\n".join(body) for n, body in found.items()}


def step_with(text: str, marker: str) -> str:
    """The one top-level step of `text` that contains `marker`."""
    hits = [body for body in steps(text).values() if marker in body]
    assert len(hits) == 1, f"{len(hits)} steps contain {marker!r}"
    return hits[0]


def sub_items(step: str) -> int:
    """The numbered sub-items of a step at the shallowest indent (outside fenced blocks)."""
    indents = [len(m.group(1)) for ln, f in unfenced(step) if not f and (m := re.match(r"( +)\d+\. ", ln))]
    return indents.count(min(indents)) if indents else 0


def table(text: str, header: str) -> str:
    """The markdown table (indent stripped) whose header line starts with `header`, up to its last row."""
    lines = [ln.strip() for ln in text.splitlines()]
    start = next(i for i, ln in enumerate(lines) if ln.startswith(header))
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    return "\n".join(lines[start:end])


CALLS = mt_calls(TEXT)
PROFILES_CALLS = mt_calls(PROFILES_TEXT)
# (file, tokens) for the tests that hold for both files
ALL_CALLS = [("SKILL.md", c) for c in CALLS] + [("profiles.md", c) for c in PROFILES_CALLS]
PARSER = MT.build_parser()


def resolve(tokens: list[str]) -> tuple[argparse.ArgumentParser, list[str], list[str]] | None:
    """(deepest parser, command words, remaining tokens), or None for a placeholder command."""
    rest = list(tokens)
    if rest[:1] == ["--run"]:
        rest = rest[2:]
    parser, words = PARSER, []
    while rest and not rest[0].startswith("-"):
        subs = subparsers(parser)
        if not subs:
            break
        if placeholder(rest[0]):
            return None
        assert rest[0] in subs, f"unknown mt command {' '.join([*words, rest[0]])!r}"
        parser, words = subs[rest[0]], [*words, rest[0]]
        rest = rest[1:]
    return parser, words, rest


def test_frontmatter_and_resolution_line() -> None:
    assert TEXT.startswith("---\nname: make-task\n")
    head = TEXT.split("---", 2)[1]
    assert "description:" in head and "make-task" in head.split("description:", 1)[1]
    for trigger in ("make a task", "run the full dev workflow", "brainstorm, plan, execute and review"):
        assert trigger in head
    allowed = re.search(r"^allowed-tools: (.+)$", head, re.MULTILINE)
    assert allowed is not None
    tools = {t.strip() for t in allowed.group(1).split(",")}
    # no Skill: every companion is a profile copy the orchestrator reads, never a registered skill
    assert tools == {
        "Agent",
        "AskUserQuestion",
        "EnterWorktree",
        "TaskCreate",
        "TaskUpdate",
        "Bash",
        "Read",
        "Write",
        "Edit",
        "Glob",
        "Grep",
    }
    assert RESOLUTION_LINE in TEXT
    # the bundled-file rule: no ${CLAUDE_SKILL_DIR} and no hardcoded install path for mt itself
    assert "${CLAUDE_SKILL_DIR}/scripts" not in TEXT
    assert "~/.claude/skills/make-task" not in TEXT


def test_skill_md_names_mt_calls() -> None:
    assert len(CALLS) > 40
    named = {" ".join(r[1]) for c in CALLS if (r := resolve(c)) is not None}
    for cmd in (
        "init",
        "status",
        "set",
        "phase",
        "activity",
        "assume",
        "decide",
        "event",
        "checkpoint begin",
        "checkpoint end",
        "fail",
        "dirty",
        "done",
        "plan",
        "refresh",
        "artifact",
        "review start",
        "review wait",
        "review result",
        "review verify-final",
        "profile resolve",
        "profile check",
        "profile install-default",
        "changes take",
        "changes close",
    ):
        assert cmd in named, f"SKILL.md never shows `mt {cmd}`"


@pytest.mark.parametrize(("doc", "tokens"), ALL_CALLS, ids=[f"{d}: {' '.join(c)[:60]}" for d, c in ALL_CALLS])
def test_every_flag_exists(doc: str, tokens: list[str]) -> None:
    resolved = resolve(tokens)
    if resolved is None:
        return
    parser, words, rest = resolved
    known = set(parser._option_string_actions)
    for tok in rest:
        if tok.startswith("--"):
            flag = tok.split("=", 1)[0]
            assert flag in known, f"`mt {' '.join(words)}` has no flag {flag} ({doc}: mt {' '.join(tokens)})"


def test_values_are_accepted() -> None:
    for tokens in CALLS:
        resolved = resolve(tokens)
        if resolved is None:
            continue
        _, words, rest = resolved
        args = [t for t in rest if not t.startswith("-")]
        if words == ["set"]:
            pairs = [m.group(1) for t in args if (m := re.match(r"([A-Za-z_]+)=", t))]
            assert pairs, f"mt set without KEY=VALUE: {tokens}"
            for key in pairs:
                assert key in MT.SET_KEYS, f"mt set: unknown key {key}"
        elif words == ["phase"] and args and not placeholder(args[0]):
            assert args[0] in MT.PHASE_IDS
        elif words == ["artifact"] and args and not placeholder(args[0]):
            assert args[0] in MT.ARTIFACT_IDS
    statuses = re.findall(r'mt done --status "([^"<]+)"|mt done --status ([a-z]+)', TEXT)
    assert statuses
    for quoted, bare in statuses:
        assert (quoted or bare) in MT.FINAL_STATUSES
    for status in MT.FINAL_STATUSES:
        assert f"`{status}`" in TEXT, f"SKILL.md does not explain final status {status!r}"


def test_global_run_flag_goes_first() -> None:
    # `--run DIR` after a command other than `review start` would be a parse error
    for _, tokens in ALL_CALLS:
        resolved = resolve(tokens)
        if resolved is None:
            continue
        _, words, rest = resolved
        if "--run" in rest:
            assert words == ["review", "start"], f"--run after `mt {' '.join(words)}`"


def test_set_keys_and_stop_reasons_documented() -> None:
    assert MT.SET_CHOICES["stop_reason"] == ("clean", "not-converging", "round-cap", "degraded", "skipped")
    named = set(re.findall(r"stop_reason=([a-z-]+)", TEXT)) | set(
        re.findall(r"`(not-converging|round-cap)`", TEXT)
    )  # the stop row names those two as `mt set stop_reason=<not-converging or round-cap>`
    assert named == set(MT.SET_CHOICES["stop_reason"])
    for mode in MT.SET_CHOICES["mode"]:
        assert f"mt set mode={mode}" in TEXT
    assert "timeout: 600000" in TEXT


def test_no_pre_profile_names_left() -> None:
    """The planning/revmux plugin roots and the Skill-tool compositions are gone: every phase runs the profile."""
    for name in ("<planning_root>", "<planning_data>", "<scripts>", "<rx>", "<revmux_root>"):
        assert name not in TEXT, f"SKILL.md still names {name}"
    for key in ("planning_root", "planning_data", "revmux_root"):
        assert key not in TEXT, f"SKILL.md still names the init key {key}"
    for skill in ("brainstorm:brainstorm", "planning:make", "revmux:revmux", "planning:plan-review", "planning:exec"):
        assert skill not in TEXT, f"SKILL.md still composes {skill}"
    assert not re.search(r"Skill tool with|Invoke the Skill tool|invokes the Skill tool", TEXT)


def test_profile_keys_are_the_ones_mt_stores() -> None:
    """Every profile key SKILL.md names as `<key>` is one `mt init` stores, and the names table lists them all."""
    named = set(re.findall(r"<((?:profile|brainstorm|plan|exec|review)_[a-z_]+)>", TEXT))
    other_state_keys = {"review_base", "plan_path"}  # run-state keys of their own (mt set, mt plan)
    assert named - other_state_keys <= set(MT.PROFILE_STATE_KEYS), named - other_state_keys - set(MT.PROFILE_STATE_KEYS)
    names = table(TEXT, "| key | value |")
    for key in MT.PROFILE_STATE_KEYS:
        assert f"`<{key}>`" in names, f"the names table does not list <{key}>"


def test_question_rule_tables_match_mt_presets_and_gates() -> None:
    """The preset table's gates are mt's AUTONOMY_PRESETS, and the gate table lists mt's GATES in order."""
    rule = section(TEXT, "## Question rule")
    rows = {
        m.group(1): m.group(2)
        for m in re.finditer(r"^\| `(autonomous|default|interactive)` \|(?:[^|]*\|){2}([^|]*)\|", rule, re.MULTILINE)
    }
    assert set(rows) == set(MT.AUTONOMY_PRESETS)
    for level, gates in MT.AUTONOMY_PRESETS.items():
        assert set(re.findall(r"`([a-z-]+)`", rows[level])) == set(gates), f"{level} preset gates"
    gate_rows = re.findall(r"^\| `([a-z-]+)` \|", table(rule, "| gate |"), re.MULTILINE)
    assert gate_rows == list(MT.GATES)


@pytest.mark.parametrize(("doc", "text"), [("SKILL.md", TEXT), ("profiles.md", PROFILES_TEXT)])
def test_no_card_is_left(doc: str, text: str) -> None:
    """Questions are asked in the terminal: no floating card, no `mt ask`, no `MT_NO_CARDS`."""
    assert not re.search(r"\bcards?\b", text, re.IGNORECASE), f"{doc} still names a card"
    assert "mt ask" not in text, f"{doc} still names `mt ask`"
    assert "MT_NO_CARDS" not in text, f"{doc} still names MT_NO_CARDS"
    assert "ask.json" not in text and "delegate`" not in text


def test_no_reinstall_advice() -> None:
    """An older profile `schema` is raised by the update flow (`mt profile raise-schema`); a reinstall would drop
    the user's edits to the profile, and install-default refuses an existing one."""
    assert "reinstall" not in PROFILES_TEXT and "reinstall" not in TEXT


def test_plan_reviewer_runs_as_a_read_only_agent_without_bypass() -> None:
    """The built-in `Plan` type has no Edit/Write tools, like the `tools:` line of the plan-review copy."""
    step = step_with(section(TEXT, "## Plan"), '`subagent_type: "Plan"`')
    assert "`model: <plan_reviewer_model>`" in step
    assert "general-purpose" not in step
    assert "without `bypassPermissions`" in step
    assert "change no files" in step
    # a Claude Code without the built-in `Plan` type, or no reviewer: no review, recorded, and the run goes on
    assert '`mt assume "no plan review"' in step
    prompts = flat(section(TEXT, "## Subagent prompts"))
    assert "except the plan reviewer" in prompts, "the general-purpose/bypass rule names its one exception"


def test_harness_addendum_fills_exec_scripts() -> None:
    """The append line names the profile's exec scripts; the orchestrator fills them in with the other values."""
    harness = section(TEXT, "### Harness addendum")
    assert "| bash <exec_scripts>/append-progress.sh PROGRESS_FILE_PATH" in harness
    fill = harness[: harness.index("```text")]
    for value in ("`<review_base>`", "`<exec_scripts>`", "`<pre-existing paths>`"):
        assert value in fill, f"the addendum's fill-in list does not name {value}"
    assert "${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts" not in TEXT


# stage-and-commit.sh is not used: it ends in a bare `git commit`, which commits the whole index
EXEC_SCRIPTS = {"create-branch", "init-progress", "append-progress", "move-plan", "resolve-file"}
EXEC_PROMPTS = {"task", "fixer", "finalizer", "stats"}


def test_exec_resources_are_the_planned_ones() -> None:
    """Only the exec companion's listed scripts and prompts are used, through resolve-file.sh for the prompts,
    and each is part of the exec companion contract `mt profile check` enforces."""
    scripts = set(re.findall(r"<exec_scripts>/([a-z-]+)\.sh", TEXT))
    assert scripts == EXEC_SCRIPTS
    assert {f"{s}.sh" for s in scripts} <= set(MT.EXEC_CONTRACT_SCRIPTS)
    assert not re.search(r"skills/exec/scripts/[a-z-]+\.sh", TEXT), "a script outside <exec_scripts>"
    # the prover's prompt is make-task's own file (assets/prompts/prover.md), not an exec companion prompt
    prompts = set(re.findall(r"prompts/([a-z]+)\.md", TEXT)) - {"prover"}
    assert prompts == EXEC_PROMPTS
    assert "`assets/prompts/prover.md`" in TEXT
    assert {f"{p}.md" for p in prompts} <= set(MT.EXEC_CONTRACT_PROMPTS)
    assert "(cd <main_checkout> && bash <exec_scripts>/resolve-file.sh prompts/<name>.md <exec_data>)" in TEXT
    assert "(cd <main_checkout> && bash <exec_rules> planning-rules.md <exec_data>)" in TEXT
    tokens = table(section(TEXT, "### Resolving and substituting"), "| token | value |")
    assert "| `${CLAUDE_PLUGIN_ROOT}` | `exec_root`" in tokens
    assert "| `RESOLVE_SCRIPT` | `<exec_scripts>/resolve-file.sh` |" in tokens
    assert "| `PLUGIN_DATA_DIR` | `exec_data` |" in tokens


def full_calls(text: str) -> list[tuple[str, list[str]]]:
    """Each `mt …` invocation in code, shell-split with dummy values: (source text, argv for mt)."""
    calls = []
    for span in code_spans(text):
        for m in re.finditer(r"(?<![\w/.-])mt\s+(.*)", span):
            src = m.group(1)
            cmd = re.sub(r"\$\([^)]*\)", "1", src)  # $(git …) substitutions
            cmd = re.sub(r"<[^<>]*>", "1", cmd)  # <n>, <state_dir>, <reason> …
            cmd = cmd.replace("…", "1")
            try:
                tokens = shlex.split(cmd)
            except ValueError:
                tokens = cmd.split()
            argv: list[str] = []
            for tok in tokens:
                if tok in STOP_TOKENS or tok == "mt" or tok.startswith(("2>", ">")):
                    break
                tok = tok.strip("[]`")
                if tok in ("...", ""):
                    continue
                argv.append(tok)
            calls.append((src, argv))
    return calls


def bare_mention(argv: list[str]) -> bool:
    """A prose mention such as `mt done` or `mt review wait` (command words only), not an invocation."""
    resolved = resolve(argv)
    return resolved is None or not resolved[2] and not any(a.startswith("-") for a in argv)


def invocations(text: str) -> list[tuple[str, list[str]]]:
    return [c for c in full_calls(text) if c[1] and "--help" not in c[1] and not bare_mention(c[1])]


FULL = invocations(TEXT)
PROFILES_FULL = invocations(PROFILES_TEXT)
ALL_FULL = [("SKILL.md", *c) for c in FULL] + [("profiles.md", *c) for c in PROFILES_FULL]


@pytest.mark.parametrize(("doc", "src", "argv"), ALL_FULL, ids=[f"{d}: {c[:60]}" for d, c, _ in ALL_FULL])
def test_every_full_call_parses(doc: str, src: str, argv: list[str]) -> None:
    """Required flags and positional arity, not just flag names: a call missing --round-dir or --why fails."""
    try:
        PARSER.parse_args(argv)
    except SystemExit as e:
        pytest.fail(f"{doc} `mt {src}` does not parse as {argv} (exit {e.code})")


def test_full_call_check_catches_a_missing_required_flag() -> None:
    with pytest.raises(SystemExit):
        PARSER.parse_args(full_calls("`mt review start --round <n> --run <run>`")[0][1])
    assert len(FULL) > 30


def launch_line() -> str:
    m = re.search(r"\(cd <main_checkout> && (revmux --task .*?) > <state_dir>/revmux/round-<n>\.json", TEXT)
    assert m, "SKILL.md lost the revmux launch line"
    return m.group(1)


def test_launch_puts_task_and_run_first_as_review_wait_matches() -> None:
    tokens = shlex.split(launch_line())
    assert tokens[:5] == ["revmux", "--task", "<revmux_task>", "--run", "<run>"]
    argv = [t.replace("<revmux_task>", "pr+1.x").replace("<run>", "01-initial") for t in tokens[1:]]
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", *argv])
    try:
        deadline = time.monotonic() + 5
        while not MT.process_alive("pr+1.x", "01-initial") and time.monotonic() < deadline:
            time.sleep(0.02)
        assert MT.process_alive("pr+1.x", "01-initial"), "mt review wait would not see the documented launch"
        assert not MT.process_alive("pr+1.x", "01-init")
    finally:
        proc.kill()
        proc.wait()


def branch_step() -> str:
    """The Exec step that creates the branch, records review_base and commits the plan."""
    return step_with(section(TEXT, "## Exec"), "`mt head review_base`")


def test_review_base_is_taken_after_the_branch_exists_and_before_the_plan_commit() -> None:
    """EnterWorktree (worktree.baseRef) moves HEAD, so review_base must be read after the branch steps of
    both modes, right before the plan commit."""
    step = branch_step()
    take = step.index("`mt head review_base`")
    assert step.count("mt head review_base") == 1 and "mt set review_base" not in TEXT
    assert step.index("the `EnterWorktree` tool") < take
    assert step.index("`git -C <toplevel> checkout -b <name>`") < take
    assert take < step.rindex("commit -m")
    assert "forks from it" not in TEXT, "EnterWorktree does not fork the user's branch under worktree.baseRef=fresh"


def test_branch_base_runs_after_the_branch_and_before_review_base() -> None:
    """mt branch-base may move a fresh worktree branch, so it runs after the branch steps of both modes and
    before review_base is read (it refuses after)."""
    step = branch_step()
    take = step.index("`mt head review_base`")
    run = step.rindex("`mt branch-base`", 0, take)
    assert step.index("the `EnterWorktree` tool") < run
    assert step.index("`git -C <toplevel> checkout -b <name>`") < run


def test_local_base_addendum_replays_only_the_task_onto_the_local_default() -> None:
    """With base_ref = the local default the finalizer must not rebase onto origin (it would rewrite the local
    commits): the addendum replays from review_base onto the local default, and the finalizer prompt gets it."""
    addendum = section(TEXT, "### Local-base addendum")
    block = addendum[addendum.index("```text\n") : addendum.rindex("```")]
    assert "git rebase --onto DEFAULT_BRANCH <review_base>" in block
    assert "DEFAULT_BRANCH..HEAD" in block
    assert "skip every git fetch" in block
    assert not re.search(r"\bmt [a-z]", block), "a project override of finalizer.md never sees mt commands"
    assert not re.search(r"\bstep \d", block, re.IGNORECASE), "no step numbers: an overridden finalizer.md may number differently"
    assert "`<review_base>`" in addendum
    assert "local-base" in step_with(section(TEXT, "### Resolving and substituting"), "task →")
    assert "local-base addendum" in section(TEXT, "### Finalize")


def test_worktree_mode_names_no_git_the_isolation_guard_refuses() -> None:
    """After EnterWorktree Claude Code refuses `git -C <main_checkout>`, git inside `$(...)`, a `cd` into the main
    checkout next to git, and Write/Edit into the main checkout; those reads go through mt."""
    assert "git -C <main_checkout>" not in TEXT[TEXT.index("the `EnterWorktree` tool") :]
    # git inside $(...) only in the in-place stash recipes, which worktree mode never runs
    for block in re.findall(r"```[a-z]*\n(.*?)```", TEXT, re.DOTALL):
        if "$(git " in block:
            assert "stash" in block, block[:80]
    inline = [s for ln, f in unfenced(TEXT) if not f for s in re.findall(r"`([^`\n]+)`", ln)]
    assert not [s for s in inline if "$(git" in s]
    for cmd in ("mt head review_base", "mt head loop_start_sha", "mt head reviewed_sha",
                "mt main-branch --expect", "mt revmux exclude --toplevel <toplevel>", "mt revmux archive --task"):
        assert cmd in TEXT, cmd
    assert "`<worktree_path>/.revmux/tasks`" in section(TEXT, "### Where revmux runs")
    harness = flat(TEXT[TEXT.index("MAKE-TASK HARNESS RULES") : TEXT.index("### Fixer addendum")])
    assert "no git inside $(...)" in harness
    assert "\n## Worktree isolation\n" in TEXT


def test_in_place_branch_uses_the_free_name_and_runs_before_anything_is_stashed() -> None:
    """create-branch.sh checks out an existing branch of the plan's name (stale, merged, or held by a
    worktree, so it fails); in place the one free-name recipe of both modes picks the name, and the branch is
    created before the .revmux save and the stash push, so a branch failure never strands the stash."""
    step = branch_step()
    assert "bash <exec_scripts>/create-branch.sh --print-name <plan>" in step
    assert "bash <exec_scripts>/create-branch.sh <plan>" not in TEXT, "create-branch.sh must not create the branch"
    assert step.count("while git -C <main_checkout> show-ref") == 1, "one free-name recipe for both modes"
    order = [
        step.index("`git -C <toplevel> checkout -b <name>`"),
        step.index("mt_diff --cached -- .revmux"),
        step.index("`mt dirty --exclude <plan>`"),
        step.index('stash push -u -m "make-task <run_id>"'),
    ]
    assert order == sorted(order)


def test_harness_commits_with_a_pathspec_not_stage_and_commit() -> None:
    """stage-and-commit.sh runs `git add -- <paths>` and a bare `git commit`, which sweeps whatever else is
    staged into the task commit; the harness rule commits only the named paths."""
    harness = TEXT[TEXT.index("MAKE-TASK HARNESS RULES") : TEXT.index("### Fixer addendum")]
    assert "git --literal-pathspecs add -- <path> ...\n" in harness, "literal pathspecs: a path is never read as a glob"
    assert 'git --literal-pathspecs commit -m "<message>" -- <path> ...' in harness
    assert "each command in its own Bash call" in harness, "a chain is refused in a worktree-isolated session"
    assert "Do not use stage-and-commit.sh" in harness
    assert "scripts/stage-and-commit.sh" not in TEXT


def test_revmux_edits_are_set_aside_before_the_finalizer_and_put_back_on_every_path() -> None:
    """`git rebase` refuses a tracked file with unstaged changes, and in place an edited `.revmux/` profile is the
    only dirt left at Finalize: the aside recipe runs before the finalizer, Completion puts the working copies
    back before the index restage, and every stop and the Recovery text cover the saved copies."""
    finalize = section(TEXT, "### Finalize")
    aside = "mt revmux aside --state-dir <state_dir> --toplevel <toplevel>"
    assert finalize.index(aside) < finalize.index("mt checkpoint begin finalize`;")
    completion = section(TEXT, "### Completion")
    put_back = "mt revmux put-back --state-dir <state_dir> --toplevel <toplevel>"
    assert completion.index(put_back) < completion.index("revmux_index=ok")
    errors = section(TEXT, "## Errors")
    stops = errors[errors.index("**Every stop gives the stash back**") :]
    assert "`mt revmux put-back`" in stops
    # the working-copy backup is never done in shell again: no readlink/ln/cmp recipe for revmux-tree
    assert "mt_same" not in TEXT and "mt_copy" not in TEXT and "readlink" not in TEXT
    assert "revmux-tree/list" in section(TEXT, "## Recovery")
    assert "| setting `.revmux/` aside fails" in errors


def test_prompt_layers_keep_the_harness_last() -> None:
    """Precedence is this file > the profile's `## <phase>` section > the copy; in the task prompt the profile's
    `## exec` section comes before the harness addendum, so the harness's rules win; the fixer and the finalizer
    get no profile section."""
    precedence = steps(section(TEXT, "## Precedence"))
    layers = [
        next(n for n, body in precedence.items() if body.startswith(f"{n}. **{name}"))
        for name in ("This file", "The profile's", "The companion")
    ]
    assert layers == sorted(layers)
    append = flat(step_with(section(TEXT, "### Resolving and substituting"), "task →"))
    task = append[append.index("task →") : append.index("; fixer →")]
    assert task.index("the profile's `## exec` section") < task.index("harness")
    assert "## exec" not in append[append.index("; fixer →") :], "only the task prompt gets the profile's section"


def test_placeholder_check_covers_the_harness_fill_ins() -> None:
    """An unfilled `<exec_scripts>` turns every `[decision]` line into a failed redirection; the placeholder
    grep catches it with the other placeholders."""
    resolving = section(TEXT, "### Resolving and substituting")
    grep = re.search(r"`grep -nE '([^']+)' <state_dir>/prompts/<name>\.md`", resolving)
    assert grep is not None
    tokens = grep.group(1).split("|")
    harness = section(TEXT, "### Harness addendum")
    for fill in ("<exec_scripts>", "<review_base>", "<pre-existing paths>"):
        assert fill in tokens, fill
        assert fill in harness[: harness.index("```text\nMAKE-TASK HARNESS")]


PROVER_TOKENS = ("DESIGN_FILE_PATH", "TOPLEVEL", "PROOF_SHA", "PROOF_FILE_PATH", "PROOF_DIR")


def test_prover_prompt_fills_completely() -> None:
    """The prover prompt is make-task's own file; its substitution table, the check's grep and the file's own
    tokens are the same five."""
    prover = SKILL.parent / "assets" / "prompts" / "prover.md"
    assert prover.is_file() and "`assets/prompts/prover.md`" in TEXT
    step = step_with(section(TEXT, "### Completion"), "<state_dir>/prompts/prover.md")
    rows = dict(re.findall(r"^\s*\| `([A-Z_]+)` \| (.+) \|$", step, re.MULTILINE))
    assert set(rows) == set(PROVER_TOKENS)
    grep = re.search(r"`grep -nE '([^']+)' <state_dir>/prompts/prover\.md`", step)
    assert grep is not None and set(grep.group(1).split("|")) == set(PROVER_TOKENS)
    body = prover.read_text(encoding="utf-8")
    for token in PROVER_TOKENS:
        assert token in body, f"prover.md does not use {token}"
    assert set(re.findall(r"\b[A-Z]+(?:_[A-Z]+)+\b", body)) <= set(PROVER_TOKENS), "a prover.md token nobody fills"


def test_completion_order_of_the_safety_steps() -> None:
    """finalizer → verify-final → plan move → proof (a tree snapshot before the prover and the compare after) →
    stash restore → `mt done`: the proof runs on the final HEAD, and the user's stash comes back only after it."""
    end = section(TEXT, "## The end of the run")
    order = [
        end.index("`mt checkpoint begin finalize`"),
        end.index("`mt review verify-final`"),
        end.index("bash <exec_scripts>/move-plan.sh <plan_path>"),
        end.index("`mt checkpoint begin proof`"),
        end.index("> <state_dir>/proof-status.before"),
        end.index('"Prove scenarios"'),
        end.index("`cmp <state_dir>/proof-status.before <state_dir>/proof-status.after`"),
        end.index('git -C <toplevel> stash apply -q --index "$s"'),
        end.index('`mt done --status "<S>"'),
    ]
    assert order == sorted(order)
    # the restore applies the stash by sha and never drops an entry by position
    for block in re.findall(r"```bash\n(.*?)```", TEXT, re.DOTALL):
        assert not re.search(r"\bstash (drop|pop)\b", block), block[:80]


def test_revmux_rules_on_the_users_data_stay_in_the_base() -> None:
    """Never offering a project profile and never running archive housekeeping are base rules, not only edits in
    the default copy: a replaced or merged copy cannot drop them."""
    overrides = flat(section(TEXT, "### revmux step overrides"))
    assert "never create or offer the project profile (`.revmux/profile.md`)" in overrides
    assert "never write a round-local `input/profile.md`" in overrides
    assert "**Archive housekeeping** never runs" in overrides


def test_mt_is_the_script_path_run_quietly_by_its_shebang() -> None:
    """`mt` is one word, the script's path: uv runs it from the shebang, quiet as `uv run -q` was."""
    run = section(TEXT, "## How to run `mt`")
    assert "```bash\n<skill dir>/scripts/mt\n```" in run
    assert "uv run" not in run
    assert "never keep `mt` with arguments in a variable" in run
    script = SKILL.parent / "scripts" / "mt"
    assert script.read_text(encoding="utf-8").splitlines()[0] == "#!/usr/bin/env -S uv run -q --script"
    assert script.stat().st_mode & 0o111, "SKILL.md runs the script by its path"


# ---------------------------------------------------------------- step cross-references

# "<Section> step N": the doc and heading of each section a reference may name; profiles.md says
# "SKILL.md Start step 0.4" for SKILL.md's sections and "update step 3.4" for its own Update flow
STEP_TARGETS = {
    "Start": (TEXT, "## Start"),
    "Brainstorm": (TEXT, "## Brainstorm"),
    "Plan": (TEXT, "## Plan"),
    "Exec": (TEXT, "## Exec"),
    "Finalize": (TEXT, "### Finalize"),
    "Completion": (TEXT, "### Completion"),
    "Each round": (TEXT, "### Each round"),
    "Resolving": (TEXT, "### Resolving and substituting"),
    "update": (PROFILES_TEXT, "## Update flow"),
}
NUM = r"\d+(?:\.\d+)?"


def step_refs(text: str, targets: dict[str, tuple[str, str]]) -> list[tuple[str, str]]:
    """(section name, step number) for every "<Section> step N", "<Section> steps N and M", "steps N–M" and
    "step N.k" in the text (line breaks included)."""
    names = "|".join(re.escape(n) for n in sorted(targets, key=len, reverse=True))
    pattern = rf"\b({names}),? steps? ({NUM}(?:(?:, | and | or |–){NUM})*)"
    refs = []
    for m in re.finditer(pattern, flat(text)):
        parts = re.split(r", | and | or ", m.group(2))
        for part in parts:
            if "–" in part:
                lo, hi = (int(x) for x in part.split("–"))
                refs.extend((m.group(1), str(n)) for n in range(lo, hi + 1))
            else:
                refs.append((m.group(1), part))
    return refs


def dangling_step_refs(text: str, targets: dict[str, tuple[str, str]]) -> list[str]:
    """The references of `step_refs` with no such top-level step (or, for "N.k", fewer than k sub-items)."""
    bad = []
    for name, num in step_refs(text, targets):
        doc, head = targets[name]
        found = steps(section(doc, head))
        n, _, k = num.partition(".")
        if int(n) not in found:
            bad.append(f"{name} step {num}: {head} has steps {sorted(found)}")
        elif k and sub_items(found[int(n)]) < int(k):
            bad.append(f"{name} step {num}: step {n} has {sub_items(found[int(n)])} sub-items")
    return bad


@pytest.mark.parametrize(("doc", "text"), [("SKILL.md", TEXT), ("profiles.md", PROFILES_TEXT)])
def test_step_references_point_to_existing_steps(doc: str, text: str) -> None:
    assert len(step_refs(text, STEP_TARGETS)) >= (60 if doc == "SKILL.md" else 5), "the reference scan found too few"
    assert dangling_step_refs(text, STEP_TARGETS) == [], doc


def test_step_reference_check_catches_a_dangling_reference() -> None:
    doc = "## Start\n\n0. **Profile.**\n   1. resolve\n   2. check\n1. init\n\n```text\n7. fenced\n```\n\n## Plan\n"
    targets = {"Start": (doc, "## Start")}
    assert dangling_step_refs("Start step 0.2, then Start steps 0 and 1", targets) == []
    assert dangling_step_refs("see Start step 2", targets) == ["Start step 2: ## Start has steps [0, 1]"]
    assert dangling_step_refs("Start step 7", targets), "a numbered line in a fenced block is no step"
    assert dangling_step_refs("Start step 0.3", targets), "step 0 has two sub-items"
    assert dangling_step_refs("Start step 1.1", targets), "step 1 has none"
    assert dangling_step_refs("Start,\nsteps 0–2", targets) == ["Start step 2: ## Start has steps [0, 1]"]


# ---------------------------------------------------------------- references/profiles.md


def test_profiles_md_is_where_skill_md_points_and_resolves_its_paths() -> None:
    """Start step 0 sends a new named profile and --update there; its bundled paths follow the repo rule."""
    assert "follow `references/profiles.md`" in section(TEXT, "## Start")
    assert PROFILES.is_file()
    assert PROFILES_RESOLUTION_LINE in flat(PROFILES_TEXT)
    for heading in ("## New profile", "## The interview", "## Update flow"):
        assert f"\n{heading}\n" in PROFILES_TEXT, f"profiles.md has no {heading} (SKILL.md Start step 0 names it)"
    # the bundled-file rule: no ${CLAUDE_SKILL_DIR} and no hardcoded install path
    assert "${CLAUDE_SKILL_DIR}" not in PROFILES_TEXT
    assert "~/.claude/skills/make-task" not in PROFILES_TEXT
    assert "`<skill dir>/scripts/mt`" in PROFILES_TEXT


def test_profiles_md_calls_only_mt_profile_commands() -> None:
    """Setup runs before `mt init`: every call is an `mt profile` command, never with --run, and the flows name
    each command they need."""
    assert len(PROFILES_FULL) >= 15
    named = set()
    for src, argv in PROFILES_FULL:
        resolved = resolve(argv)
        assert resolved is not None, src
        _, words, _ = resolved
        assert words[:1] == ["profile"], f"profiles.md calls `mt {src}`, which is not an `mt profile` command"
        assert "--run" not in argv, f"profiles.md `mt {src}` takes --run"
        named.add(" ".join(words[1:]))
    assert named == {
        "resolve",
        "install-default",
        "status",
        "import",
        "check",
        "outdated",
        "tools",
        "fetch",
        "accept",
        "raise-schema",
    }
    assert set(subparsers(subparsers(PARSER)["profile"])) == named, "an `mt profile` command profiles.md never uses"


def test_profiles_md_every_accept_names_the_fetched_tree() -> None:
    """`mt profile accept` installs only the staged tree the user was shown: every call passes `--expect`."""
    accepts = [argv for _, argv in PROFILES_FULL if argv[:2] == ["profile", "accept"]]
    assert accepts and all("--expect" in argv for argv in accepts)


def test_profiles_md_phase_fields_match_mt() -> None:
    """The phases table lists the fields `mt profile check` requires and allows, and which phases may be skip."""
    rows = re.findall(r"^\| `([a-z]+)` \| ([^|]+) \| ([^|]+) \| (yes|no) \|$", PROFILES_TEXT, re.MULTILINE)
    assert [r[0] for r in rows] == list(MT.PROFILE_PHASES)
    for pid, required, optional, skip in rows:
        assert tuple(re.findall(r"`([a-z]+)`", required)) == MT.PHASE_FIELDS[pid][0], f"{pid} required fields"
        assert tuple(re.findall(r"`([a-z]+)`", optional)) == MT.PHASE_FIELDS[pid][1], f"{pid} optional fields"
        assert (skip == "yes") == (pid in MT.SKIPPABLE_PHASES), f"{pid} skip"
    interview = section(PROFILES_TEXT, "## The interview")
    for level in MT.AUTONOMY_PRESETS:
        assert f"`{level}`" in interview
    for gate in MT.GATES:
        assert f"`{gate}`" in interview


def test_profiles_md_source_kinds_match_mt() -> None:
    sources = PROFILES_TEXT[PROFILES_TEXT.index("| source | where the files come from |") :]
    for form in ("plugin:<name>@<marketplace>[:<subpath>]", "git:<url>#<ref>[:<subpath>]", "local"):
        assert form in MT.SOURCE_FORMS and f"| `{form}` |" in sources, form
    assert "| `make-task:default/<id>` |" in sources and "make-task:<profile>/<id>" in MT.SOURCE_FORMS


def test_profiles_md_contracts_match_mt() -> None:
    """The exec and review contracts list exactly what `mt profile check` enforces."""
    exec_contract = section(PROFILES_TEXT, "### Exec contract")
    for name in (*MT.EXEC_CONTRACT_SCRIPTS, *MT.EXEC_CONTRACT_PROMPTS):
        assert f"`{name}`" in exec_contract, f"the exec contract does not list {name}"
    assert "`<exec_scripts>/../references/prompts/`" in exec_contract
    assert "`bash <exec_rules> planning-rules.md <exec_data>`" in exec_contract
    for name in ("<scripts>", "<rules>", "<data dir>"):
        assert name not in PROFILES_TEXT, f"profiles.md names {name}; SKILL.md calls it <exec_...>"
    review_contract = section(PROFILES_TEXT, "### Review contract")
    for name in MT.REVIEW_CONTRACT_SCRIPTS:
        assert f"`{name}`" in review_contract, f"the review contract does not list {name}"
    assert "`requires: [revmux]`" in review_contract


def test_brainstorm_questions_go_in_chat_and_stand_on_their_own() -> None:
    """Brainstorm questions are chat text that restates the task; later ones stay `AskUserQuestion`s."""
    questions = section(TEXT, "### Questions")
    bullets = {b.split("**")[1]: b for b in re.split(r"\n- ", questions) if b.startswith("**")}
    chat = bullets["During Brainstorm, a chat question"]
    for q in ("brainstorm question", "`Scenarios`", "design-section", "preflight", "worktree", "`design` gate"):
        assert q in chat, f"{q} is not a chat question"
    assert "Never an `AskUserQuestion` here" in chat
    menu = bullets["After Brainstorm, one `AskUserQuestion`"]
    for q in ("`plan`", "`review-round`", "error question", "leftovers question"):
        assert q in menu, f"{q} is not an AskUserQuestion"
    rules = section(TEXT, "#### Chat questions")
    assert "`<project> · <task title> · brainstorm`" in rules
    assert "The task in one or two sentences" in rules
    assert "restate it" in rules
    assert "ask the question again in\nfull" in rules
    assert "ends the message and the turn" in rules
