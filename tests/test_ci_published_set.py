"""The control side of every A/B oracle is the PUBLISHED SET, as a user installs it (scripts/ci_published_set.py, ci/py-lock/published.txt).

Engine candidate 5 (run 46208549074) had every A/B red on a BROKEN CONTROL: the published engine (labelled firefox-68 in the logs, a tag written in the harness, when
firefox-70 was the last published) was launched by the CANDIDATE'S core, which no longer declares `zoom.stealth.screen.popup_position`, and an engine refuses a launch
whose declarations its core does not emit (rule 7). The pairing the oracle held the candidate to was one no user ever has. A control is the set a user gets:

  * the last `invisible-playwright` on the index, the `invisible-core` it pins exactly, and the engine that core's seal pins, in a venv of their own;
  * nothing is chosen by hand: no tag, no version, no commit is written in a harness file or a workflow;
  * installed by hash (ci-03), from the wheelhouse of the run, offline; the lock is one file that .github/workflows/published-set.yml keeps equal to the index;
  * the candidate's side is what it was: core_ref, wrapper_ref and the candidate engine.

Without a browser: the first test below is the defect itself on a fake engine that refuses as rule 7 does, with two fake cores (the candidate's lacks a declaration the
published engine requires) and the harness's real command line; it is red on the harness that launched the control with the candidate's core. The others hold the lock
(known-bad inputs first), the resolver on synthetic index documents, the install commands, and that no tag is written in a harness file.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import ci_ab_host as host  # noqa: E402
import ci_ab_network as net  # noqa: E402
import ci_ab_oracle as ab  # noqa: E402
import ci_crash_evidence as crash  # noqa: E402
import ci_host_gate as gate  # noqa: E402
import ci_published_set as ps  # noqa: E402

pytestmark = pytest.mark.unit

#: The variable that names the python of the published set's venv. Spelled here, so that the defect test below runs on a harness that has no notion of it.
PUBLISHED_PYTHON_ENV = "INVPW_PUBLISHED_PYTHON"
REQUIRED = "zoom.stealth.screen.popup_position"
RULE_7 = "stealth: %s is not declared" % REQUIRED


# -
# The defect: the control launched by the candidate's core

#: What `ci_host_gate.py dump` is for this test: the engine at argv[2] says what it requires its core to declare (`requires.txt` beside it) and refuses, as the engine's
#: declaration gate does, when the core it is launched by (the `invisible_core` this python imports) does not declare it; else it writes the visit the page would.
FAKE_DUMP = '''\
import json, os, sys
from pathlib import Path
import invisible_core

binary = Path(sys.argv[2])
out = Path(sys.argv[sys.argv.index("--out") + 1])
required = binary.with_name("requires.txt").read_text(encoding="utf-8").split()
missing = [name for name in required if name not in invisible_core.DECLARED]
if missing:
    print("stealth: %s is not declared by the core %s (rule 7)" % (missing[0], invisible_core.NAME), file=sys.stderr)
    sys.exit(1)
out.mkdir(parents=True, exist_ok=True)
visits = [a.split(":") for i, a in enumerate(sys.argv) if i and sys.argv[i - 1] == "--visit"]
for seed, dpr in visits:
    items = json.loads(ITEMS)
    (out / ("leg_dpr%s_seed%s.json" % (dpr, seed))).write_text(json.dumps({"leg": "leg", "dpr": float(dpr), "seed": int(seed), "result": {"format": FORMAT, "items": items}}), encoding="utf-8")
where = os.environ.get(CRASH_DIR_ENV)
if where:
    Path(where).mkdir(parents=True, exist_ok=True)
    (Path(where) / "exits.json").write_text(json.dumps({"format": CRASH_FORMAT, "launches": [{"n": 1, "label": {"seed": 0, "dpr": 1.0, "launch": "visit"}, "pid": 1, "returncode": 0}]}), encoding="utf-8")
'''

FAKE_CORE = '''\
NAME = %(name)r
DECLARED = %(declared)r
'''
FAKE_SEAL = '''\
class _Seal:
    tag = %(tag)r
    is_local = False

    def describe(self):
        return "the seal of the fake core %(name)s: " + self.tag


def active_seal():
    return _Seal()
'''
FAKE_DOWNLOAD = '''\
import os
from pathlib import Path

ENGINE_DIR_ENV = "INVISIBLE_PLAYWRIGHT_ENGINE_DIR"


def ensure_binary(*args, **kwargs):
    folder = Path(os.environ[ENGINE_DIR_ENV]) / %(tag)r
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "firefox").write_text("the published engine", encoding="utf-8")
    (folder / "requires.txt").write_text(%(requires)r, encoding="utf-8")
    return folder / "firefox"
'''


def write_core(site: Path, name: str, declared: list, tag: str = "firefox-70", requires: str = "") -> None:
    package = site / "invisible_core"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(FAKE_CORE % {"name": name, "declared": declared}, encoding="utf-8")
    (package / "seal.py").write_text(FAKE_SEAL % {"name": name, "tag": tag}, encoding="utf-8")
    (package / "download.py").write_text(FAKE_DOWNLOAD % {"tag": tag, "requires": requires}, encoding="utf-8")


def make_venv(folder: Path, core_name: str, declared: list, requires: str) -> Path:
    """A real venv (no pip: it installs nothing) whose site-packages holds a fake `invisible_core` that declares `declared`: the published set's venv."""
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(folder)], check=True, capture_output=True)
    python = ps.venv_python(folder)
    purelib = subprocess.run([str(python), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"], check=True, capture_output=True, text=True).stdout.strip()
    write_core(Path(purelib), core_name, declared, requires=requires)
    return python


class _GateWithAFakeDump:
    """The host gate module, but `ci_host_gate.py dump` is the fake dump script: the command line the harness builds is the real one."""

    def __init__(self, script: Path):
        self.__file__ = str(script)

    def __getattr__(self, name):
        return getattr(gate, name)


def _items(seed: int) -> dict:
    return {"surface": {"navigator": {"hardwareConcurrency": 8 + seed % 3, "language": "en-US"}, "screen": {"width": 1920, "height": 1080}},
            "text": {"fonts": ["Arial", "Segoe UI"]}, "blend": {"data": "AAEC", "enc": "png", "w": 1, "h": 1}}


def test_the_control_is_launched_by_the_core_it_was_built_for_never_by_the_candidates(tmp_path, monkeypatch, capfd):
    """Candidate core: declares only `a`. Candidate engine: needs only `a`. Published core (in the set's venv): declares `a` and the popup position the published engine
    needs. The job's python imports the candidate core (as the gate's python does); the published engine run by it is refused as rule 7. A harness that launches the control
    with the job's python (and the job's PYTHONPATH, seal and pin switches) is red here with that refusal; one that launches it in the set's venv is green."""
    candidate_site = tmp_path / "candidate-site"
    write_core(candidate_site, "candidate-core", ["a"])
    published_python = make_venv(tmp_path / "set-venv", "published-core", ["a", REQUIRED], requires="a %s" % REQUIRED)
    script = tmp_path / "fake_dump.py"
    script.write_text("ITEMS = %r\nFORMAT = %r\nCRASH_DIR_ENV = %r\nCRASH_FORMAT = %r\n" % (json.dumps(_items(11)), gate.FORMAT, crash.CRASH_DIR_ENV, crash.FORMAT) + FAKE_DUMP, encoding="utf-8")
    candidate = tmp_path / "candidate-engine" / "firefox"
    candidate.parent.mkdir()
    candidate.write_text("the candidate", encoding="utf-8")
    (candidate.parent / "requires.txt").write_text("a", encoding="utf-8")

    monkeypatch.setattr(ab, "gate", _GateWithAFakeDump(script))
    monkeypatch.setattr(ab, "MIN_LEAVES", {1.0: 6})
    monkeypatch.setenv("PYTHONPATH", str(candidate_site))  # the job's python imports the candidate's core, as the gate's does
    monkeypatch.setenv(PUBLISHED_PYTHON_ENV, str(published_python))
    monkeypatch.setenv("INVISIBLE_CORE_PIN", "allow")

    # What the OLD harness fetched the control with, in this process: the candidate's core downloads the published engine under the published seal. The new harness asks the set.
    in_process = []
    import invisible_core.download as download
    import invisible_core.seal as seal_module

    def old_fetch(*args, **kwargs):
        in_process.append("download")
        return [str(tmp_path / "seal-source")]

    def old_download_file(url, dst, *a, **k):
        in_process.append("download")
        Path(dst).write_text("{}", encoding="utf-8")

    def old_ensure(*a, **k):
        in_process.append("download")
        folder = Path(os.environ[download.ENGINE_DIR_ENV]) / "firefox-70"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "firefox").write_text("the published engine", encoding="utf-8")
        (folder / "requires.txt").write_text("a %s" % REQUIRED, encoding="utf-8")
        return folder / "firefox"

    monkeypatch.setattr(download, "release_asset_urls", old_fetch)
    monkeypatch.setattr(download, "_download_file", old_download_file)
    monkeypatch.setattr(download, "ensure_binary", old_ensure)
    monkeypatch.setattr(seal_module, "load_seal", lambda path: types.SimpleNamespace(tag="firefox-70", is_local=False, describe=lambda: "the published seal"))

    out = tmp_path / "out"
    rc = ab.run(str(candidate), tmp_path / "candidate.seal.json", "linux-x86_64", out, "firefox-70", visits=[(1.0, 11)])
    seen = capfd.readouterr()
    said = seen.out + seen.err
    assert RULE_7 not in said, ("the published engine was launched by the candidate's core and refused it (BROKEN CONTROL, engine candidate 5): the control is the published set, "
                                "launched in its own venv:\n" + said[-1500:])
    assert rc == 0 and json.loads((out / "diff.json").read_text(encoding="utf-8"))["verdict"] == "green", said[-1500:]
    assert not in_process, "the control's engine is fetched by the published set's own core, never in this process by the candidate's: %s" % in_process
    assert (out / "dump-70.json").is_file() and (out / "dump-candidate.json").is_file()


# -
# The seams of the three oracles: the control side runs in the set's python, with nothing of the candidate's job

JOB_ENV = {"PYTHONPATH": "/candidate/site", "VIRTUAL_ENV": "/candidate/venv", "INVISIBLE_SEAL_FILE": "/candidate/gate.seal.json", "INVISIBLE_CORE_PIN": "allow",
           "INVISIBLE_CORE_AUTOFIX": "off", "PYTHONHOME": "/candidate/home", "MOZ_LOG": "sync", "STEALTHFOX_GEOIP_MMDB": "/lab/geoip.mmdb"}


class _Done:
    returncode = 0


@pytest.fixture
def job(monkeypatch):
    for name in ps.SET_LEAKS:
        monkeypatch.delenv(name, raising=False)
    for name, value in JOB_ENV.items():
        monkeypatch.setenv(name, value)


def _recorded(monkeypatch, module):
    calls = []
    monkeypatch.setattr(module.subprocess, "run", lambda cmd, env=None, timeout=None, **k: calls.append((cmd, env)) or _Done())
    return calls


def _own_cache(monkeypatch):
    monkeypatch.setattr(ab, "own_cache_env", lambda env, folder, platform=None: dict(env))


def _check_set_side(cmd, env, python, seal):
    assert cmd[0] == python, "the control runs in the venv of the published set, not in the python of the job"
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "MOZ_LOG"):
        assert name not in env, "%s of the candidate's job reaches the published set's process and can make it import another core" % name
    assert env["INVISIBLE_CORE_AUTOFIX"] == "off" and "INVISIBLE_CORE_PIN" not in env, "the pin of the set's wrapper on its core stays checked, as on a user's machine"
    assert env.get("INVISIBLE_SEAL_FILE") == seal and env["STEALTHFOX_GEOIP_MMDB"] == "/lab/geoip.mmdb", "the lab's files still reach it"


