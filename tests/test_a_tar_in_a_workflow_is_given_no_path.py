"""A `tar` that extracts in a workflow is given no path: it reads the archive from stdin and writes where the shell has gone (`cd`).

On a Windows runner the temporary folder is `D:\\a\\_temp`. `tar -x -C "$RUNNER_TEMP/..."` could not open that directory ("Cannot open: No such file or
directory"): first plain (wrapper #645's round), then with `--force-local` too, which only governs the archive's name (wrapper #646's round). The unit job
of Windows never gave main's fragments of ci/required-suites.d to the judge, and every pull request's Windows unit job was red. Bash's `cd` takes the
Windows path, and a tar that is given no path has none to misread.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: the options of tar that name a path (a directory to go to, an archive file)
PATH_OPTIONS = re.compile(r"(?:^|\s)(?:-[a-zA-Z]*[Cf][a-zA-Z]*|--directory|--file)(?:[\s=]|$)")


def tar_extractions():
    """(workflow, line number, the tar's arguments, line) of every tar command that extracts (-x, x as its first option word, or --extract)."""
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            for m in re.finditer(r"(?:^|[|;&(\s])tar\s+([^|;&)]*)", code):
                args = m.group(1)
                if re.search(r"(?:^|\s)-[a-zA-Z]*x|--extract|(?:^|\s)x[a-zA-Z]*(?:\s|$)", args):
                    yield wf.name, n, args.strip(), line.strip()


def test_a_tar_that_extracts_in_a_workflow_is_given_no_path():
    found = list(tar_extractions())
    assert found, "no tar extraction found: the scan reads nothing (tests.yml extracts main's fragments with tar)"
    with_a_path = ["%s:%d: %s" % (wf, n, line) for wf, n, args, line in found if PATH_OPTIONS.search(args)]
    assert not with_a_path, ("a tar that extracts is given a path (-C or -f): on Windows D:\\a\\_temp cannot be opened by tar; cd into the folder and "
                             "extract from stdin:\n" + "\n".join(with_a_path))
