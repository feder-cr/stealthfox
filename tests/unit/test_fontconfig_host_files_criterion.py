"""The criterion of the fontconfig e2e: which opens are a look at the host's fontconfig, and when the poisoned cache is in force, on fake strace lines.

The e2e (tests/test_no_fontconfig_file_of_the_host_is_opened_and_the_screenshot_draws_the_bundle_linux_e2e.py) asks that no process of the browser opens a path
under /etc/fonts, a ``fonts.conf`` or a ``*.cache-*`` file, and that the screenshot draws the bundle with the host's caches poisoned. Its verdict is only as good as
what it counts as an open and as a poison that is really in force; both are pure functions of the log and of what ``fc-list`` said, tried here with no browser:
an open that is refused or unfinished still counts, a relative path takes the folder of its descriptor, a stat is evidence and not an open, and a cache that still lists
the face (or lists nothing) is no poison.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

TESTS = Path(__file__).resolve().parents[1]
E2E = TESTS / "test_no_fontconfig_file_of_the_host_is_opened_and_the_screenshot_draws_the_bundle_linux_e2e.py"
BINARY = "/engine/firefox"
BUNDLE = "/opt/invisible-playwright/firefox-72_160.0_20261201000000/fonts"
MD5 = "0123456789abcdef0123456789abcdef"


def _module():
    sys.path.insert(0, str(TESTS))
    try:
        spec = importlib.util.spec_from_file_location("fontconfig_host_files_e2e", E2E)
        module = importlib.util.module_from_spec(spec)
        sys.modules["fontconfig_host_files_e2e"] = module
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(TESTS))
    return module


def _lines(*calls):
    """A strace log of a parent (pid 100) that starts a content process (pid 200), with the calls, as the test reads it (``-f -y``)."""
    return ['100 execve("%s", ["%s"], 0x0) = 0' % (BINARY, BINARY),
            '100 clone3({flags=CLONE_VM}, 88) = 200',
            '200 execve("%s", ["%s", "-contentproc"], 0x0) = 0' % (BINARY, BINARY)] + list(calls)


@pytest.mark.parametrize("path", [
    "/etc/fonts/fonts.conf", "/etc/fonts/conf.d/10-hinting-slight.conf", "/etc/fonts", "/etc/fonts/../fonts/conf.d",
    "/tmp/hd/.config/fontconfig/fonts.conf", BUNDLE + "/fonts.conf", "/fonts.conf",
    "/var/cache/fontconfig/" + MD5 + "-le64.cache-9", "/tmp/hd/.fontconfig/" + MD5 + "-le64.cache-9",
    "/tmp/hd/.cache/fontconfig/" + MD5 + "-le64.cache-9.NEW", "/tmp/hd/.cache/fontconfig/" + MD5 + "-le64.cache-9.TMP-YhscHU",
])
def test_a_path_of_the_host_s_fontconfig_is_named(path):
    assert _module().is_a_fontconfig_file_of_the_host(path) is True


@pytest.mark.parametrize("path", [
    BUNDLE + "/arial.ttf", BUNDLE + "/msgothic5_32.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/etc/fontsrc", "/etc/fonts.conf.bak",
    "/tmp/hd/.cache/fontconfig", "/tmp/hd/.cache/mozilla/startupCache/startupCache.8.little", "/proc/self/maps",
])
def test_a_path_that_is_not_the_host_s_fontconfig_is_left_alone(path):
    assert _module().is_a_fontconfig_file_of_the_host(path) is False


def test_an_open_counts_whatever_its_result_and_an_unfinished_one_has_the_result_of_its_resumed_line():
    module = _module()
    lines = _lines(
        '100 openat(AT_FDCWD</>, "/etc/fonts/fonts.conf", O_RDONLY <unfinished ...>',
        '101 getpid() = 101',
        '100 <... openat resumed>) = -1 ENOENT (No such file or directory)',
        '100 openat(AT_FDCWD</>, "/etc/fonts/conf.d", O_RDONLY|O_DIRECTORY) = 7</etc/fonts/conf.d>',
        '100 openat(AT_FDCWD</>, "/etc/fonts/other.conf", O_RDONLY <unfinished ...>')
    opens = module.paths_of_calls(lines, module.OPEN_CALLS)
    assert [(o["path"], o["result"]) for o in opens] == [("/etc/fonts/fonts.conf", -1), ("/etc/fonts/conf.d", 7), ("/etc/fonts/other.conf", None)]


def test_a_relative_path_takes_the_folder_strace_prints_for_its_descriptor():
    module = _module()
    lines = _lines('100 openat(5</etc/fonts/conf.d>, "10-hinting-slight.conf", O_RDONLY) = 6</etc/fonts/conf.d/10-hinting-slight.conf>',
                   '100 openat(AT_FDCWD</tmp/hd>, "x/y.cache-9", O_RDONLY) = 8',
                   '100 open("/etc/fonts/fonts.conf", O_RDONLY) = 9')
    assert [o["path"] for o in module.paths_of_calls(lines, module.OPEN_CALLS)] == [
        "/etc/fonts/conf.d/10-hinting-slight.conf", "/tmp/hd/x/y.cache-9", "/etc/fonts/fonts.conf"]


def test_the_opens_of_every_process_are_judged_with_the_role_of_each():
    lines = _lines(
        '100 openat(AT_FDCWD</>, "/etc/fonts/fonts.conf", O_RDONLY) = 5',
        '200 openat(AT_FDCWD</>, "/var/cache/fontconfig/%s-le64.cache-9", O_RDONLY) = -1 ENOENT (No such file or directory)' % MD5,
        '300 openat(AT_FDCWD</>, "/tmp/hd/.fontconfig/%s-le64.cache-9", O_RDONLY) = 6' % MD5,
        '100 openat(AT_FDCWD</>, "%s/arial.ttf", O_RDONLY) = 7' % BUNDLE)
    looks = _module().host_fontconfig_looks(lines, BINARY)
    assert [(o["role"], o["path"].rsplit("/", 1)[1]) for o in looks["opens"]] == [
        ("parent", "fonts.conf"), ("content", MD5 + "-le64.cache-9"), ("other", MD5 + "-le64.cache-9")]
    assert looks["other"] == []


def test_a_stat_is_evidence_and_not_an_open_and_a_quiet_log_has_no_look():
    module = _module()
    lines = _lines('100 newfstatat(AT_FDCWD</>, "/etc/fonts/fonts.conf", {st_mode=S_IFREG|0644}, 0) = 0',
                   '100 access("/etc/fonts/fonts.conf", R_OK) = 0',
                   '100 readlink("/etc/fonts/conf.d/x.conf", 0x7ff, 4096) = -1 EINVAL (Invalid argument)')
    looks = module.host_fontconfig_looks(lines, BINARY)
    assert looks["opens"] == [] and [o["call"] for o in looks["other"]] == ["newfstatat", "access", "readlink"]
    assert module.host_fontconfig_looks(_lines('100 openat(AT_FDCWD</>, "%s/arial.ttf", O_RDONLY) = 7' % BUNDLE), BINARY) == {"opens": [], "other": []}


def test_the_poison_is_written_for_the_real_folder_from_the_copy_into_one_cache_folder():
    module = _module()
    text = module.poison_config(BUNDLE, "/tmp/copy", "/tmp/hd/.fontconfig")
    assert '<remap-dir as-path="%s">/tmp/copy</remap-dir>' % BUNDLE in text and "<cachedir>/tmp/hd/.fontconfig</cachedir>" in text
    assert text.count("<dir>") == 0 and text.count("<cachedir>") == 1
    reader = module.reader_config(BUNDLE, "/tmp/hd/.fontconfig")
    assert "<dir>%s</dir>" % BUNDLE in reader and "<cachedir>/tmp/hd/.fontconfig</cachedir>" in reader


def _poison(**over):
    cache = {"cache_folder": "/h/.fontconfig", "cache_files": [MD5 + "-le64.cache-9"],
             "listed_files": [BUNDLE + "/arial.ttf", BUNDLE + "/simsun.ttc"]}
    one = dict(cache, **over)
    return {"real_folder": BUNDLE, "md5_of_the_real_folder": MD5, "caches": {"home": dict(one), "xdg": dict(one)}}


def test_a_poison_that_is_in_force_has_a_cache_for_the_real_folder_that_lacks_the_face():
    assert _module()._poison_problems(_poison()) == []


@pytest.mark.parametrize("over, why", [
    ({"listed_files": [BUNDLE + "/arial.ttf", BUNDLE + "/msgothic5_32.ttc"]}, "lists msgothic5_32.ttc"),
    ({"listed_files": []}, "lists no font"),
    ({"listed_files": ["/tmp/copy/arial.ttf"]}, "outside the real folder"),
    ({"cache_files": ["ffffffffffffffffffffffffffffffff-le64.cache-9"]}, "no cache named for the real folder"),
    ({"cache_files": []}, "no cache named for the real folder"),
])
def test_a_cache_that_is_no_poison_is_named_with_its_reason(over, why):
    problems = _module()._poison_problems(_poison(**over))
    assert len(problems) == 2 and all(why in p for p in problems)