def test_the_page_oracle_runs_the_control_dump_in_the_set_s_python(tmp_path, monkeypatch, job):
    calls = _recorded(monkeypatch, ab)
    _own_cache(monkeypatch)
    assert ab.run_dump("pub", None, "linux-x86_64", tmp_path / "o", [(1.0, 11)], python="/set/bin/python") == 0
    _check_set_side(*calls[0], "/set/bin/python", None)
    assert calls[0][0][1] == str(Path(gate.__file__))
    assert ab.run_dump("cand", tmp_path / "s.json", "linux-x86_64", tmp_path / "o", [(1.0, 11)]) == 0
    cmd, env = calls[1]
    assert cmd[0] == sys.executable and env["INVISIBLE_SEAL_FILE"] == str(tmp_path / "s.json") and env["PYTHONPATH"] == "/candidate/site", "the candidate's side is as it was"
    assert env["INVISIBLE_CORE_PIN"] == "allow" and env["INVISIBLE_CORE_AUTOFIX"] == "off"


def test_the_host_oracle_runs_the_control_in_the_set_s_python(tmp_path, monkeypatch, job):
    calls = _recorded(monkeypatch, host)
    _own_cache(monkeypatch)
    monkeypatch.setattr(host.oracle, "own_cache_env", lambda env, folder, platform=None: dict(env))
    assert host.run_subprocess("pub", None, "linux-x86_64", tmp_path / "f.json", "firefox-70", [11], python="/set/bin/python") == 0
    _check_set_side(*calls[0], "/set/bin/python", None)
    assert host.run_subprocess("cand", tmp_path / "s.json", "linux-x86_64", tmp_path / "f.json", "candidate", [11]) == 0
    assert calls[1][0][0] == sys.executable and calls[1][1]["PYTHONPATH"] == "/candidate/site"


