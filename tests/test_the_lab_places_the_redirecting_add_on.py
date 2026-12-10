"""scripts/ci_lab_addon.py: the add-on of the e2e of an add-on redirect is fetched by the lab, checked against its pin, and refused otherwise."""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ci_lab_addon as lab  # noqa: E402

DATA = b"PK\x03\x04 an add-on"


def pin_for(data=DATA, **extra):
    record = {"url": "https://example.test/addon.xpi", "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    record.update(extra)
    return record


class Opener:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self, url, timeout):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


def test_the_repository_pin_is_a_pin_the_lab_reads():
    pin = lab.load_pin(ROOT / "ci" / "addon-redirect.pin.json")
    assert pin["url"].startswith("https://github.com/uBlockOrigin/uBOL-home/releases/download/") and pin["url"].endswith(".firefox.signed.xpi")


def test_a_download_with_the_pinned_bytes_is_kept_and_named_by_its_hash(tmp_path):
    opener = Opener([DATA])
    got = lab.fetch(pin_for(), tmp_path, opener=opener, sleep=lambda s: None)
    assert got.read_bytes() == DATA and got.name.startswith("addon-") and opener.calls == 1


def test_a_file_already_there_with_the_pin_is_used_without_a_download(tmp_path):
    lab.fetch(pin_for(), tmp_path, opener=Opener([DATA]), sleep=lambda s: None)
    opener = Opener([])
    lab.fetch(pin_for(), tmp_path, opener=opener, sleep=lambda s: None)
    assert opener.calls == 0


def test_other_bytes_are_refused_whatever_the_size(tmp_path):
    other = b"PK\x03\x04 another!!"
    with pytest.raises(lab.Refused, match="sha256"):
        lab.fetch(pin_for(), tmp_path, opener=Opener([other[: len(DATA)].ljust(len(DATA), b"x")]), sleep=lambda s: None)
    with pytest.raises(lab.Refused, match="bytes"):
        lab.fetch(pin_for(), tmp_path, opener=Opener([DATA + b"!"]), sleep=lambda s: None)
    assert not list(tmp_path.glob("addon-*.xpi")), "nothing refused is kept"


def test_a_network_that_fails_is_tried_three_times_and_then_said(tmp_path):
    opener = Opener([OSError("reset"), OSError("reset"), DATA])
    assert lab.fetch(pin_for(), tmp_path, opener=opener, sleep=lambda s: None).read_bytes() == DATA and opener.calls == 3
    with pytest.raises(lab.Refused, match="after 3 tries: OSError: down"):
        lab.fetch(pin_for(), tmp_path / "again", opener=Opener([OSError("down")] * 3), sleep=lambda s: None)


def test_a_pin_without_a_sha256_an_https_url_or_a_size_is_refused(tmp_path):
    for bad in ({"sha256": "x"}, {"url": "http://example.test/a.xpi"}, {"bytes": 0}):
        path = tmp_path / "pin.json"
        path.write_text(json.dumps(pin_for(**bad)), encoding="utf-8")
        with pytest.raises(lab.Refused):
            lab.load_pin(path)


def test_main_writes_the_variable_to_the_job_environment(tmp_path, monkeypatch):
    env_file = tmp_path / "github_env"
    pin_path = tmp_path / "pin.json"
    pin_path.write_text(json.dumps(pin_for()), encoding="utf-8")
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    monkeypatch.setattr(lab.urllib.request, "urlopen", Opener([DATA]))
    assert lab.main(["fetch", "--pin", str(pin_path), "--out", str(tmp_path)]) == 0
    line = env_file.read_text(encoding="utf-8").strip()
    assert line.startswith(lab.ENV + "=") and Path(line.split("=", 1)[1]).read_bytes() == DATA
