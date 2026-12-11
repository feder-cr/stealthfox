"""Every e2e test of the wrapper is in exactly one row of the whole-e2e suite on each system, or is a named exclusion with its reason: nothing falls between.

The candidate's gate runs the e2e of the wrapper on the engine under test as rows of ``ci/required-suites.json``: ``wrapper.e2e.suite.linux.1`` to ``.3`` on Linux,
``wrapper.e2e.suite.windows.1`` to ``.4`` on Windows, and ``wrapper.e2e.suite.windows.control_a`` (the keyboard shortcut, alone on its own runner). The judge takes
files and node ids only, and a skipped test is red, so the partition is a list written by hand and this test is what keeps it whole. With no browser, from the
collection of ``-m e2e``:

* every collected test is covered by exactly ONE row of each system (a file entry covers all its tests, a node entry covers the parameters of that test), unless it
  is excluded on that system, and an excluded test is covered by NO row: a file entry that would hold an excluded test is refused, its tests go by name;
* every entry of a row is a file or a ``file::test`` of ``tests/`` that has a collected test, the entries are sorted and unique, and the minimum of the row
  is the number of tests it covers (the judge's rows are exact: a test added to a file moves the count here, by hand);
* the exclusions are a named list, each with the system it holds for and the reason, and the list cannot grow without its count: the tests of the rows of
  ``wrapper.e2e.udp.exit`` and ``wrapper.e2e.udp.sandbox`` (root, user namespaces: their own rows), the file of Linux that has no Windows counterpart, and the tests
  that skip on a system (a skip is red in the verdict, so a test that is for one system is not collected on the other: its row says so);
* the Control+A row is that one file, which is also in a row of each system's partition.
* the jobs `e2e-dualstack-linux` and `e2e-dualstack-windows` of ``.github/workflows/e2e.yml`` run the parts that the rows `wrapper.e2e.dualstack.<system>.1..n` of
  the registry number, and write the number of parts in no step (a step counts the rows). Windows runs one part in a job (`part: [1..n]`); Linux runs as many parts in a job as it
  has lab prefixes (`DUALSTACK_PREFIXES`, each valid and none twice) in a `pair: [1..n]` list, the parts of a pair never meeting the parts of another, and the junits of the parts of
  a row make its `min_tests`.

The files of the round after the publication (``tests/_post_publication.py``) are not collected by ``-m e2e`` and are in no row.

Known-bad inputs: a new test that no row names, a test in two rows, an excluded test named by a file entry, an exclusion added without the count or without a
reason or that matches nothing, a row that names a file with no collected test, a node entry with a parameter, a folder or an option, entries that are not sorted,
a minimum that is not the count, a Control+A row that is not that file. The green case is the state of the repository.
"""
from __future__ import annotations

import functools
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ROOT / "ci" / "required-suites.json"
sys.path.insert(0, str(ROOT / "scripts"))
import ci_verdict  # noqa: E402  (the loader of the rows: min_tests is the list plus its fragments)
MARKER = "e2e"

PARTITION = {
    "linux": ["wrapper.e2e.suite.linux.1", "wrapper.e2e.suite.linux.2", "wrapper.e2e.suite.linux.3"],
    "windows": ["wrapper.e2e.suite.windows.1", "wrapper.e2e.suite.windows.2", "wrapper.e2e.suite.windows.3", "wrapper.e2e.suite.windows.4"],
}
CONTROL_A_ROW = "wrapper.e2e.suite.windows.control_a"
CONTROL_A_FILE = "tests/test_control_a_selects_all_in_a_field_e2e.py"