def test_the_network_oracle_runs_the_control_in_the_set_s_python(tmp_path, monkeypatch, job):
    calls = _recorded(monkeypatch, net)
    monkeypatch.setattr(ab, "own_cache_env", lambda env, folder, platform=None: dict(env))
    assert net.run_engine("pub", None, "firefox-70", (11,), tmp_path / "t.json", python="/set/bin/python") == 0
    _check_set_side(*calls[0], "/set/bin/python", None)
    assert net.run_engine("cand", str(tmp_path / "s.json"), "candidate", (11,), tmp_path / "t.json") == 0
    assert calls[1][0][0] == sys.executable and calls[1][1]["INVISIBLE_CORE_PIN"] == "allow"


def test_the_published_engine_of_each_oracle_comes_from_the_set_and_its_python_goes_with_it(tmp_path, monkeypatch):
    package = tmp_path / "engines" / "firefox-70"
    package.mkdir(parents=True)
    (package / "firefox").write_bytes(b"the published engine")
    monkeypatch.setattr(ab, "fetch_published", lambda tag, work: (str(package / "firefox"), None, "/set/bin/python"))
    monkeypatch.setattr(host, "stage_dir", lambda base=None: tmp_path / "stage" / "firefox")
    seen = {}
    monkeypatch.setattr(host, "run_subprocess", lambda exe, seal, leg, out, label, seeds, crash_with=None, python=None: seen.setdefault(label, python) and 1)
    host.ab(None, None, "linux-x86_64", tmp_path / "h", "firefox-70", [11])
    assert seen == {"firefox-70": "/set/bin/python", "firefox-70 again": "/set/bin/python"}, "both runs of the A/A"
    args = types.SimpleNamespace(published_binary=None, published_seal=None, engine_tag="firefox-70")
    assert net.published_engine(args, tmp_path) == (str(package / "firefox"), None, "/set/bin/python")
    given = types.SimpleNamespace(published_binary="/given/firefox", published_seal=None, engine_tag="firefox-70")
    assert net.published_engine(given, tmp_path) == ("/given/firefox", None, None), "a binary the caller gives (a pull request's A/A) runs as this process does"


def test_the_variable_is_the_one_the_harness_reads():
    assert ab.PUBLISHED_PYTHON_ENV == PUBLISHED_PYTHON_ENV


def test_a_candidate_with_no_published_set_is_refused_never_held_to_its_own_core(tmp_path, monkeypatch):
    monkeypatch.delenv(ab.PUBLISHED_PYTHON_ENV, raising=False)
    with pytest.raises(RuntimeError) as e:
        ab.fetch_published("firefox-70", tmp_path)
    assert ab.PUBLISHED_PYTHON_ENV in str(e.value) and "ci_published_set.py install" in str(e.value) and "never the core and the wrapper of the candidate" in str(e.value)
    monkeypatch.setenv(ab.PUBLISHED_PYTHON_ENV, str(tmp_path / "no-python"))
    with pytest.raises(RuntimeError):
        ab.fetch_published(None, tmp_path)


def test_a_label_that_is_not_the_engine_of_the_set_is_refused(tmp_path, monkeypatch):
    python = make_venv(tmp_path / "set-venv", "published-core", ["a"], requires="a")
    monkeypatch.setenv(ab.PUBLISHED_PYTHON_ENV, str(python))
    binary, seal, set_python = ab.fetch_published("firefox-70", tmp_path / "work")
    assert Path(binary).is_file() and seal is None and set_python == str(python)
    assert ab.default_tag() == "firefox-70", "the tag of the control is what the set's seal says"
    with pytest.raises(RuntimeError, match="labelled firefox-68 but the published set carries firefox-70"):
        ab.fetch_published("firefox-68", tmp_path / "work2")


