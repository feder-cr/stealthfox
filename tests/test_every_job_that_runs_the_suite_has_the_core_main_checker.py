"""Every job that runs the wrapper's test suite has the regression checker of the core's main before it (rule ci-14).

tests/test_the_regression_registry_is_checked_in_the_pr_round.py reads the path of the core's checker from INVISIBLE_CORE_MAIN_CHECKER and fails without it, so a
job that runs the whole suite must write that variable to $GITHUB_ENV in a step before it. tests.yml has the two steps (a sparse checkout of the core's main, then the
copy that exports the variable). publish.yml's gate ran the suite without them: the publish run 48475463387 of the tag v0.63.0 was red on five tests of the registry
(`INVISIBLE_CORE_MAIN_CHECKER names no file ('')`); the test had arrived after v0.62.0, so it was the first publish that ran it.

A job runs the suite when a step of it runs pytest without naming a test file of tests/ and without selecting the e2e marker: `python -m pytest -q`,
`pytest tests/ -v`, the selection of the gate. A step that runs one named file (user-install.yml, the version check of tests.yml) or only `-m e2e` is not that.
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
VARIABLE = "INVISIBLE_CORE_MAIN_CHECKER"
PYTEST = re.compile(r"(?:^|[\s;&|(])(?:-m\s+)?pytest(?=\s|$)")
FIX = ("Fix: copy the two steps 'The core's main (the regression checker)' and 'The regression checker of the core's main (a core main without it is red)' "
       "of tests.yml before the step that runs the suite")


def _commands(run):
    """The lines of a `run` as the shell reads them: continuations joined, comments and the installation of pytest left out."""
    joined = re.sub(r"\\\r?\n", " ", run)
    return [l.strip() for l in joined.splitlines() if l.strip() and not l.strip().startswith("#") and "pip install" not in l]


def runs_the_suite(run):
    for line in _commands(run):
        if PYTEST.search(line) and not re.search(r"tests/test_\w+\.py", line) and not re.search(r"-m\s+['\"]?e2e", line):
            return True
    return False


def sets_the_checker(run):
    return VARIABLE + "=" in run and "GITHUB_ENV" in run


def parse(text):
    """{job: [step]} of a workflow, read as text (no YAML library is a dependency of the tests): jobs at two spaces under `jobs:`, steps as `      - ` items
    with their name and their `run`, inline or as a block of lines indented deeper than its key."""
    jobs, job, step = {}, None, None
    in_jobs = False
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if re.match(r"^\S", line):
            in_jobs = line.startswith("jobs:")
            job = None
            continue
        if not in_jobs:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            job = jobs.setdefault(m.group(1), [])
            step = None
            continue
        if job is None:
            continue
        if re.match(r"^      - ", line):
            step = {"name": "", "run": ""}
            job.append(step)
            line = "        " + line[8:]
        if step is None:
            continue
        m = re.match(r"^        (name|run):\s*(.*)$", line)
        if not m:
            continue
        key, value = m.groups()
        if key == "name":
            step["name"] = value.strip()
        elif value.strip() in ("|", ">", "|-", ">-"):
            block = []
            while i < len(lines) and (not lines[i].strip() or re.match(r"^          ", lines[i])):
                block.append(lines[i])
                i += 1
            step["run"] = "\n".join(block)
        else:
            step["run"] = value
    return jobs


def jobs_without_the_checker(jobs):
    """(missing, runs): (job, step) of every step that runs the suite with no earlier step of its job that sets the checker, and of every step that runs it."""
    missing, runs = [], []
    for job, steps in jobs.items():
        armed = False
        for step in steps:
            label = step["name"] or (step["run"].strip().splitlines() or [""])[0]
            if runs_the_suite(step["run"]):
                runs.append((job, label))
                if not armed:
                    missing.append((job, label))
            armed = armed or sets_the_checker(step["run"])
    return missing, runs


def _load(path):
    return parse(path.read_text(encoding="utf-8"))


def test_every_job_that_runs_the_suite_sets_the_core_main_checker_before_it():
    lacking = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for job, step in jobs_without_the_checker(_load(path))[0]:
            lacking.append("%s, job %s, step '%s'" % (path.name, job, step))
    assert not lacking, "these jobs run the suite without %s set by an earlier step (the registry tests fail without it): %s. %s" % (VARIABLE, "; ".join(lacking), FIX)


def test_the_detection_finds_the_suite_of_the_publish_gate_and_of_the_tests_workflow():
    publish = jobs_without_the_checker(_load(WORKFLOWS / "publish.yml"))[1]
    assert ("gate", "the suite") in publish, "the suite step of the gate of publish.yml is not found by the detection: %r" % publish
    tests = jobs_without_the_checker(_load(WORKFLOWS / "tests.yml"))[1]
    assert tests, "no step of tests.yml is found to run the suite: the detection is broken"


@pytest.mark.parametrize("run, expected", [
    ("python -m pytest -q", True),
    ("pytest tests/ -v --tb=short -rs | tee tests-report.txt", True),
    ("python -m pytest \"${ARGS[@]}\" -o addopts='' -q", True),
    ("python -m pytest -q tests/test_version_is_not_taken.py", False),
    ("xvfb-run -a python -m pytest $FILES -m e2e -o addopts='' -q", False),
    ("pip install pytest", False),
    ("# python -m pytest -q\necho hi", False),
])
def test_the_detection_is_neither_missing_a_suite_nor_flagging_a_step_that_is_not_one(run, expected):
    assert runs_the_suite(run) is expected


def test_a_job_that_runs_the_suite_before_the_checker_is_found():
    text = "\n".join([
        "jobs:",
        "  gate:",
        "    steps:",
        "      - name: suite",
        "        run: python -m pytest -q",
        "      - name: checker",
        "        run: |",
        '          echo "%s=x" >> "$GITHUB_ENV"' % VARIABLE,
        "  ok:",
        "    steps:",
        "      - name: checker",
        "        run: |",
        '          echo "%s=x" >> "$GITHUB_ENV"' % VARIABLE,
        "      - name: suite",
        "        run: |",
        "          python -m pytest -q",
        "",
    ])
    assert jobs_without_the_checker(parse(text))[0] == [("gate", "suite")]