_BOTH = ("linux", "windows")
#: What no row of the suite runs, by file or by ``file::test`` (every parameter of the test), the systems it holds for, and why. The skip reasons are the ones the
#: junit of run 44942540063 carries.
EXCLUDED = {
    "tests/test_ab_oracle_e2e.py":
        (_BOTH, "wrapper.e2e.ab_oracle: the page oracle (A/B of the published engine against the one under test) has its own row and job"),
    "tests/test_ab_network_e2e.py":
        (_BOTH, "wrapper.e2e.ab_network: the network oracle has its own row and job (e2e-network-* in e2e.yml)"),
    "tests/test_ab_host_e2e.py":
        (_BOTH, "wrapper.e2e.ab_host: the host oracle has its own row and job (e2e-host-* in e2e.yml)"),
    "tests/test_ab_host_crash_linux_e2e.py":
        (_BOTH, "wrapper.e2e.ab_host_crash: the host oracle's recorder on a launch that dies on purpose has its own row (Linux only) and runs in the host oracle's job"),
    "tests/test_a_drag_from_the_top_into_a_frame_of_another_site_e2e.py":
        (_BOTH, "wrapper.e2e.stock_twin.dnd: the same steps on a reference (Playwright's own Firefox, or retail Firefox 159 for the chrome popups) and on ours, which only the legs of that row install; the whole-suite rows have neither"),
    "tests/test_a_select_dropdown_opens_at_its_element_e2e.py":
        (_BOTH, "wrapper.e2e.stock_twin.select: the same steps on a reference (Playwright's own Firefox, or retail Firefox 159 for the chrome popups) and on ours, which only the legs of that row install; the whole-suite rows have neither"),
    "tests/test_a_tooltip_opens_at_the_pointer_e2e.py":
        (_BOTH, "wrapper.e2e.stock_twin.tooltip: the same steps on a reference (Playwright's own Firefox, or retail Firefox 159 for the chrome popups) and on ours, which only the legs of that row install; the whole-suite rows have neither"),
    "tests/test_a_press_outside_an_open_datalist_list_ends_as_on_stock_e2e.py":
        (_BOTH, "wrapper.e2e.stock_twin.dnd (second file): the same steps on a reference (Playwright's own Firefox, or retail Firefox 159 for the chrome popups) and on ours, which only the legs of that row install; the whole-suite rows have neither"),
    "tests/test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e.py":
        (_BOTH, "wrapper.e2e.stock_twin.intersection: the same steps on a reference (Playwright's own Firefox, or retail Firefox 159 for the chrome popups) and on ours, which only the legs of that row install; the whole-suite rows have neither"),
    "tests/test_the_response_bodies_the_client_holds_are_not_read_by_a_page_e2e.py":
        (_BOTH, "wrapper.e2e.stock_twin.bodies: the same steps on retail Firefox 159 and on ours, which only the legs of that row install; the whole-suite rows have no reference"),
    "tests/test_dualstack_matrix_e2e.py":
        (_BOTH, "wrapper.e2e.dualstack.linux.1 to .4 and wrapper.e2e.dualstack.windows.1 to .3: the same cells in the dual-stack lab on retail Firefox 159 and on ours, split by DUALSTACK_PART, run as root on Linux (network namespaces) and as an administrator on Windows (a loopback adapter), in jobs of their own in e2e.yml; the whole-suite rows have neither the lab nor the retail build"),
    "tests/test_a_proxy_that_cannot_carry_udp_leaks_nothing_direct_e2e.py":
        (_BOTH, "wrapper.e2e.udp.exit: the lab's exit is an address held on lo as root (Linux only), run in the root step"),
    "tests/test_the_whole_udp_chain_by_name_e2e.py::test_a_turn_srflx_by_name_arrives_through_the_relay_before_the_tick":
        (_BOTH, "wrapper.e2e.udp.exit: as root, with the exit of the lab on lo"),
    "tests/test_the_socket_process_is_sandboxed_e2e.py":
        (_BOTH, "wrapper.e2e.udp.sandbox: needs unprivileged user namespaces, which the runner refuses a normal user until its own step turns them on"),
    "tests/test_webrtc_realness.py::test_the_gather_is_real_without_a_proxy":
        (_BOTH, "wrapper.e2e.udp.sandbox: runs with the sandbox of the socket process, in its own row"),
    "tests/test_webrtc_realness.py::test_a_gateway_with_coherent_udp_gives_the_page_a_srflx_born_through_its_relay":
        (_BOTH, "wrapper.e2e.udp.sandbox: runs with the sandbox of the socket process, in its own row"),
    "tests/test_ice_names_by_the_context_proxy_e2e.py::test_a_gateway_without_udp_resolves_the_ice_name_then_ends_in_701":
        (_BOTH, "wrapper.e2e.udp.sandbox: runs with the sandbox of the socket process, in its own row"),
    "tests/test_juggler_injected.py::test_OUR_CLIENT_DOES_NOT_CROSS_into_the_page_realm":
        (_BOTH, "skips on every system: the trap page lives in the workbench, not in this checkout"),
    "tests/test_the_engine_is_born_in_the_job_e2e.py::test_when_the_client_is_killed_no_engine_process_is_left":
        (("linux",), "skips on Linux: the job object is Windows; Linux has no equivalent here"),
    "tests/test_hidden_desktop.py::test_hidden_desktop_takes_the_window_off_screen_but_keeps_rendering":
        (("linux",), "skips on Linux: the hidden desktop is the Windows path; Linux hides via Xvfb"),
    "tests/test_first_launch_from_a_new_path.py::test_the_first_launch_from_a_new_path_works":
        (("linux",), "skips on Linux: the launcher process exists only on Windows"),
    "tests/test_the_declared_frame_of_a_window_follows_the_core_owned_display_linux_e2e.py":
        (("windows",), "skips on Windows: the decision is the GTK widget's (the core-owned display, the window manager properties of an X root); Windows has its own frame, held by test_popup_geometry_is_the_declared_frame_e2e.py"),
    "tests/test_the_host_gl_probe_runs_only_on_an_undeclared_engine_linux_e2e.py":
        (("windows",), "the GLX probe (gfxtest glx) is a child process of Firefox on GTK; Windows reads the adapter in the parent and has no such process"),
    "tests/test_the_parent_reads_the_bundle_from_fontconfig_s_cache_linux_e2e.py":
        (("windows",), "wrapper.e2e.fontconfig is linux_only: fontconfig exists only on Linux (DirectWrite opens a font from its path)"),
    "tests/test_no_fontconfig_file_of_the_host_is_opened_and_the_screenshot_draws_the_bundle_linux_e2e.py":
        (("windows",), "wrapper.e2e.fontconfig is linux_only: fontconfig exists only on Linux (DirectWrite opens a font from its path)"),
    "tests/test_the_host_fontconfig_rules_do_not_reach_the_text_pixels_linux_e2e.py":
        (("windows",), "wrapper.e2e.fontconfig is linux_only: fontconfig exists only on Linux (DirectWrite draws the text with no rule of a user)"),
    "tests/test_webgl_draws_on_the_engine_s_own_gl_e2e.py::test_webgl_draws_on_the_engine_s_own_gl":
        (("windows",), "skips on Windows: the engine's own GL is Linux's"),
    "tests/test_webgl_draws_on_the_engine_s_own_gl_e2e.py::test_every_declared_extension_answers_as_on_windows":
        (("windows",), "skips on Windows: the engine's own GL is Linux's"),
    "tests/test_hidden_display_linux.py::test_hidden_display_stays_with_its_session":
        (("windows",), "skips on Windows: Xvfb is the Linux path; Windows hides on a desktop"),
    "tests/test_juggler_posix_pipe.py::test_the_posix_pipe_carries_messages_both_ways":
        (("windows",), "skips on Windows: the POSIX leg does not execute there, the pipe travels as inheritable HANDLEs"),
    "tests/test_screenshot_of_text_returns_linux_e2e.py::test_a_screenshot_of_a_page_with_text_returns":
        (("windows",), "skips on Windows: the Linux text path"),
}
#: Changed by hand, together with the list above: an exclusion is a test the candidate does not run, and it may not be added in silence.
EXCLUDED_COUNT = 31


