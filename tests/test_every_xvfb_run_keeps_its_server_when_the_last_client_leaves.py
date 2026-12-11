"""Every `xvfb-run` of the workflows starts its Xvfb with `-noreset`, so the server stays up when its last client leaves.

Without `-noreset` an Xvfb regenerates when its last client disconnects, and in doing so it also closes a client it had already accepted but that had not finished
the setup of its connection. That browser reads the end of the connection and prints only `Error: cannot open display: :99`. Seen in the e2e run 48680630126
(job 149630503456): tests/test_detectors_e2e.py::test_the_fingerprint_library_visitorid_is_stable_across_launches, its second launch, while the browser of another
worker on the same :99 was closing.

`-s` replaces the default arguments of `xvfb-run` (`-screen 0 1280x1024x24` on Ubuntu), so a call with no `-s` becomes `-s "-screen 0 1280x1024x24 -noreset"`, and one that
has `-s` gets ` -noreset` at the end of it. A command is a line of a workflow with its continuations joined (`\\` at the end of a line), comments left out; a prefix kept in a
shell variable is a command too (`PRE="xvfb-run -a"` cannot carry its own quotes: use an array, `PRE=(xvfb-run -a -s "... -noreset")`, used as `"${PRE[@]}"`).
The workflows are read as text (no YAML library is a dependency of the tests).
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
XVFB_RUN = re.compile(r"(?<![\w-])xvfb-run(?![\w-])")
SERVER_ARGS = re.compile(r"(?<=\s)-s\s+(?:\"([^\"]*)\"|'([^']*)')")
NORESET = re.compile(r"(?<![\w-])-noreset(?![\w-])")
HOW = ('how to fix: `xvfb-run -a -s "-screen 0 1280x1024x24 -noreset" ...` when the command has no -s, or `-noreset` added at the end of the existing -s '
       '(`-s "-screen 0 1920x1080x24 -noreset"`); in a shell variable use an array: `PRE=(xvfb-run -a -s "-screen 0 1280x1024x24 -noreset")` and `"${PRE[@]}" cmd`')
RULE = ("rule: without -noreset Xvfb regenerates when its last client leaves and also closes a client already accepted that has not finished its connection setup, "
        "which then prints only 'Error: cannot open display: :99' (e2e run 48680630126, job 149630503456)")


def commands(text):
    """[(line, command)] of a workflow: the physical lines joined at their trailing backslash, the line number being the first of each command, comment lines left out."""
    found, pending, start = [], [], 0
    for number, raw in enumerate(text.splitlines(), 1):
        if not pending and raw.strip().startswith("#"):
            continue
        if not pending:
            start = number
        if raw.rstrip().endswith("\\"):
            pending.append(raw.rstrip()[:-1])
            continue
        pending.append(raw)
        found.append((start, " ".join(part.strip() for part in pending)))
        pending = []
    if pending:
        found.append((start, " ".join(part.strip() for part in pending)))
    return found


def keeps_its_server(command):
    """True when the `-s` of the command has -noreset in its arguments."""
    return any(NORESET.search(m.group(1) or m.group(2) or "") for m in SERVER_ARGS.finditer(command))


def xvfb_runs_without_noreset(text):
    return [(line, command) for line, command in commands(text) if XVFB_RUN.search(command) and not keeps_its_server(command)]


def xvfb_runs(text):
    return [(line, command) for line, command in commands(text) if XVFB_RUN.search(command)]


def test_every_xvfb_run_of_the_workflows_has_noreset_in_its_server_arguments():
    bad = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for line, command in xvfb_runs_without_noreset(path.read_text(encoding="utf-8")):
            bad.append("%s:%d: %s" % (path.name, line, command.strip()))
    assert not bad, "%d xvfb-run without -noreset in the arguments of -s:\n  %s\n%s\n%s" % (len(bad), "\n  ".join(bad), HOW, RULE)


def test_the_workflows_have_xvfb_runs_to_check():
    total = sum(len(xvfb_runs(p.read_text(encoding="utf-8"))) for p in WORKFLOWS.glob("*.yml"))
    assert total >= 10, "only %d xvfb-run commands found in .github/workflows: the detection is broken (e2e.yml alone has seven)" % total


@pytest.mark.parametrize("text", [
    "          xvfb-run -a python x.py\n",
    "          if [ \"$RUNNER_OS\" = Linux ]; then PRE=\"xvfb-run -a\"; else PRE=\"\"; fi\n          $PRE python x.py\n",
    "          xvfb-run -a -s \"-screen 0 1920x1080x24\" python x.py\n",
    "          xvfb-run -a \\\n            python x.py\n",
])
def test_an_xvfb_run_without_noreset_is_refused(text):
    assert xvfb_runs_without_noreset(text), "the check did not refuse: %r" % text


@pytest.mark.parametrize("text", [
    "          xvfb-run -a -s \"-screen 0 1280x1024x24 -noreset\" python x.py\n",
    "          if [ \"$RUNNER_OS\" = Linux ]; then PRE=(xvfb-run -a -s \"-screen 0 1280x1024x24 -noreset\"); else PRE=(); fi\n          \"${PRE[@]}\" python x.py\n",
    "          xvfb-run -a -s \"-screen 0 1920x1080x24 -noreset\" \\\n            python x.py\n",
    "          # xvfb-run -a is only in a comment\n          python x.py\n",
])
def test_an_xvfb_run_with_noreset_in_its_server_arguments_is_accepted(text):
    assert not xvfb_runs_without_noreset(text), "the check refused a good form: %r" % text
