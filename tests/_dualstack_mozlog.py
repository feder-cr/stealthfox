"""The Firefox log (``MOZ_LOG``) of the few runs of the dual-stack matrix that a diagnosis reads. Diagnosis only: a run with no log file is never red, and nothing here judges.

Why these runs: two hypotheses of the report of run 48691380194 are open and the verdict cannot tell them apart, because it sees what the page reads and not what the browser did with the names.

* A/B, the HTTPS record behind SOCKS5 (``proxy-socks5-both-v4``): whether the browser asks for the HTTPS record at all when the proxy resolves the name (A) or asks and does not use the answer (B);
  ``nsHostResolver`` and ``TRR`` show the questions and ``nsHttp`` shows what the channel did with them.
* The race of the first visit to the HTTP/3 hint site (``direct-cli46``, ``remote-cli46`` and the retail reference they share, ``cli46/standard``): what the connection manager had when the first request was made
  (``nsHttp``), and when the answers of the resolver arrived (``nsHostResolver``).

The log reaches the browser through the environment: the core keeps ``MOZ_LOG`` and ``MOZ_LOG_FILE`` out of the variables it removes (``invisible_core.environment.MOZ_DIAGNOSTICS``, kept by
``_engine_env.without_the_hosts``, called by ``launch.build_launch_env``), and the retail session starts the browser with the environment of its process. Firefox writes one file for each of its processes
(``%PID`` in the name of ``MOZ_LOG_FILE``); each is compressed with gzip when the run ends. No ``rotate``: the lines from the start are the point.
"""
from __future__ import annotations

import gzip
import shutil
from pathlib import Path
from typing import Dict, FrozenSet, List

#: The modules of the log and its two options (``sync``: written as they happen, ``timestamp``: a time on each line).
MOZ_LOG = "timestamp,sync,nsHttp:5,nsHostResolver:5,TRR:5"
#: The runs that are logged, by the name of the run (``ours-<cell>``, ``retail-<reference>`` with ``/`` as ``_``), and why (see the docstring of the module).
SELECTED_RUNS: FrozenSet[str] = frozenset({
    "ours-proxy-socks5-both-v4",
    "ours-direct-cli46",
    "ours-remote-cli46",
    "retail-cli46_standard",
})
LOG_PREFIX = "mozlog-"
LOG_SUFFIX = ".moz.log"
NO_FILE = "no file"


def selected(run_id: str) -> bool:
    return run_id in SELECTED_RUNS


def file_stem(run_id: str) -> str:
    """The name of the files of a run: the side and the cell or reference are in ``run_id``; the process id (``%PID``) is put in by the browser."""
    return LOG_PREFIX + run_id + "."


def environment(run_id: str, folder: Path) -> Dict[str, str]:
    """The variables that give a run its log: nothing for a run that is not selected."""
    if not selected(run_id):
        return {}
    return {"MOZ_LOG": MOZ_LOG, "MOZ_LOG_FILE": str(Path(folder) / (file_stem(run_id) + "%PID" + LOG_SUFFIX))}


def compress(run_id: str, folder: Path) -> List[Path]:
    """Each file the browser wrote for ``run_id`` in ``folder`` compressed to ``<file>.gz`` (the original removed); the compressed files, sorted. An empty list is a run with no file."""
    out: List[Path] = []
    for path in sorted(Path(folder).glob(file_stem(run_id) + "*")):
        if path.suffix == ".gz" or not path.is_file():
            continue
        target = path.with_name(path.name + ".gz")
        with open(path, "rb") as source, gzip.open(target, "wb") as sink:
            shutil.copyfileobj(source, sink)
        path.unlink()
        out.append(target)
    return out