@functools.lru_cache(maxsize=None)
def _collected():
    """Every node id the marker collects, parameters included (the files of the round after the publication are left out by the conftest)."""
    done = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-o", "addopts=", "-m", MARKER, "tests"],
                          cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, "the collection failed: " + done.stdout[-1500:] + done.stderr[-500:]
    return frozenset(line.strip() for line in done.stdout.splitlines() if "::" in line)


def _rows():
    by_id = {r["id"]: r for r in ci_verdict.effective_rows(REQUIRED)}
    ids = [i for ids in PARTITION.values() for i in ids] + [CONTROL_A_ROW]
    missing = [i for i in ids if i not in by_id]
    assert not missing, "rows missing from ci/required-suites.json: %s" % missing
    return {i: by_id[i] for i in ids}


def _file(node):
    return node.split("::", 1)[0]


def _base(node):
    """``file::test`` of a node id, without the parameters."""
    return node.split("[", 1)[0]


def _covers(entry, node):
    return _file(node) == entry if "::" not in entry else _base(node) == entry


def _excluded(node, system, excluded):
    return any(system in systems and _covers(entry, node) for entry, (systems, _why) in excluded.items())


def accounting_problems(collected, rows, partition, control_a_row, control_a_file, excluded, excluded_count):
    """-> why the partition is not whole (empty if it is). ``rows`` is {id: row of the list}."""
    out = []
    for rid, row in rows.items():
        entries = row["tests"]
        for entry in entries:
            if not (entry.startswith("tests/") and entry.split("::", 1)[0].endswith(".py")) or entry.count("::") > 1 or "[" in entry:
                out.append("%s: %r is not a file of tests/ or a `file::test` with no parameter" % (rid, entry))
            elif not any(_covers(entry, n) for n in collected):
                out.append("%s: %s has no test collected by %r (it is not there, or nothing in it runs)" % (rid, entry, MARKER))
        if list(entries) != sorted(entries) or len(set(entries)) != len(entries):
            out.append("%s: the entries are not sorted and unique" % rid)
    if len(excluded) != excluded_count:
        out.append("the exclusions are %d and the count says %d: change the count together with the list, and say why in the list" % (len(excluded), excluded_count))
    for entry, (systems, why) in sorted(excluded.items()):
        if not why.strip():
            out.append("%s is excluded with no reason" % entry)
        if not systems or not set(systems) <= set(partition):
            out.append("%s is excluded for %r, which are not systems of the partition" % (entry, systems))
        if not any(_covers(entry, n) for n in collected):
            out.append("%s is excluded and nothing collected by %r matches it: take it out of the list" % (entry, MARKER))
    for system, ids in partition.items():
        for node in sorted(collected):
            named = [rid for rid in ids if any(_covers(e, node) for e in rows[rid]["tests"])]
            if _excluded(node, system, excluded):
                if named:
                    out.append("%s is excluded on %s and %s names it: a file entry holds it, so its tests go by name" % (node, system, ", ".join(named)))
            elif not named:
                out.append("%s has a test no row of %s names (%s): add it to a row, or to the exclusions with its reason" % (_file(node), system, _base(node)))
            elif len(named) > 1:
                out.append("%s is in more than one row of %s: %s" % (node, system, ", ".join(named)))
        for rid in ids:
            held = sum(1 for n in collected if not _excluded(n, system, excluded) and any(_covers(e, n) for e in rows[rid]["tests"]))
            if rows[rid]["min_tests"] != held:
                out.append("%s: min_tests is %s and the row covers %d collected test(s)" % (rid, rows[rid]["min_tests"], held))
    row = rows[control_a_row]
    if row["tests"] != [control_a_file]:
        out.append("%s must be exactly %s, not %s" % (control_a_row, control_a_file, row["tests"]))
    else:
        held = sum(1 for n in collected if _file(n) == control_a_file)
        if row["min_tests"] != held:
            out.append("%s: min_tests is %s and the file has %d collected test(s)" % (control_a_row, row["min_tests"], held))
        for system, ids in partition.items():
            if not any(control_a_file in rows[rid]["tests"] for rid in ids):
                out.append("%s is in no whole-suite row of %s: the Control+A row is its twin, not its place" % (control_a_file, system))
    return out