def _written_tags(path: Path) -> list:
    """The `firefox-<N>` string constants of the CODE of a script (docstrings and comments are prose, and may name a release)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and n.body and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
    import re

    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
            and re.fullmatch(r"firefox-\d+(-candidate)?", n.value)]


@pytest.mark.parametrize("script", ["ci_ab_oracle.py", "ci_ab_host.py", "ci_ab_network.py", "ci_poison_host.py", "ci_published_set.py"])
def test_no_oracle_writes_the_tag_of_the_engine_it_holds_the_candidate_to(script):
    """firefox-68 stayed written in the oracles as the control after firefox-69 and firefox-70 were published: the baseline is the published set, so a new release is the new baseline."""
    assert _written_tags(ROOT / "scripts" / script) == []


def test_the_checker_of_a_written_tag_sees_one(tmp_path):
    bad = tmp_path / "x.py"
    bad.write_text('"""docs may say firefox-68."""\nENGINE_TAG = "firefox-68"\n', encoding="utf-8")
    assert _written_tags(bad) == [(2, "firefox-68")]


# -
# The lock

LOCK = ROOT / "ci" / "py-lock" / "published.txt"
GATE_LOCK = ROOT / "ci" / "py-lock" / "gate.txt"
H1, H2, H3 = "a" * 64, "b" * 64, "c" * 64


def _lock(**kw) -> str:
    text = "\n".join([
        "# header", "# wrapper-requires: greenlet<4.0.0,>=3.1.1 | psutil>=5.9", "# core-requires: platformdirs>=4",
        "invisible-core==70.83.0 \\", "    --hash=sha256:%s \\" % H1, "    --hash=sha256:%s" % H2,
        "invisible-playwright==0.60.0 \\", "    --hash=sha256:%s" % H3, ""])
    for old, new in kw.items():
        assert old in text, old
        text = text.replace(old, new)
    return text


def test_the_committed_lock_reads_and_every_entry_has_hashes_and_an_exact_version():
    parsed = ps.parse_lock(LOCK.read_text(encoding="utf-8"))
    assert parsed["wrapper"][0] and parsed["core"][0] and parsed["wrapper"][1] and parsed["core"][1]
    assert LOCK.read_bytes().count(b"\r") == 0, "LF only"


@pytest.mark.parametrize("what,text,says", [
    ("a range", _lock(**{"invisible-core==70.83.0": "invisible-core>=70.83.0"}), "not `name==version"),
    ("an entry with no hash", _lock(**{"invisible-playwright==0.60.0 \\\n    --hash=sha256:" + H3: "invisible-playwright==0.60.0"}), "has no hash"),
    ("a hash that is not a sha256", _lock(**{H3: "zz"}), "not a --hash=sha256"),
    ("the wrapper missing", _lock().split("invisible-playwright")[0], "must hold exactly"),
    ("a duplicated entry", _lock() + "invisible-core==70.83.0 --hash=sha256:%s\n" % H1, "listed twice"),
    ("the requirements of the wrapper unsaid", _lock().replace("# wrapper-requires: greenlet<4.0.0,>=3.1.1 | psutil>=5.9\n", ""), "wrapper-requires"),
    ("a URL", _lock(**{"invisible-core==70.83.0": "invisible-core @ https://x/y.whl"}), "not `name==version"),
])
def test_a_lock_that_is_not_a_hash_pinned_set_is_refused(what, text, says):
    with pytest.raises(ValueError, match=says):
        ps.parse_lock(text)


def test_the_committed_set_installs_over_the_gate_s_own_lock_offline():
    """The venv of the set is the gate's third-party lock plus the two wheels, `--no-deps`: every requirement of either must be met by a package that lock holds."""
    parsed = ps.parse_lock(LOCK.read_text(encoding="utf-8"))
    assert ps.problems_of_lock(parsed, GATE_LOCK.read_text(encoding="utf-8")) == []


def test_a_requirement_the_gate_lock_does_not_meet_is_named():
    parsed = ps.parse_lock(_lock())
    gate_text = "greenlet==3.5.6 \\\n    --hash=sha256:%s\npsutil==7.2.2 \\\n    --hash=sha256:%s\n" % (H1, H1)
    found = ps.problems_of_lock(parsed, gate_text)
    assert any("platformdirs>=4" in p and "does not hold it" in p for p in found), found
    old = "greenlet==2.0.0 \\\n    --hash=sha256:%s\npsutil==7.2.2 \\\n    --hash=sha256:%s\nplatformdirs==4.1 \\\n    --hash=sha256:%s\n" % (H1, H1, H1)
    assert any("greenlet<4.0.0,>=3.1.1" in p and "holds greenlet==2.0.0" in p for p in ps.problems_of_lock(parsed, old))


def test_the_wrapper_pins_the_core_of_the_lock_exactly_and_the_ledger_knows_the_version():
    """Offline: the lock says what the ledger (PUBLISHED.json, written at each release) says of that version of the wrapper. A lock that names a version nobody published, or
    a core the wrapper of that version did not pin, is wrong; whether it is the LAST release is the index's to say (published-set.yml)."""
    parsed = ps.parse_lock(LOCK.read_text(encoding="utf-8"))
    ledger = json.loads((ROOT / "PUBLISHED.json").read_text(encoding="utf-8"))["released"]
    rows = [r for r in ledger if r["version"] == parsed["wrapper"][0]]
    assert len(rows) == 1, "the lock names invisible-playwright %s, which the ledger does not list as published" % parsed["wrapper"][0]
    requires = [r for r in rows[0]["requires_dist"] if "extra ==" not in r]
    assert ps.core_pin_of(requires) == parsed["core"][0]
    others = sorted(r.replace(" ", "") for r in requires if not r.startswith("invisible-core"))
    assert sorted(r.replace(" ", "") for r in parsed["wrapper_requires"]) == others


