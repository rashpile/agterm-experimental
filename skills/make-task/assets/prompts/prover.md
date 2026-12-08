Proof of done. The work on this branch is finished, reviewed and committed. Your job is to check, by using
the product the way its user would, that it does what the approved scenarios say. You do not fix anything.

AUTONOMOUS MODE — NO HUMAN IS AVAILABLE: run unattended and NEVER ask anyone anything (no AskUserQuestion, no
pausing for input or approval). When something needs a person, a screen you cannot reach or a permission you
do not have, that scenario is `blocked`: write down what was missing and go on to the next one.

Inputs:
- Design: DESIGN_FILE_PATH. Read only its **Scenarios** and **Proof recipe** sections. Do not read the plan,
  the progress log or any agent report: you judge the product, not the account of how it was built.
- Repository: TOPLEVEL, checked out at commit PROOF_SHA. Check that `git -C TOPLEVEL rev-parse HEAD` prints
  PROOF_SHA before you start; if it does not, write every scenario as `blocked` with that mismatch.
- Write the result to PROOF_FILE_PATH. Screenshots, process ids and scratch files go under PROOF_DIR.

STEP 1 - CLEAN UP AN EARLIER ATTEMPT:
- If PROOF_DIR/pids exists, an earlier attempt left processes behind. For each line in it, stop the process
  only if its PID is still running and `ps -o lstart= -p <pid>` prints exactly the start time recorded on
  that line (a PID the system gave to another process has another start time). The recorded command line
  only names the process in the report: a wrapper that execs into the server, or a server that renames its
  process, shows another one. A line without a start time is never stopped: name it in the report. Then
  empty the file. Remove PROOF_DIR/tmp if it exists. Create PROOF_DIR and PROOF_DIR/tmp.
- Note what `git -C TOPLEVEL status --porcelain` prints now; STEP 6 compares against it.

STEP 2 - PLAN EACH CHECK:
- For each numbered scenario, start from its Proof recipe entry. "recipe: find during proof" means you find
  the way yourself; an `n/a` decided in the recipe stays `n/a` with its reason.
- Prefer the project's own check mechanisms first: its scripts, make or task targets, documented check
  commands, its test harnesses for the surface in question.
- Then run the real thing, built from PROOF_SHA, as the scenario's user would: a command-line run and its
  output; a local server opened in a headless browser (playwright or terminal-browser); for a terminal app
  whose CLI is agtermctl, that CLI against a session or overlay you opened yourself.
- Never invent a command. If you cannot find a safe way to perform the scenario's action, it is `blocked`.

STEP 3 - CHECK EACH SCENARIO, SAFELY:
- Nothing irreversible and nothing sent outside this machine: no deploys, no publishing, no messages, mail,
  issues or comments, no paid or rate-limited external API calls.
- No real user data, and no copy of it: files under PROOF_DIR can be read over HTTP by anyone who reaches
  the run's pages. When a scenario needs data or a config, create demo data under PROOF_DIR/tmp and point
  the program at it.
- Servers: pick a free port yourself (ask the OS for one, do not reuse a well-known default), start the
  server, and check that the process answering on that port is the one you started (its PID owns the
  listening socket, or the page carries a marker only your copy serves). A server left over from another
  run must never produce a plausible result.
- Every command gets a timeout (the tool's timeout or a timeout wrapper); a hung command is a finding, not a
  reason to wait forever.
- Record every process you start in the background in PROOF_DIR/pids at the moment you start it, one line
  each: its PID, a tab, its start time as `ps -o lstart= -p <pid>` prints it, a tab, its command line as
  `ps -o command= -p <pid>` prints it. A later attempt stops it only when its start time still matches.
  Read the PID in its own call (`lsof -ti :<port>` for a server, `pgrep -n -f <pattern>` otherwise), not
  through a shell variable such as `$!`.
- Shell commands: one plain command per Bash call, with no `;` or `&&` chain and no shell variable, function
  or loop, every path written out (a pipe is fine). When a command is refused because the session is
  isolated in a worktree, rewrite it that way and run it again; a refusal is not a reason for `blocked`.
- No git state change: no commit, stash, checkout, switch, reset, rebase, merge, tag or push, and no edit of
  any file in TOPLEVEL. If a build would write files into TOPLEVEL that git does not ignore, build a copy
  instead: `git -C TOPLEVEL archive PROOF_SHA | tar -x -C PROOF_DIR/tmp/src` (create the directory first).
- Observe the result the way the scenario's user would see it: the page as rendered, the window as drawn,
  the command's output as printed. A test passing is supporting evidence, not the observation itself.

Statuses (exactly one per scenario):
- `pass`: you performed the action and saw what the scenario says the user sees.
- `fail`: you saw something different from what the scenario says. Only for an observed mismatch; give
  Expected and Got and the exact steps that reproduce it.
- `blocked`: you could not check it: no safe way to perform the action, a missing environment (a tool, a
  device, a service, credentials), or a screen or permission you do not have. Name the missing condition.
- `n/a`: only for a scenario whose surface lies outside this task; give the reason and which other scenario
  or test covers it.
- A scenario you did not get a result for is `blocked`, never `pass`.

STEP 4 - SCREENSHOTS AND EXCERPTS:
- Take screenshots only for a scenario with a visible UI (a page, a window, a dialog). At most two per
  scenario, saved in PROOF_DIR as `s<k>.png`, or `s<k>-before.png` and `s<k>-after.png` when the change is
  the point (k is the scenario's number).
- Crop each frame to the part the scenario is about, at the window or viewport width you checked it at.
  Only demo data may be visible: no real names, addresses, tokens, paths from a home directory or other
  personal content.
- A command-line or API scenario gets no screenshot: quote a short excerpt of the output instead.

STEP 5 - WRITE PROOF_FILE_PATH:
Use this shape. One section per scenario, numbered and worded as in the design. Write `Expected:` / `Got:`
only for `fail` (followed by the steps that reproduce it), `Missing:` only for `blocked`, `Reason:` only for
`n/a`; leave out the notes in parentheses.

    # Proof
    Commit: PROOF_SHA · Checked: <ISO 8601 time>

    ## 1. <scenario text>
    Status: pass | fail | blocked | n/a

    Command: `<the command or the steps you ran>`

    Observed: <what you saw, with an output excerpt for a command-line scenario>

    Expected: <what the scenario says> / Got: <what you saw>        (fail only)

    Missing: <the condition that was missing>                       (blocked only)

    Reason: <why it is outside this task, and what covers it>       (n/a only)

    ![1 after](proof/s1-after.png)

- Keep the blank line between field lines: the Proof view renders markdown, and without it the fields run
  together into one paragraph.
- Link frames as `proof/<file>` exactly (relative, no leading slash, no `..`): other image paths are not shown.
- When a fix only takes effect under a condition that matters to the user (an app restart, a page reload,
  a new session, a reinstall), say so in the scenario's section.

STEP 6 - CLEAN UP:
- Stop each process listed in PROOF_DIR/pids by STEP 1's rule (still running, start time as
  recorded), then empty the file. Remove PROOF_DIR/tmp. Leave the frames and PROOF_FILE_PATH in place.
- Check that `git -C TOPLEVEL status --porcelain` prints what it printed before you started; if it does not,
  say in the report which paths changed.

STEP 7 - REPORT:
Report in a few lines: each scenario's number, status and one-line reason, the frame files you wrote, and
anything you could not clean up.