def _state(**over):
    state = dict(collected=_collected(), rows=_rows(), partition=PARTITION, control_a_row=CONTROL_A_ROW, control_a_file=CONTROL_A_FILE,
                 excluded=EXCLUDED, excluded_count=EXCLUDED_COUNT)
    state.update(over)
    return state


def test_every_e2e_test_is_in_one_row_of_each_system_or_is_a_named_exclusion():
    assert accounting_problems(**_state()) == []


def test_the_rows_of_the_suite_are_exact_e2e_rows_on_their_own_system():
    for system, ids in PARTITION.items():
        for rid in ids:
            row = _rows()[rid]
            assert row["os"] == [system] and row["marker"] == MARKER and row["exact"] is True and row["giro"] == "G2", rid
    row = _rows()[CONTROL_A_ROW]
    assert row["os"] == ["windows"] and row["marker"] == MARKER and row["exact"] is True


# --- known-bad inputs ------------------------------------------------------------------------------------------------------------------------
_A, _B, _C, _D = "tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_ctl.py"
_NODES = {_A + "::test_one", _A + "::test_two[x]", _A + "::test_two[y]", _B + "::test_one", _B + "::test_skip", _C + "::test_one", _D + "::test_one",
          _D + "::test_two"}
_EXCLUDED = {_B + "::test_skip": (("linux",), "skips on Linux"), _C: (("windows",), "a file of Linux")}
_PARTITION = {"linux": ["l.1", "l.2"], "windows": ["w.1", "w.2"]}


def _row(entries, n, system):
    return {"os": [system], "marker": "e2e", "exact": True, "giro": "G2", "min_tests": n, "tests": entries}


def _rows_fake(**over):
    rows = {"l.1": _row([_A, _B + "::test_one", _D], 6, "linux"), "l.2": _row([_C], 1, "linux"),
            "w.1": _row([_A, _D], 5, "windows"), "w.2": _row([_B], 2, "windows"), "ctl": _row([_D], 2, "windows")}
    rows.update(over)
    return rows


def _fake(**over):
    state = dict(collected=_NODES, rows=_rows_fake(), partition=_PARTITION, control_a_row="ctl", control_a_file=_D, excluded=_EXCLUDED, excluded_count=2)
    state.update(over)
    return state


def test_the_fake_state_is_green():
    assert accounting_problems(**_fake()) == []


def test_a_new_test_that_no_row_names_is_red():
    found = accounting_problems(**_fake(collected=_NODES | {"tests/test_new.py::test_x"}))
    assert len(found) == 2 and all("tests/test_new.py has a test no row of" in f for f in found), found


def test_a_new_test_in_a_file_a_row_names_by_node_is_red():
    found = accounting_problems(**_fake(collected=_NODES | {_B + "::test_added"}))
    assert any("tests/test_b.py has a test no row of linux names (tests/test_b.py::test_added)" in f for f in found), found


def test_a_test_in_two_rows_of_one_system_is_red():
    found = accounting_problems(**_fake(rows=_rows_fake(**{"l.2": _row([_C, _A], 4, "linux")})))
    assert any("is in more than one row of linux: l.1, l.2" in f for f in found), found


def test_an_excluded_test_that_a_file_entry_holds_is_red():
    found = accounting_problems(**_fake(rows=_rows_fake(**{"l.1": _row([_A, _B, _D], 6, "linux")})))
    assert any("tests/test_b.py::test_skip is excluded on linux and l.1 names it" in f for f in found), found


