"""Where the e2e stack watchdog (``tests/_stack_watchdog.py``, armed by ``tests/conftest.py``) writes its stacks."""
from __future__ import annotations

import os
from typing import Mapping

#: The folder under ``$RUNNER_TEMP`` that every e2e job uploads whatever the result ("Keep what the tests saved", ``invpw-evidence-*``).
EVIDENCE_FOLDER = "invpw-evidence"
LOG_NAME = "e2e-watchdog.log"


def default_log_path(environ: Mapping[str, str], tempdir: str) -> str:
    """The file the stacks go to.

    ``INVPW_TEST_WATCHDOG_FILE`` when it is set (the workflows of the wrapper name their own file). On a runner (``RUNNER_TEMP`` set) the evidence folder, which the gate uploads with
    the result of the leg, so that the stack of a hung test is in the artifact of the run that hung. Elsewhere ``invpw-e2e-watchdog.log`` in the temporary folder."""
    named = environ.get("INVPW_TEST_WATCHDOG_FILE")
    if named:
        return named
    runner = environ.get("RUNNER_TEMP")
    if runner:
        return os.path.join(runner, EVIDENCE_FOLDER, "watchdog", LOG_NAME)
    return os.path.join(tempdir, "invpw-e2e-watchdog.log")
