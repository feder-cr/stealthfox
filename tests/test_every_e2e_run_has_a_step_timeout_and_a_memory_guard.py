"""Every step of a workflow that runs `scripts/run_e2e.py` has its own timeout under the one of its job, and runs it through `scripts/e2e_memory_guard.py`.

Run 48707505879, job 149722355039 (`e2e (windows, part 2)`): the job went past its 40 minutes. The step `Run this part of the e2e` was still `in_progress`
when the job ended, its log never existed, and the steps with `if: always()` (the watchdog file, the junit, the upload of `invpw-evidence`) never started: no
evidence of what the run was doing, or of the memory of the machine.

* A step with a `timeout-minutes` under the one of the job ends first, so the steps with `if: always()` still run and leave the evidence of a part that is stuck.
* A command that runs `scripts/run_e2e.py` goes through `scripts/e2e_memory_guard.py --log PATH -- ...`: a machine that has no memory left is then a red with the
  list of its processes in PATH, and not a part that stops answering.

The workflows are read as text, by indentation (no YAML library is a dependency of the tests). A command is a line of a `run:` with its continuations joined (`\\` at
the end of a line), comments left out. The test does not import the guard: it reads only the workflows, so that it fails by its assertions on a tree that has no guard.
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
RUN_E2E = re.compile(r"(?<![\w./-])scripts/run_e2e\.py(?![\w-])")
#: the guard, then `--log VALUE` before the first ` -- `, then ` -- ` and the run after it
GUARDED = re.compile(r"(?<![\w./-])scripts/e2e_memory_guard\.py\s(?:(?!\s--\s).)*?--log\s+\S+(?:(?!\s--\s).)*\s--\s.*(?<![\w./-])scripts/run_e2e\.py(?![\w-])")
HOW = ("how to fix: give the step `timeout-minutes: N` with N under the `timeout-minutes` of its job (30 in a job of 40), and write the command as "
       '`python scripts/e2e_memory_guard.py --log "$RUNNER_TEMP/invpw-evidence/memory-guard.log" -- <the old command>` (the log in a folder that a step with `if: always()` uploads)')
RULE = ("rule: a step that has no timeout of its own is still in_progress when its job is cancelled and leaves no log and no evidence, and a machine with no memory must end "
        "red with the proof (e2e run 48707505879, job 149722355039)")


def commands(lines):
    """[(index in `lines`, command)]: the lines joined at their trailing backslash, comment lines left out."""
    found, pending, start = [], [], 0
    for number, raw in enumerate(lines):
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


def indent_of(line):
    return len(line) - len(line.lstrip(" "))


def steps(text):
    """[{job, job_timeout, start, timeout, run}] of every step of every job: `start` is the 1-based line of the step, `timeout` and `job_timeout` are ints or None,
    `run` is the list of lines of its `run:` (an empty list when it has none)."""
    lines = text.splitlines()
    found = []
    ranges = []  # (job, job_timeout, first line, last line) of the steps of each job
    starts = [n for n, line in enumerate(lines) if re.match(r"^jobs:\s*$", line)]
    if not starts:
        return found
    headers = [n for n in range(starts[0] + 1, len(lines)) if re.match(r"^  [\w-]+:\s*$", lines[n])]
    for k, head in enumerate(headers):
        end = headers[k + 1] if k + 1 < len(headers) else len(lines)
        body = lines[head + 1:end]
        timeout = None
        for line in body:
            match = re.match(r"^    timeout-minutes:\s*(\d+)\s*(#.*)?$", line)
            if match:
                timeout = int(match.group(1))
        steps_at = next((head + 1 + n for n, line in enumerate(body) if re.match(r"^    steps:\s*$", line)), None)
        if steps_at is None:
            continue
        ranges.append((lines[head].strip().rstrip(":"), timeout, steps_at + 1, end))
    for job, job_timeout, first, last in ranges:
        item_lines = [n for n in range(first, last) if re.match(r"^\s*- ", lines[n])]
        if not item_lines:
            continue
        item_indent = indent_of(lines[item_lines[0]])
        item_lines = [n for n in item_lines if indent_of(lines[n]) == item_indent]
        for k, begin in enumerate(item_lines):
            stop = item_lines[k + 1] if k + 1 < len(item_lines) else last
            block = list(lines[begin:stop])
            block[0] = block[0][:item_indent] + "  " + block[0][item_indent + 2:]  # `- name:` lines up with the other keys of the step
            key_indent = item_indent + 2
            timeout, run = None, []
            for n, line in enumerate(block):
                if indent_of(line) != key_indent:
                    continue
                match = re.match(r"^\s*timeout-minutes:\s*(\d+)\s*(#.*)?$", line)
                if match:
                    timeout = int(match.group(1))
                match = re.match(r"^\s*run:\s*(.*)$", line)
                if match:
                    value = match.group(1)
                    if value[:1] in ("|", ">"):
                        for follow in block[n + 1:]:
                            if follow.strip() and indent_of(follow) <= key_indent:
                                break
                            run.append(follow)
                    else:
                        run = [value]
            found.append({"job": job, "job_timeout": job_timeout, "start": begin + 1, "timeout": timeout, "run": run})
    return found


def steps_to_check(text):
    """The steps that have a command with `scripts/run_e2e.py`."""
    return [step for step in steps(text) if any(RUN_E2E.search(command) for _, command in commands(step["run"]))]


def violations(text, name="workflow.yml"):
    """What is wrong in the steps that run `scripts/run_e2e.py`: a line per fault, with the file and the line of the step."""
    bad = []
    for step in steps_to_check(text):
        where = "%s:%d (job %s)" % (name, step["start"], step["job"])
        if step["timeout"] is None:
            bad.append("%s: the step has no timeout-minutes of its own" % where)
        elif step["job_timeout"] is None:
            bad.append("%s: the job has no timeout-minutes to compare the step's %d with" % (where, step["timeout"]))
        elif step["timeout"] >= step["job_timeout"]:
            bad.append("%s: the step's timeout-minutes %d is not under the job's %d" % (where, step["timeout"], step["job_timeout"]))
        for _, command in commands(step["run"]):
            if RUN_E2E.search(command) and not GUARDED.search(command):
                bad.append("%s: `%s` does not go through scripts/e2e_memory_guard.py with --log and `--`" % (where, command.strip()))
    return bad


def test_every_step_that_runs_the_e2e_has_a_timeout_under_its_job_and_the_memory_guard():
    bad = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        bad += violations(path.read_text(encoding="utf-8"), path.name)
    assert not bad, "%d fault(s) in the steps that run scripts/run_e2e.py:\n  %s\n%s\n%s" % (len(bad), "\n  ".join(bad), HOW, RULE)


def test_the_workflows_have_steps_that_run_the_e2e_to_check():
    total = sum(len(steps_to_check(p.read_text(encoding="utf-8"))) for p in WORKFLOWS.glob("*.yml"))
    assert total >= 3, "only %d steps that run scripts/run_e2e.py found in .github/workflows: the detection is broken (the Linux and the Windows parts of e2e.yml and the loop of e2e-hunt.yml)" % total


GOOD_STEP = '''
jobs:
  one:
    timeout-minutes: 40
    steps:
      - name: other
        run: echo hi
      - name: Run it
        timeout-minutes: 30
        run: |
          mapfile -t ARGS < <(cat args.txt)
          python scripts/e2e_memory_guard.py --log "$RUNNER_TEMP/invpw-evidence/memory-guard.log" -- python -u scripts/run_e2e.py "$FF" "${ARGS[@]}"
'''


@pytest.mark.parametrize("text", [
    GOOD_STEP,
    GOOD_STEP.replace("-- python -u", "-- xvfb-run -a -s \"-screen 0 1280x1024x24 -noreset\" python -u"),
    GOOD_STEP.replace("--log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\" --", "\\\n            --log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\" \\\n            --"),
    GOOD_STEP.replace("--log", "--every 5 --floor-mb 2048 --log"),
    GOOD_STEP.replace("        timeout-minutes: 30\n", "        timeout-minutes: 30 # under the job\n"),
    # a loop with the guard inside, and the run redirected
    '''
jobs:
  hunt:
    timeout-minutes: 300
    steps:
      - name: Loop
        timeout-minutes: 290
        run: |
          for n in 1 2; do
            python scripts/e2e_memory_guard.py --log "evidence/runs/memory-guard_$n.log" -- "${PRE[@]}" python -u scripts/run_e2e.py "$FF" > "$log" 2>&1
          done
''',
    # a comment and a step that does not run the e2e are not checked
    '''
jobs:
  one:
    timeout-minutes: 40
    steps:
      - name: other
        run: |
          # python scripts/run_e2e.py "$FF"
          echo scripts/run_e2e_helper.py
      - name: the item is a run
        run: python scripts/ci_verdict.py args
''',
])
def test_a_step_with_a_timeout_under_its_job_and_the_guard_is_accepted(text):
    assert not violations(text), "the check refused a good form: %r -> %s" % (text, violations(text))


@pytest.mark.parametrize("text, fault", [
    (GOOD_STEP.replace("        timeout-minutes: 30\n", ""), "no timeout-minutes of its own"),
    (GOOD_STEP.replace("timeout-minutes: 30", "timeout-minutes: 40"), "not under the job's 40"),
    (GOOD_STEP.replace("timeout-minutes: 30", "timeout-minutes: 45"), "not under the job's 40"),
    (GOOD_STEP.replace("python scripts/e2e_memory_guard.py --log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\" -- ", ""), "does not go through"),
    (GOOD_STEP.replace(" --log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\"", ""), "does not go through"),
    (GOOD_STEP.replace(" --log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\" --", " --log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\""), "does not go through"),
    (GOOD_STEP.replace("python scripts/e2e_memory_guard.py --log \"$RUNNER_TEMP/invpw-evidence/memory-guard.log\" -- python -u scripts/run_e2e.py \"$FF\"",
                       "python -u scripts/run_e2e.py \"$FF\" # scripts/e2e_memory_guard.py --log x -- "), "does not go through"),
    (GOOD_STEP.replace("    timeout-minutes: 40\n", ""), "the job has no timeout-minutes"),
    # the step is in a second job, whose timeout is the one that counts
    (GOOD_STEP + "  two:\n    timeout-minutes: 20\n    steps:\n      - name: Run it\n        timeout-minutes: 30\n        run: python scripts/e2e_memory_guard.py --log a -- python scripts/run_e2e.py x\n",
     "not under the job's 20"),
    # an inline run
    ("jobs:\n  one:\n    timeout-minutes: 40\n    steps:\n      - run: python scripts/run_e2e.py x\n", "no timeout-minutes of its own"),
])
def test_a_step_without_a_timeout_under_its_job_or_without_the_guard_is_refused(text, fault):
    found = violations(text)
    assert any(fault in line for line in found), "the check did not refuse (%r): %r -> %s" % (fault, text, found)