def test_a_file_excluded_for_one_system_only_is_still_run_by_the_other_and_refused_where_it_is_excluded():
    assert accounting_problems(**_fake()) == [] and _C in _EXCLUDED and _C in _rows_fake()["l.2"]["tests"]
    found = accounting_problems(**_fake(rows=_rows_fake(**{"w.1": _row([_A, _C, _D], 6, "windows")})))
    assert any("tests/test_c.py::test_one is excluded on windows and w.1 names it" in f for f in found), found


def test_an_exclusion_added_without_the_count_or_without_a_reason_or_matching_nothing_is_red():
    more = dict(_EXCLUDED, **{_A + "::test_one": (("linux", "windows"), "because")})
    found = accounting_problems(**_fake(excluded=more))
    assert any("the count says 2" in f for f in found), found
    assert accounting_problems(**_fake(excluded=dict(_EXCLUDED, **{_C: (("windows",), " ")}))) != []
    found = accounting_problems(**_fake(excluded=dict(_EXCLUDED, **{"tests/test_gone.py": (("linux",), "gone")}), excluded_count=3))
    assert any("tests/test_gone.py is excluded and nothing collected" in f for f in found), found
    found = accounting_problems(**_fake(excluded=dict(_EXCLUDED, **{_C: (("macos",), "x")})))
    assert any("not systems of the partition" in f for f in found), found


def test_a_row_that_names_a_file_with_no_collected_test_is_red():
    found = accounting_problems(**_fake(rows=_rows_fake(**{"l.2": _row([_C, "tests/test_gone.py"], 1, "linux")})))
    assert any("tests/test_gone.py has no test collected" in f for f in found), found
    found = accounting_problems(**_fake(rows=_rows_fake(**{"l.2": _row([_C, _A + "::test_nothing"], 1, "linux")})))
    assert any("test_nothing has no test collected" in f for f in found), found


def test_a_parameter_a_folder_or_an_option_is_red():
    for entry in ("tests", "tests/test_a.py::test_two[x]", "--deselect=tests/test_a.py::test_one", "-k", "tests/test_a.py::T::test_one::deeper"):
        found = accounting_problems(**_fake(rows=_rows_fake(**{"l.2": _row([_C, entry], 1, "linux")})))
        assert any("is not a file of tests/" in f for f in found), (entry, found)


def test_entries_that_are_not_sorted_or_are_repeated_are_red():
    found = accounting_problems(**_fake(rows=_rows_fake(**{"l.1": _row([_D, _A, _B + "::test_one"], 6, "linux")})))
    assert found == ["l.1: the entries are not sorted and unique"], found
    found = accounting_problems(**_fake(rows=_rows_fake(**{"l.1": _row([_A, _A, _B + "::test_one", _D], 6, "linux")})))
    assert any("not sorted and unique" in f for f in found), found


def test_a_minimum_that_is_not_the_count_is_red():
    found = accounting_problems(**_fake(rows=_rows_fake(**{"w.2": _row([_B], 3, "windows")})))
    assert found == ["w.2: min_tests is 3 and the row covers 2 collected test(s)"], found
    found = accounting_problems(**_fake(rows=_rows_fake(**{"w.1": _row([_A, _D], 4, "windows")})))
    assert found == ["w.1: min_tests is 4 and the row covers 5 collected test(s)"], found


def test_a_control_a_row_that_is_not_that_file_or_a_file_in_no_partition_row_is_red():
    found = accounting_problems(**_fake(rows=_rows_fake(ctl=_row([_A], 3, "windows"))))
    assert any("ctl must be exactly tests/test_ctl.py" in f for f in found), found
    found = accounting_problems(**_fake(rows=_rows_fake(ctl=_row([_D], 3, "windows"))))
    assert found == ["ctl: min_tests is 3 and the file has 2 collected test(s)"], found
    # the Control+A file in another row of Windows is as good as in the first: what is refused is a Windows partition that does not hold it
    rows = _rows_fake(**{"w.1": _row([_A], 3, "windows"), "w.2": _row([_B, _D], 4, "windows")})
    assert accounting_problems(**_fake(rows=rows)) == []
    rows = _rows_fake(**{"w.1": _row([_A], 3, "windows")})
    found = accounting_problems(**_fake(rows=rows))
    assert any("has a test no row of windows names" in f for f in found), found


# --- the parts of the dual-stack matrix: the `part` list of each job is the numbering of the rows of its system -----------------------------------
E2E_YML = ROOT / ".github" / "workflows" / "e2e.yml"
DUALSTACK_JOBS = {"linux": "e2e-dualstack-linux", "windows": "e2e-dualstack-windows"}
#: The list each job runs its rows through: Windows one part to a job, Linux a pair of parts (one for each prefix of ``DUALSTACK_PREFIXES``).
DUALSTACK_LIST = {"linux": "pair", "windows": "part"}


def _job_text(text, name):
    """The text of one job of e2e.yml, from its header to the next job."""
    import re

    start = text.index("\n  %s:\n" % name)
    following = re.search(r"\n  [A-Za-z0-9_-]+:[ ]*\n", text[start + 1:])
    return text[start:start + 1 + following.start()] if following else text[start:]


