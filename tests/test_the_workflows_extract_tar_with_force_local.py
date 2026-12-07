"""Every `tar` that extracts in a workflow says `--force-local`.

GNU tar reads an archive or directory argument with a colon before its first slash as `host:path`, a remote archive. On a Windows runner the
temporary folder is `D:\\a\\_temp`, so `tar -x -C "$RUNNER_TEMP/..."` asked host "D" and failed with "Cannot open" (wrapper #645's round, the unit
job of Windows: main's fragments of ci/required-suites.d never reached the judge). `--force-local` makes a colon part of the file name.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def tar_extractions():
    """(workflow, line number, line) of every tar command that extracts (-x, x as its first option word, or --extract)."""
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            for m in re.finditer(r"(?:^|[|;&\s])tar\s+([^|;&]*)", code):
                args = m.group(1)
                if re.search(r"(?:^|\s)-[a-zA-Z]*x|--extract|(?:^|\s)x[a-zA-Z]*(?:\s|$)", args):
                    yield wf.name, n, line.strip()


def test_every_tar_that_extracts_in_a_workflow_says_force_local():
    found = list(tar_extractions())
    assert found, "no tar extraction found: the scan reads nothing (tests.yml extracts main's fragments with tar)"
    missing = ["%s:%d: %s" % f for f in found if "--force-local" not in f[2]]
    assert not missing, "a tar that extracts without --force-local reads D:\\... as a remote host on Windows:\n" + "\n".join(missing)