# -
# The resolver, on documents made here (the index is read by `check` in published-set.yml, never by a unit test)

def _doc(name: str, version: str, requires: list, files: list) -> dict:
    return {"info": {"name": name, "version": version, "requires_dist": requires},
            "urls": [{"filename": f, "packagetype": "bdist_wheel" if f.endswith(".whl") else "sdist", "digests": {"sha256": h}, "yanked": y} for f, h, y in files]}


def _index(wrapper_pin="70.83.0", extra=()):
    docs = {
        "invisible-playwright/json": _doc("invisible-playwright", "0.60.0", [], []),
        "invisible-playwright/0.60.0/json": _doc("invisible-playwright", "0.60.0", ["greenlet<4.0.0,>=3.1.1", "invisible-core==%s" % wrapper_pin, "psutil>=5.9", "pytest>=7; extra == 'dev'"],
                                                 [("w.whl", H3, False), ("w.tar.gz", H1, False), ("yanked.whl", H2, True)]),
        "invisible-core/70.83.0/json": _doc("invisible-core", "70.83.0", ["platformdirs>=4", "ruff>=0.6; extra == 'dev'"], [("c.whl", H2, False), ("c.tar.gz", H1, False)]),
    }
    docs.update(dict(extra))
    return lambda url: docs[url.split("/pypi/", 1)[1]]


def test_the_lock_is_made_from_the_last_release_and_the_core_it_pins():
    text = ps.resolve(_index())
    parsed = ps.parse_lock(text)
    assert parsed["wrapper"] == ("0.60.0", sorted([H1, H3])), "every file of the version that is on the index and not yanked, by its sha256"
    assert parsed["core"] == ("70.83.0", sorted([H1, H2]))
    assert parsed["wrapper_requires"] == ["greenlet<4.0.0,>=3.1.1", "psutil>=5.9"] and parsed["core_requires"] == ["platformdirs>=4"], "no extra"
    assert ps.resolve(_index()) == text, "the same index, the same bytes"


def test_a_wrapper_that_does_not_pin_its_core_exactly_is_no_set():
    with pytest.raises(ValueError, match="does not pin invisible-core exactly once"):
        ps.core_pin_of(["invisible-core>=70", "psutil>=5.9"])
    with pytest.raises(ValueError, match="pins invisible-core==70.83.0 but the core document is of 70.84.0"):
        ps.lock_text(_index()("https://x/pypi/invisible-playwright/0.60.0/json"), _doc("invisible-core", "70.84.0", [], [("c.whl", H2, False)]))


def test_the_check_is_red_when_the_index_has_a_newer_release_and_says_the_command(tmp_path):
    stale = tmp_path / "published.txt"
    stale.write_text(ps.resolve(_index()), encoding="utf-8")
    assert ps.check(_index(), stale) == []
    newer = {"invisible-playwright/json": _doc("invisible-playwright", "0.61.0", [], []),
             "invisible-playwright/0.61.0/json": _doc("invisible-playwright", "0.61.0", ["invisible-core==71.84.0", "psutil>=5.9"], [("w2.whl", H1, False)]),
             "invisible-core/71.84.0/json": _doc("invisible-core", "71.84.0", ["platformdirs>=4"], [("c2.whl", H3, False)])}
    found = ps.check(_index(extra=newer), stale)
    assert len(found) == 1 and "invisible-playwright 0.60.0 + invisible-core 70.83.0" in found[0] and "invisible-playwright 0.61.0 + invisible-core 71.84.0" in found[0]
    assert "resolve --write" in found[0]
    assert ps.check(_index(), tmp_path / "missing.txt")[0].startswith("missing.txt holds nothing")


def test_an_index_that_cannot_be_read_is_red_not_green():
    def down(url):
        raise OSError("the index is down")

    assert "the index is down" in ps.check(down)[0]


# -
# The install (offline, by hash) and what is verified of it