def _row_numbers(ids, system):
    prefix = "wrapper.e2e.dualstack.%s." % system
    return sorted(int(i[len(prefix):]) for i in ids if i.startswith(prefix))


#: How a Linux job numbers the parts of its pair from its prefixes: ``set -- $DUALSTACK_PREFIXES``, ``PER_JOB=$#``, and for each prefix ``SLOT`` 1, 2, ... this expression.
LINUX_PART_OF_THE_PAIR = "PART=$(( (PAIR - 1) * PER_JOB + SLOT ))"
LINUX_COUNT_OF_PARTS = 'print("DUALSTACK_PARTS=%d" % (len(rows) * len(os.environ["DUALSTACK_PREFIXES"].split())))'


def parts_of_the_pair(pair, per_job):
    """The parts the job of ``pair`` runs, by the expression of the workflow (read from it, and evaluated here with the numbers of the job)."""
    import re

    expression = re.fullmatch(r"PART=\$\(\( (.*) \)\)", LINUX_PART_OF_THE_PAIR).group(1)
    assert re.fullmatch(r"[A-Z_ ()+*\-0-9]+", expression), expression
    return [eval(expression, {"__builtins__": {}}, {"PAIR": pair, "PER_JOB": per_job, "SLOT": slot}) for slot in range(1, per_job + 1)]  # noqa: S307  (the expression above, checked to be arithmetic)


def dualstack_part_problems(text, ids):
    import re

    out = []
    for system, job in DUALSTACK_JOBS.items():
        body = _job_text(text, job)
        name = DUALSTACK_LIST[system]
        listed = re.findall(r"^\s+%s: \[([0-9, ]*)\]\s*$" % name, body, re.M)
        if len(listed) != 1:
            out.append("%s: expected one `%s: [...]` list, found %d" % (job, name, len(listed)))
            continue
        numbers = [int(x) for x in listed[0].split(",") if x.strip()]
        rows = _row_numbers(ids, system)
        if not rows or rows != list(range(1, len(rows) + 1)):
            out.append("%s: the rows wrapper.e2e.dualstack.%s.* are numbered %r, not 1..n" % (job, system, rows))
        if numbers != rows:
            out.append("%s: %s is %r and the rows of %s are numbered %r" % (job, name, numbers, system, rows))
        if "DUALSTACK_PARTS=" not in body or "ci/required-suites.json" not in body:
            out.append("%s: no step counts the rows of the registry" % job)
        for m in re.finditer(r"DUALSTACK_PART=\"[^\"]*\"", body):
            if system == "windows" and not re.fullmatch(r'DUALSTACK_PART="\$\{\{ matrix\.part \}\}/\$DUALSTACK_PARTS"', m.group(0)):
                out.append("%s: %s writes the number of parts by hand" % (job, m.group(0)))
            if system == "linux" and m.group(0) != 'DUALSTACK_PART="$PART/$DUALSTACK_PARTS"':
                out.append("%s: %s writes the number of parts by hand" % (job, m.group(0)))
        if system == "linux":
            out += linux_pair_problems(body, rows)
    return out


def dualstack_prefixes(body):
    """The prefixes the job names in ``DUALSTACK_PREFIXES``, in order (None when it names none)."""
    import re

    found = re.findall(r'^\s+DUALSTACK_PREFIXES: "([^"]*)"\s*$', body, re.M)
    return found[0].split() if len(found) == 1 else None


def linux_pair_problems(body, rows):
    """What the Linux job owes the labs it runs side by side: valid prefixes, none twice, one lab and one cleanup for each of them, a count of parts that is the rows times the prefixes, and the
    parts of the pairs that are the parts 1..N once each."""
    import re
    import _dualstack_lab as lab

    out = []
    prefixes = dualstack_prefixes(body)
    if prefixes is None:
        return ["e2e-dualstack-linux: expected one DUALSTACK_PREFIXES: \"...\" in the env of the job"]
    for prefix in prefixes:
        if not lab.PREFIX_PATTERN.fullmatch(prefix):
            out.append("e2e-dualstack-linux: the prefix %r is not one of [a-z0-9]{1,4}" % prefix)
    if len(set(prefixes)) != len(prefixes) or len(prefixes) < 1:
        out.append("e2e-dualstack-linux: the prefixes %r are not distinct" % prefixes)
    for needle, why in ((LINUX_COUNT_OF_PARTS, "the count of parts is the rows times the prefixes"), ("set -- $DUALSTACK_PREFIXES", "the parts of a job are one for each prefix"),
                        ("PER_JOB=$#", "the parts of a job are one for each prefix"), (LINUX_PART_OF_THE_PAIR, "the part of a slot of a pair"),
                        ('DUALSTACK_NS_PREFIX="$PREFIX"', "each part has the prefix of its slot"), ('cleanup --prefix "$PREFIX"', "each lab is torn down by its prefix"),
                        ("--basetemp=", "each part has a folder of work of its own"), ("GEOIP_USED_OUT=", "each part has a GeoIP record of its own"),
                        ('dualstack-report/part-$PART', "each part has a report folder of its own"), ('dualstack-e2e-$PART.xml', "each part has a junit of its own")):
        if needle not in body:
            out.append("e2e-dualstack-linux: %r is not in the job (%s)" % (needle, why))
    for line in re.findall(r"^.*(?:DUALSTACK_NS_PREFIX=|--prefix )(?!\"\$PREFIX\").*$", body, re.M):
        out.append("e2e-dualstack-linux: a prefix written by hand: %s" % line.strip())
    if rows == list(range(1, len(rows) + 1)) and prefixes:
        every = sorted(part for pair in rows for part in parts_of_the_pair(pair, len(prefixes)))
        if every != list(range(1, len(rows) * len(prefixes) + 1)):
            out.append("e2e-dualstack-linux: the parts of the pairs %r are not 1..%d once each" % (every, len(rows) * len(prefixes)))
    return out


def _ids():
    import json

    return [r["id"] for r in json.loads(REQUIRED.read_text(encoding="utf-8"))]


def test_the_parts_of_each_dualstack_job_are_the_rows_of_its_system():
    assert dualstack_part_problems(E2E_YML.read_text(encoding="utf-8"), _ids()) == []


_FAKE_LINUX_JOB = """
  e2e-dualstack-linux:
    env:
      DUALSTACK_PREFIXES: "{prefixes}"
    strategy:
      matrix:
        pair: {pairs}
    steps:
      - run: python -c "open('ci/required-suites.json')" >> "$GITHUB_ENV"  # DUALSTACK_PARTS=
      - run: print("DUALSTACK_PARTS=%d" % (len(rows) * len(os.environ["DUALSTACK_PREFIXES"].split())))
      - run: |
          set -- $DUALSTACK_PREFIXES
          PER_JOB=$#
          PART=$(( (PAIR - 1) * PER_JOB + SLOT ))
          mkdir dualstack-report/part-$PART
          sudo env DUALSTACK_NS_PREFIX="$PREFIX" DUALSTACK_PART="$PART/{den}" GEOIP_USED_OUT=x pytest --basetemp=/tmp/work-$PREFIX --junitxml=dualstack-e2e-$PART.xml
      - run: dualstack_probe.py cleanup --prefix "$PREFIX"
"""
_FAKE_WINDOWS_JOB = """
  e2e-dualstack-windows:
    strategy:
      matrix:
        part: {parts}
    steps:
      - run: python -c "open('ci/required-suites.json')" >> "$GITHUB_ENV"  # DUALSTACK_PARTS=
      - run: DUALSTACK_PART="${{{{ matrix.part }}}}/{den}" pytest
"""
_FAKE_IDS = ["wrapper.e2e.dualstack.linux.%d" % i for i in (1, 2, 3)] + ["wrapper.e2e.dualstack.windows.%d" % i for i in (1, 2)]


def _fake_text(lin="[1, 2, 3]", win="[1, 2]", den="$DUALSTACK_PARTS", prefixes="d1 d2", linux_job=_FAKE_LINUX_JOB):
    return (linux_job.format(pairs=lin, den=den, prefixes=prefixes) + _FAKE_WINDOWS_JOB.format(parts=win, den=den) + "\n  next-job:\n    steps: []\n")


def test_the_fake_workflow_is_green():
    assert dualstack_part_problems(_fake_text(), _FAKE_IDS) == []


def test_a_part_list_that_differs_from_the_rows_is_red():
    found = dualstack_part_problems(_fake_text(lin="[1, 2]"), _FAKE_IDS)
    assert found == ["e2e-dualstack-linux: pair is [1, 2] and the rows of linux are numbered [1, 2, 3]"], found
    found = dualstack_part_problems(_fake_text(win="[1, 2, 3]"), _FAKE_IDS)
    assert found == ["e2e-dualstack-windows: part is [1, 2, 3] and the rows of windows are numbered [1, 2]"], found
    found = dualstack_part_problems(_fake_text(), _FAKE_IDS + ["wrapper.e2e.dualstack.linux.4"])
    assert found == ["e2e-dualstack-linux: pair is [1, 2, 3] and the rows of linux are numbered [1, 2, 3, 4]"], found


def test_rows_that_are_not_numbered_from_one_without_a_gap_are_red():
    ids = [i for i in _FAKE_IDS if not i.endswith("linux.2")]
    found = dualstack_part_problems(_fake_text(lin="[1, 3]"), ids)
    assert found == ["e2e-dualstack-linux: the rows wrapper.e2e.dualstack.linux.* are numbered [1, 3], not 1..n"], found