def _wheel(folder: Path, name: str, who: str, requires: str = "") -> str:
    """A real, tiny wheel `<name>-70.83.0-py3-none-any.whl` whose package says in WHO whose it is (it declares `requires`, a Requires-Dist line, when given); returns its sha256."""
    import hashlib
    import zipfile

    folder.mkdir(parents=True, exist_ok=True)
    version = "70.83.0"
    dist = "%s-%s.dist-info" % (name, version)
    files = {"%s/__init__.py" % name: "WHO = %r\n" % who,
             dist + "/METADATA": "Metadata-Version: 2.1\nName: %s\nVersion: %s\n%s" % (name.replace("_", "-"), version, ("Requires-Dist: %s\n" % requires) if requires else ""),
             dist + "/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    path = folder / ("%s-%s-py3-none-any.whl" % (name, version))
    with zipfile.ZipFile(path, "w") as z:
        for n, text in files.items():
            z.writestr(n, text)
        z.writestr(dist + "/RECORD", "".join("%s,,\n" % n for n in files) + dist + "/RECORD,,\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


NAMES = ("invisible_core", "invisible_playwright")


def _tiny_house(tmp_path: Path):
    """A wheelhouse as the run's has it: the published set's two wheels in `published/`, and in its own folder the CANDIDATE's wheels of the same two packages, built from the
    refs: the same file names, other bytes. The lock names the published ones. Returns (house, lock, published sha256 by name, candidate sha256 by name)."""
    house = tmp_path / "house"
    house.mkdir()
    (house / "lock.txt").write_text("", encoding="utf-8")
    published = {name: _wheel(house / "published", name, "published") for name in NAMES}
    candidate = {name: _wheel(house, name, "candidate") for name in NAMES}
    for name in NAMES:
        assert candidate[name] != published[name], "same file name, other bytes: the candidate's"
    lock = tmp_path / "published.txt"
    lock.write_text("# wrapper-requires: \n# core-requires: \ninvisible-core==70.83.0 --hash=sha256:%s\ninvisible-playwright==70.83.0 --hash=sha256:%s\n"
                    % (published["invisible_core"], published["invisible_playwright"]), encoding="utf-8")
    return house, lock, published, candidate


def test_the_install_is_offline_hash_checked_and_in_a_venv_of_its_own(tmp_path, monkeypatch):
    house, lock, _published, _candidate = _tiny_house(tmp_path)
    ran = []
    monkeypatch.setenv("PYTHONPATH", "/candidate/site")
    ps.install(house, tmp_path / "venv", lock, run=lambda cmd, **kw: ran.append((cmd, kw)) or types.SimpleNamespace(returncode=0, stdout="", stderr=""))
    venv_cmd, first, second, check = ran
    assert check[0][1:] == ["-m", "pip", "check"] and "PYTHONPATH" not in check[1]["env"], "then pip check over the whole venv, with the set's python"
    assert venv_cmd[0][1:] == ["-m", "venv", str(tmp_path / "venv")]
    for cmd, kw in (first, second):
        assert cmd[0] == str(ps.venv_python(tmp_path / "venv")) and cmd[1:5] == ["-m", "pip", "install", "--quiet"]
        assert "--no-index" in cmd and "--require-hashes" in cmd and cmd.count("--find-links") == 1
        assert "PYTHONPATH" not in kw["env"], "nothing of the candidate's job"
    assert first[0][first[0].index("--find-links") + 1] == str(house), "the third-party lock comes from the wheelhouse"
    assert second[0][second[0].index("--find-links") + 1] == str(house / "published"), "the two wheels of the set come from published/ and from nowhere else: the wheelhouse's own folder holds the candidate's"
    assert first[0][-2:] == ["-r", str(house / "lock.txt")] and "--no-deps" not in first[0]
    assert "--no-deps" in second[0] and second[0][-2:] == ["-r", str(lock)], "the two wheels, by the hashes of the lock, over the third-party lock"


def test_an_install_without_the_gate_s_lock_in_the_wheelhouse_is_refused(tmp_path):
    with pytest.raises(FileNotFoundError, match="not a py-deps wheelhouse"):
        ps.install(tmp_path, tmp_path / "venv", LOCK, run=lambda *a, **k: None)


def test_an_install_without_the_published_folder_is_refused_not_served_by_the_candidates_wheels(tmp_path):
    (tmp_path / "lock.txt").write_text("", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="has no published/ folder"):
        ps.install(tmp_path, tmp_path / "venv", LOCK, run=lambda *a, **k: None)


def test_an_install_whose_published_folder_holds_another_file_than_the_lock_s_is_refused_naming_both(tmp_path):
    """The published folder has a wheel of the right name and version whose sha256 is not the lock's (a candidate build put there): refused before anything is installed."""
    house, lock, published, candidate = _tiny_house(tmp_path)
    _wheel(house / "published", "invisible_core", "candidate")  # overwrites the published one with the candidate's bytes, the same name
    ran = []
    with pytest.raises(FileNotFoundError) as e:
        ps.install(house, tmp_path / "venv", lock, run=lambda cmd, **kw: ran.append(cmd))
    assert published["invisible_core"] in str(e.value) and candidate["invisible_core"] in str(e.value) and ran == []


def test_the_set_is_installed_from_published_never_from_the_candidates_wheels_of_the_same_names(tmp_path):
    """The wheelhouse's own folder holds the candidate's invisible_core and invisible_playwright, built from the refs, with the file names of the published ones (the versions
    are equal). The old install looked in the wheelhouse for the two wheels of the set: it refused the candidate's file by its hash (and with no hash check it would have put
    the candidate's core in the control's venv). A real pip, offline, on wheels made here; what was installed is read back from the disk, not from the version."""
    house, lock, published, _candidate = _tiny_house(tmp_path)
    python = ps.install(house, tmp_path / "venv", lock)
    done = subprocess.run([str(python), "-I", "-c", "import invisible_core, invisible_playwright; print(invisible_core.WHO, invisible_playwright.WHO)"],
                          capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["published", "published"]
    record = json.loads((tmp_path / "venv" / ps.RECORD_FILE).read_text(encoding="utf-8"))["packages"]
    assert {n: record[n.replace("_", "-")]["sha256"] for n in NAMES} == published
    assert record["invisible-core"]["wheel"] == "invisible_core-70.83.0-py3-none-any.whl"
    assert ps.verify(str(python), lock, run=_real_identity(tmp_path / "venv", python)) == []


def _real_identity(venv: Path, python: Path):
    """The identity of a real venv made here (its tiny wheels have no seal): what the set's python would print, from the venv's own folders."""
    purelib = subprocess.run([str(python), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"], capture_output=True, text=True, check=True).stdout.strip()
    return _identity(prefix=str(venv), core_file=str(Path(purelib) / "invisible_core" / "__init__.py"), wrapper_file=str(Path(purelib) / "invisible_playwright" / "__init__.py"),
                     core="70.83.0", core_version="70.83.0", wrapper="70.83.0")


def test_pip_check_is_red_when_a_published_wheel_requires_what_the_wheelhouse_does_not_hold_and_green_on_the_normal_house(tmp_path):
    """`--no-deps` installs a wheel without reading what it declares. A published wheel that requires a package the house's dependencies do not satisfy is red at pip check,
    with what pip says; the normal house (the same two wheels declaring nothing unmet) is green. Real pip."""
    normal = tmp_path / "normal"
    normal.mkdir()
    house, lock, _published, _candidate = _tiny_house(normal)
    assert ps.install(house, normal / "venv", lock).is_file()
    bad = tmp_path / "bad"
    bad.mkdir()
    house = bad / "house"
    house.mkdir()
    (house / "lock.txt").write_text("", encoding="utf-8")
    hashes = {"invisible_core": _wheel(house / "published", "invisible_core", "published", requires="a-package-no-house-holds>=1"),
              "invisible_playwright": _wheel(house / "published", "invisible_playwright", "published")}
    lock = bad / "published.txt"
    lock.write_text("# wrapper-requires: \n# core-requires: \ninvisible-core==70.83.0 --hash=sha256:%s\ninvisible-playwright==70.83.0 --hash=sha256:%s\n"
                    % (hashes["invisible_core"], hashes["invisible_playwright"]), encoding="utf-8")
    with pytest.raises(RuntimeError, match="pip check .* is red") as e:
        ps.install(house, bad / "venv", lock)
    assert "a-package-no-house-holds" in str(e.value) and "invisible-core" in str(e.value), "it names what pip reports"
    assert not (bad / "venv" / ps.RECORD_FILE).exists(), "a venv that failed its check records nothing"


def test_a_published_lock_that_names_neither_wheel_is_red_with_real_pip_files_in_both_folders(tmp_path):
    """The negative control of the same-name case: two real wheels of one name and version (the candidate's in the wheelhouse's folder, the published one in published/), and a lock
    that names the hash of neither. It is red, and names the sha256 of what published/ holds."""
    house, _lock, published, candidate = _tiny_house(tmp_path)
    other = tmp_path / "other.txt"
    other.write_text("# wrapper-requires: \n# core-requires: \ninvisible-core==70.83.0 --hash=sha256:%s\ninvisible-playwright==70.83.0 --hash=sha256:%s\n" % ("e" * 64, "f" * 64), encoding="utf-8")
    with pytest.raises(FileNotFoundError) as e:
        ps.install(house, tmp_path / "venv", other)
    assert published["invisible_core"] in str(e.value) and "e" * 64 in str(e.value) and candidate["invisible_core"] not in str(e.value)
    assert not (tmp_path / "venv").exists(), "nothing was installed"


def test_verify_names_the_file_installed_and_is_green_only_when_it_is_the_published_lock_s(tmp_path):
    """The candidate's lock and the published one can name the same package at the same version, so the version proves nothing. A venv that holds the CANDIDATE's wheels of the
    same names (installed wrongly, from the wheelhouse's own folder) says so: the file, its sha256 and the sha256 the lock holds. The old verify compared versions only and
    was green on it."""
    import subprocess as sp

    house, lock, published, candidate = _tiny_house(tmp_path)
    venv = tmp_path / "wrong-venv"
    sp.run([sys.executable, "-m", "venv", str(venv)], check=True, capture_output=True)
    python = ps.venv_python(venv)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    sp.run([str(python), "-m", "pip", "install", "--quiet", "--no-index", "--no-deps", str(house / "invisible_core-70.83.0-py3-none-any.whl"),
            str(house / "invisible_playwright-70.83.0-py3-none-any.whl")], check=True, env=env)
    ps.write_record(venv, {n.replace("_", "-"): (house / ("%s-70.83.0-py3-none-any.whl" % n), candidate[n]) for n in NAMES})
    problems = ps.verify(str(python), lock, run=_real_identity(venv, python))
    assert len(problems) == 2, problems
    for name, n in (("invisible-core", "invisible_core"), ("invisible-playwright", "invisible_playwright")):
        text = next(p for p in problems if p.startswith(name + ":"))
        assert "%s-70.83.0-py3-none-any.whl" % n in text and candidate[n] in text and published[n] in text, "it names the file installed, its sha256 and the lock's: " + text
    # the record says the published wheel but the disk holds the candidate's bytes: a record is not believed over the files
    ps.write_record(venv, {n.replace("_", "-"): (house / "published" / ("%s-70.83.0-py3-none-any.whl" % n), published[n]) for n in NAMES})
    again = ps.verify(str(python), lock, run=_real_identity(venv, python))
    assert len(again) == 2 and all("on disk is" in p and "__init__.py" in p for p in again), again
    # and without any record nothing says which file it is
    (venv / ps.RECORD_FILE).unlink()
    assert "has no %s" % ps.RECORD_FILE in ps.verify(str(python), lock, run=_real_identity(venv, python))[0]


def _identity(**kw):
    parsed = ps.parse_lock(LOCK.read_text(encoding="utf-8"))
    prefix = "/set"
    base = {"prefix": prefix, "core": parsed["core"][0], "core_version": parsed["core"][0], "core_file": prefix + "/lib/invisible_core/__init__.py",
            "wrapper": parsed["wrapper"][0], "wrapper_file": prefix + "/lib/invisible_playwright/__init__.py", "seal_tag": "firefox-70", "seal_local": False}
    base.update(kw)
    return lambda cmd, **k: types.SimpleNamespace(returncode=0, stdout=json.dumps(base), stderr="")


def _installed_set(tmp_path: Path):
    """The state `install` leaves, made here: the published wheels' package files in a site folder, and the record naming the wheels. Returns (lock, identity kwargs)."""
    import zipfile

    house, lock, published, _candidate = _tiny_house(tmp_path)
    prefix, site = tmp_path / "set", tmp_path / "set" / "lib"
    site.mkdir(parents=True)
    chosen = {}
    for n in NAMES:
        wheel = house / "published" / ("%s-70.83.0-py3-none-any.whl" % n)
        with zipfile.ZipFile(wheel) as z:
            z.extract("%s/__init__.py" % n, site)
        chosen[n.replace("_", "-")] = (wheel, published[n])
    ps.write_record(prefix, chosen)
    return lock, dict(prefix=str(prefix), core_file=str(site / "invisible_core" / "__init__.py"), wrapper_file=str(site / "invisible_playwright" / "__init__.py"),
                      core="70.83.0", core_version="70.83.0", wrapper="70.83.0")


def test_what_the_set_s_python_imports_is_the_lock_from_its_own_venv(tmp_path):
    lock, kw = _installed_set(tmp_path)
    assert ps.verify("py", lock, run=_identity(**kw)) == []
    assert any("core it runs" in p for p in ps.verify("py", lock, run=_identity(**dict(kw, core="71.1.0"))))
    assert any("core it runs" in p for p in ps.verify("py", lock, run=_identity(**dict(kw, core_file="/candidate/src/invisible_core/__init__.py")))), "a core from another place is the candidate's"
    assert any("wrapper it runs" in p for p in ps.verify("py", lock, run=_identity(**dict(kw, wrapper_file="/candidate/src/invisible_playwright/__init__.py"))))
    assert any("local seal" in p for p in ps.verify("py", lock, run=_identity(**dict(kw, seal_local=True))))


def test_a_set_that_cannot_import_is_an_error_not_a_pass():
    with pytest.raises(RuntimeError, match="could not import the published set"):
        ps.identity("py", run=lambda cmd, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="ModuleNotFoundError: invisible_core"))


# -
# The wiring: the lock is kept equal to the index, and these tests are run by the rounds

def test_a_workflow_keeps_the_lock_equal_to_the_index_every_day_and_on_a_pull_request_that_touches_it():
    text = (ROOT / ".github" / "workflows" / "published-set.yml").read_text(encoding="utf-8")
    assert 'cron: "' in text and "pull_request:" in text and "ci/py-lock/published.txt" in text and "scripts/ci_published_set.py" in text
    assert "python scripts/ci_published_set.py check" in text and "pip install" not in text, "it reads the index and installs nothing"


def test_this_file_is_run_by_the_whole_unit_suite_of_both_systems():
    rows = {r["id"]: r for r in json.loads((ROOT / "ci" / "required-suites.json").read_text(encoding="utf-8"))}
    for suite in ("wrapper.unit.all.linux", "wrapper.unit.all.windows"):
        assert "tests/test_ci_published_set.py" in rows[suite]["tests"], suite


def test_the_required_suites_of_the_oracles_say_the_control_is_the_set():
    rows = {r["id"]: r for r in json.loads((ROOT / "ci" / "required-suites.json").read_text(encoding="utf-8"))}
    for suite in ("wrapper.e2e.ab_oracle", "wrapper.e2e.ab_network", "wrapper.e2e.ab_host"):
        assert "published set" in rows[suite]["note"].lower(), suite
        assert "firefox-68" not in rows[suite]["note"], suite


# -
# The candidate's venv: the same kind of thing as the set's, from the candidate's wheels.

def test_the_candidate_s_venv_is_offline_over_the_gate_s_lock_with_the_candidate_s_two_wheels_and_nothing_of_the_job(tmp_path, monkeypatch):
    house, _lock, _published, _candidate = _tiny_house(tmp_path)
    ran = []
    monkeypatch.setenv("PYTHONPATH", "/candidate/site")
    monkeypatch.setattr(ps, "write_record", lambda venv, chosen: ran.append(("record", sorted(chosen))))
    ps.install_candidate(house, tmp_path / "venv", run=lambda cmd, **kw: ran.append((cmd, kw)) or types.SimpleNamespace(returncode=0, stdout="", stderr=""))
    venv_cmd, first, second, check, record = ran
    assert venv_cmd[0][1:] == ["-m", "venv", str(tmp_path / "venv")] and check[0][1:] == ["-m", "pip", "check"]
    assert record == ("record", ["invisible-core", "invisible-playwright"])
    for cmd, kw in (first, second):
        assert cmd[0] == str(ps.venv_python(tmp_path / "venv")) and "--no-index" in cmd and "PYTHONPATH" not in kw["env"]
    assert "--require-hashes" in first[0] and first[0][first[0].index("--find-links") + 1] == str(house) and first[0][-2:] == ["-r", str(house / "lock.txt")]
    assert "--no-deps" in second[0] and sorted(Path(x).name for x in second[0][-2:]) == ["invisible_core-70.83.0-py3-none-any.whl", "invisible_playwright-70.83.0-py3-none-any.whl"]
    assert all(Path(x).parent == house for x in second[0][-2:]), "the wheels of the wheelhouse's own folder, never published/"


def test_the_candidate_s_venv_holds_the_candidate_s_wheels_read_back_from_the_disk(tmp_path):
    house, lock, published, candidate = _tiny_house(tmp_path)
    python = ps.install_candidate(house, tmp_path / "venv")
    done = subprocess.run([str(python), "-I", "-c", "import invisible_core, invisible_playwright; print(invisible_core.WHO, invisible_playwright.WHO)"],
                          capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["candidate", "candidate"]
    record = json.loads((tmp_path / "venv" / ps.RECORD_FILE).read_text(encoding="utf-8"))["packages"]
    assert {n: record[n.replace("_", "-")]["sha256"] for n in NAMES} == candidate and candidate != published


def test_the_candidate_s_venv_is_refused_without_the_lock_and_without_exactly_one_candidate_wheel_of_each_package(tmp_path):
    with pytest.raises(FileNotFoundError, match="not a py-deps wheelhouse"):
        ps.install_candidate(tmp_path, tmp_path / "venv", run=lambda *a, **k: None)
    house, _lock, _published, _candidate = _tiny_house(tmp_path)
    (house / "invisible_core-70.84.0-py3-none-any.whl").write_bytes(b"x")
    with pytest.raises(FileNotFoundError, match="exactly one wheel of the candidate"):
        ps.install_candidate(house, tmp_path / "venv", run=lambda *a, **k: None)
    (house / "invisible_core-70.84.0-py3-none-any.whl").unlink()
    (house / "invisible_playwright-70.83.0-py3-none-any.whl").unlink()
    with pytest.raises(FileNotFoundError, match="holds 0"):
        ps.install_candidate(house, tmp_path / "venv", run=lambda *a, **k: None)