def test_a_number_of_parts_written_by_hand_is_red():
    found = dualstack_part_problems(_fake_text(den="8"), _FAKE_IDS)
    assert len(found) == 2 and all("writes the number of parts by hand" in f for f in found), found


def test_the_prefixes_of_the_labs_of_a_job_are_valid_and_distinct():
    found = dualstack_part_problems(_fake_text(prefixes="d1 D2"), _FAKE_IDS)
    assert found == ["e2e-dualstack-linux: the prefix 'D2' is not one of [a-z0-9]{1,4}"], found
    found = dualstack_part_problems(_fake_text(prefixes="d1 d12345"), _FAKE_IDS)
    assert found == ["e2e-dualstack-linux: the prefix 'd12345' is not one of [a-z0-9]{1,4}"], found
    found = dualstack_part_problems(_fake_text(prefixes="d1 d1"), _FAKE_IDS)
    assert found == ["e2e-dualstack-linux: the prefixes ['d1', 'd1'] are not distinct"], found
    found = dualstack_part_problems(_fake_text(prefixes="d-1"), _FAKE_IDS)
    assert found == ["e2e-dualstack-linux: the prefix 'd-1' is not one of [a-z0-9]{1,4}"], found


def test_a_prefix_written_by_hand_or_a_lab_without_its_own_folders_is_red():
    by_hand = _FAKE_LINUX_JOB.replace('DUALSTACK_NS_PREFIX="$PREFIX"', 'DUALSTACK_NS_PREFIX="d1"')
    found = dualstack_part_problems(_fake_text(linux_job=by_hand), _FAKE_IDS)
    assert any("a prefix written by hand" in f for f in found) and any("each part has the prefix of its slot" in f for f in found), found
    for needle, why in (("--basetemp=/tmp/work-$PREFIX", "a folder of work of its own"), ("GEOIP_USED_OUT=x", "a GeoIP record of its own"),
                        ("dualstack-e2e-$PART.xml", "a junit of its own"), ('cleanup --prefix "$PREFIX"', "torn down by its prefix")):
        found = dualstack_part_problems(_fake_text(linux_job=_FAKE_LINUX_JOB.replace(needle, "nothing")), _FAKE_IDS)
        assert any(why in f for f in found), (needle, found)


def test_a_count_of_parts_that_is_not_the_rows_times_the_prefixes_is_red():
    wrong = _FAKE_LINUX_JOB.replace('len(rows) * len(os.environ["DUALSTACK_PREFIXES"].split())', "len(rows)")
    found = dualstack_part_problems(_fake_text(linux_job=wrong), _FAKE_IDS)
    assert any("the count of parts is the rows times the prefixes" in f for f in found), found


def test_the_pairs_of_a_job_run_the_parts_one_to_n_once_each():
    """The expression of the workflow, evaluated: the pairs 1..rows with the prefixes of the job make the parts 1..rows*prefixes, every part in one pair only (two labs never run the same part)."""
    for rows, per_job in ((1, 1), (3, 2), (4, 2), (4, 3)):
        parts = [part for pair in range(1, rows + 1) for part in parts_of_the_pair(pair, per_job)]
        assert sorted(parts) == list(range(1, rows * per_job + 1)), (rows, per_job, parts)
    assert parts_of_the_pair(3, 2) == [5, 6]


def test_a_workflow_whose_pair_runs_a_part_twice_is_red():
    wrong = _FAKE_LINUX_JOB.replace("PART=$(( (PAIR - 1) * PER_JOB + SLOT ))", "PART=$(( PAIR + SLOT ))")
    found = dualstack_part_problems(_fake_text(linux_job=wrong), _FAKE_IDS)
    assert any("the part of a slot of a pair" in f for f in found), found


def test_a_linux_row_counts_the_tests_of_all_the_parts_of_its_job():
    """The row of Linux holds the tests of the junits of the parts its job runs (the same three of each part as a row of Windows): the min_tests of a Linux row is the one of a Windows row
    times the prefixes of the job, and every Linux row is exact, so the in-job check (the junits of the parts make the row's count) and the row say the same."""
    import json
    import re

    rows = {r["id"]: r for r in json.loads(REQUIRED.read_text(encoding="utf-8")) if r["id"].startswith("wrapper.e2e.dualstack.")}
    prefixes = dualstack_prefixes(_job_text(E2E_YML.read_text(encoding="utf-8"), DUALSTACK_JOBS["linux"]))
    assert prefixes
    per_part = {r["min_tests"] for i, r in rows.items() if ".windows." in i}
    assert len(per_part) == 1, per_part
    for i, row in rows.items():
        if ".linux." in i:
            assert row["min_tests"] == next(iter(per_part)) * len(prefixes) and row["exact"] is True, (i, row["min_tests"], len(prefixes))
            n = int(i.rsplit(".", 1)[1])
            assert re.search(r"Parts %d and %d of %d" % (2 * n - 1, 2 * n, len(prefixes) * sum(".linux." in k for k in rows)), row["note"]), i
