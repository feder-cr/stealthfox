"""The network A/B oracle's declared differences (ci/ab-network-expected.json): a difference a release is known to make, as narrow as what it explains.

The gate's run 48257879159 (job 148231282064, ``gate / wrapper.e2e.ab_network-linux-x86_64``) was red on 1150 leaves, all of one kind, on journey step 10 and on every seed: each GET of the
tab that step opens ends, on the published set, with the two headers ``Pragma: no-cache`` and ``Cache-Control: no-cache`` and the candidate's same request does not have them (the context
route no longer disables the cache). The judge had no way to say that a difference is intended: only the A/A's noise was excused. Here the pair of transcripts is built the same way, small and
synthetic, and the judge is held to what the declaration says and nothing more: the extra trailing headers and their names in the header order are explained, on the listed os and steps,
in the A/B only; any other difference in the same request, the pair on a step or an os that is not listed, a malformed file and an entry that explains nothing are red.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_ab_network as ab  # noqa: E402

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
PAIR = [["Pragma", "no-cache"], ["Cache-Control", "no-cache"]]
BASE = [["Host", "journey-a.test:A"], ["User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:159.0) Gecko/20100101 Firefox/159.0"], ["Accept", "*/*"],
        ["Accept-Language", "en-US,en;q=0.9"], ["Accept-Encoding", "gzip, deflate"], ["Referer", "http://journey-a.test:A/"], ["Connection", "keep-alive"], ["Priority", "u=4"]]
SEEDS = ("0", "2")
STEPS = ("09", "10")


def entry(**changes):
    row = {"id": "route-keeps-the-cache", "os": ["linux", "windows"], "steps": ["10"], "published_trailing_headers": copy.deepcopy(PAIR),
           "reason": "a context route no longer disables the cache", "source": "wrapper#649"}
    row.update(changes)
    return row


def request(headers, count=1):
    return {"count": count, "body_length": 0, "headers": copy.deepcopy(headers), "name_orders": [",".join(h[0] for h in headers)]}


def transcript(label, pair_on=(), platform="linux", steps=STEPS, seeds=SEEDS):
    """A transcript with a request of each kind in each step: two GETs and a POST (a POST has no pair on any side, as in the run). ``pair_on`` is the steps whose GETs carry the pair."""
    def step(number):
        tail = PAIR if number in pair_on else []
        return {"name": "step " + number, "ok": True,
                "requests": {"GET A/hold?id=sf<TOK>0": request(BASE + tail), "GET O/r?kind=js&id=ads0": request(BASE + tail), "POST A/beacon?src=load&n=1": request(BASE)}}
    return {"format": ab.FORMAT, "label": label, "platform": platform,
            "seeds": {s: {"journey": {"steps": {n: step(n) for n in steps}}, "lab": {"direct": {"witness_tcp": []}}} for s in seeds}}


def compare(a, b, declared=None):
    """The A/B of the oracle; ``declared`` is given only when there is one, so the same call runs on the oracle as it was before the entries existed."""
    extra = {} if declared is None else {"declared": declared}
    return ab.compare_transcripts(a, b, [], 0, "firefox-72", "candidate", **extra)


def the_run():
    return transcript("firefox-72", pair_on=("10",)), transcript("candidate")


GETS = 2 * len(SEEDS)  # the GETs of step 10 over the seeds
LEAVES = GETS * 5  # per GET: two headers of two leaves each (name, value) and one header order


# -
# The case of the run.

def test_the_pair_of_the_run_is_red_without_the_declaration():
    a, b = the_run()
    report = compare(a, b)
    assert report["verdict"] == "red"
    assert len(report["differences"]) == LEAVES and report["declared"] == []
    assert {d["path"].split("/")[4] for d in report["differences"]} == {"10"}
    assert "seeds/0/journey/steps/10/requests/GET A/hold?id=sf<TOK>0/headers/8/0" in {d["path"] for d in report["differences"]}


def test_the_pair_of_the_run_is_green_with_the_declaration_and_is_reported_by_id():
    a, b = the_run()
    without = compare(a, b)
    report = compare(a, b, [entry()])
    assert report["verdict"] == "green", report["problems"]
    assert report["differences"] == [] and report["stale_declared"] == [] and report["problems"] == []
    assert report["declared"] == [{"id": "route-keeps-the-cache", "requests": GETS, "leaves": LEAVES}]
    assert report["leaves"] == without["leaves"], "the leaves a declaration explains were compared: the floor counts them"


def test_the_report_and_the_diff_file_say_what_was_declared(tmp_path, capsys):
    a, b = the_run()
    pa, pb, declared = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "expected.json"
    ab.write_json(pa, a)
    ab.write_json(pb, b)
    declared.write_text(json.dumps({"format": ab.DECLARED_FORMAT, "declared": [entry()]}), encoding="utf-8")
    volatile = tmp_path / "volatile.json"
    volatile.write_text(json.dumps({"format": ab.VOLATILE_FORMAT, "entries": []}), encoding="utf-8")
    code = ab.main(["compare", str(pa), str(pb), "--volatile", str(volatile), "--declared", str(declared), "--out", str(tmp_path / "diff.json")])
    assert code == 0
    diff = json.loads((tmp_path / "diff.json").read_text(encoding="utf-8"))
    assert diff["verdict"] == "green" and diff["declared"] == [{"id": "route-keeps-the-cache", "requests": GETS, "leaves": LEAVES}] and diff["stale_declared"] == []
    assert "DECLARED route-keeps-the-cache: %d leaves of %d requests" % (LEAVES, GETS) in capsys.readouterr().out


def test_a_declared_pair_is_explained_on_both_systems_and_only_on_those_the_entry_names():
    a, b = transcript("firefox-72", ("10",), platform="win32"), transcript("candidate", platform="win32")
    assert compare(a, b, [entry()])["verdict"] == "green"
    only_linux = [entry(os=["linux"])]
    report = compare(a, b, only_linux)
    assert report["verdict"] == "red" and len(report["differences"]) == LEAVES and report["declared"] == [] and report["stale_declared"] == [], "an entry of another os is not applied and not judged"
    assert compare(*the_run(), only_linux)["verdict"] == "green"


# -
# Narrow: everything else in the same request is red.

def test_another_changed_header_in_a_request_of_step_10_is_red_and_that_request_is_not_declared_at_all():
    a, b = the_run()
    b["seeds"]["0"]["journey"]["steps"]["10"]["requests"]["GET A/hold?id=sf<TOK>0"]["headers"][2][1] = "text/html"
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red"
    paths = [d["path"] for d in report["differences"]]
    assert "seeds/0/journey/steps/10/requests/GET A/hold?id=sf<TOK>0/headers/2/1" in paths, "the changed value is a difference"
    assert any(p.startswith("seeds/0/journey/steps/10/requests/GET A/hold?id=sf<TOK>0/headers/8/") for p in paths), "the pair of that request stays red with it: the request is not as declared"
    assert report["declared"] == [{"id": "route-keeps-the-cache", "requests": GETS - 1, "leaves": LEAVES - 5}], "the other requests are still declared"
    near = [p for p in report["problems"] if p.startswith("seed 0, journey step 10, GET A/hold?id=sf<TOK>0:")]
    assert len(near) == 1 and "'route-keeps-the-cache'" in near[0] and "Pragma: no-cache, Cache-Control: no-cache" in near[0] and "not the candidate's headers followed by" in near[0]


@pytest.mark.parametrize("published_tail,why", [
    ([["Pragma", "no-cache"], ["Cache-Control", "max-age=0"]], "ends with"),
    ([["Cache-Control", "no-cache"], ["Pragma", "no-cache"]], "ends with"),
    ([["Pragma", "no-cache"]], "not the candidate's headers followed by"),
    ([["Pragma", "no-cache"], ["Cache-Control", "no-cache"], ["X-Extra", "1"]], "not the candidate's headers followed by"),
])
def test_a_pair_that_is_not_exactly_the_declared_one_in_that_order_is_red(published_tail, why):
    a, b = the_run()
    for step in a["seeds"]["0"]["journey"]["steps"].values():
        for name, req in step["requests"].items():
            if name.startswith("GET A/hold") and req["headers"] != BASE:
                req.update(request(BASE + published_tail))
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red"
    assert any(why in p for p in report["problems"] if p.startswith("seed 0, journey step 10, GET A/hold")), report["problems"][:3]
    assert any(d["path"].startswith("seeds/0/journey/steps/10/requests/GET A/hold?id=sf<TOK>0/headers/") for d in report["differences"])


def test_the_published_order_must_be_the_candidates_plus_the_names():
    a, b = the_run()
    a["seeds"]["2"]["journey"]["steps"]["10"]["requests"]["GET O/r?kind=js&id=ads0"]["name_orders"] = ["Host,Pragma,Cache-Control,User-Agent"]
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red"
    assert [d["path"] for d in report["differences"] if "GET O/r?kind=js&id=ads0" in d["path"] and d["path"].startswith("seeds/2/")] != []
    assert any("header order" in p for p in report["problems"])


def test_the_count_and_the_body_length_of_a_declared_request_are_still_compared():
    a, b = the_run()
    b["seeds"]["0"]["journey"]["steps"]["10"]["requests"]["GET A/hold?id=sf<TOK>0"]["count"] = 2
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red"
    assert [d["path"] for d in report["differences"]] == ["seeds/0/journey/steps/10/requests/GET A/hold?id=sf<TOK>0/count"]
    assert report["declared"][0]["requests"] == GETS


def test_a_request_the_candidate_does_not_make_is_not_explained():
    a, b = the_run()
    del b["seeds"]["0"]["journey"]["steps"]["10"]["requests"]["GET A/hold?id=sf<TOK>0"]
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red"
    assert any(d["path"].startswith("seeds/0/journey/steps/10/requests/GET A/hold?id=sf<TOK>0/") for d in report["differences"])
    assert report["declared"][0]["requests"] == GETS - 1


# -
# Narrow: the step and the os.

def test_the_same_pair_on_a_step_the_entry_does_not_name_is_red():
    a, b = transcript("firefox-72", pair_on=("09", "10")), transcript("candidate")
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red"
    assert {d["path"].split("/")[4] for d in report["differences"]} == {"09"} and len(report["differences"]) == LEAVES
    assert report["declared"] == [{"id": "route-keeps-the-cache", "requests": GETS, "leaves": LEAVES}]


def test_the_pair_on_step_9_alone_is_red_and_the_entry_for_step_10_is_stale():
    a, b = transcript("firefox-72", pair_on=("09",)), transcript("candidate")
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red" and len(report["differences"]) == LEAVES
    assert report["stale_declared"] == ["route-keeps-the-cache"] and any("stale" in p for p in report["problems"])


def test_an_entry_names_each_of_its_steps():
    a, b = transcript("firefox-72", pair_on=("09", "10")), transcript("candidate")
    report = compare(a, b, [entry(steps=["09", "10"])])
    assert report["verdict"] == "green" and report["declared"] == [{"id": "route-keeps-the-cache", "requests": 2 * GETS, "leaves": 2 * LEAVES}]


# -
# Stale.

def test_an_entry_that_explains_nothing_in_a_run_it_applies_to_is_red_and_says_remove_it():
    a, b = transcript("firefox-72"), transcript("candidate")  # the published set carries the change: the two sides agree
    report = compare(a, b, [entry()])
    assert report["verdict"] == "red" and report["differences"] == [] and report["declared"] == [] and report["stale_declared"] == ["route-keeps-the-cache"]
    (problem,) = report["problems"]
    assert "'route-keeps-the-cache'" in problem and "stale, remove it from ci/ab-network-expected.json" in problem and "10" in problem
    assert compare(a, b)["verdict"] == "green", "without the entry the same run is green"


def test_an_entry_is_not_judged_in_a_run_that_did_not_walk_its_step_or_its_os():
    short = transcript("firefox-72", steps=("09",)), transcript("candidate", steps=("09",))
    assert compare(*short, [entry()])["verdict"] == "green" and compare(*short, [entry()])["stale_declared"] == []
    other = transcript("firefox-72", platform="win32"), transcript("candidate", platform="win32")
    report = compare(*other, [entry(os=["linux"])])
    assert report["verdict"] == "green" and report["stale_declared"] == []
    unknown = transcript("firefox-72", platform="darwin"), transcript("candidate", platform="darwin")
    assert compare(*unknown, [entry()])["verdict"] == "green"


# -
# The A/A.

def test_the_a_a_never_applies_a_declaration(tmp_path):
    a, b = the_run()
    pa, pb = tmp_path / "a.json", tmp_path / "b.json"
    ab.write_json(pa, a)
    ab.write_json(pb, b)
    declared = tmp_path / "expected.json"
    declared.write_text(json.dumps({"format": ab.DECLARED_FORMAT, "declared": [entry()]}), encoding="utf-8")
    report = ab.compare_files(pa, pb, None, 0, _empty_volatile(tmp_path), control=True, declared_path=declared)
    assert report["verdict"] == "red" and len(report["differences"]) == LEAVES and report["declared"] == [] and report["stale_declared"] == []
    # an entry that would be stale in an A/B is nothing in the A/A: the engine against itself is equal and green
    same = tmp_path / "same.json"
    ab.write_json(same, transcript("firefox-72-again"))
    pc = tmp_path / "c.json"
    ab.write_json(pc, transcript("firefox-72"))
    quiet = ab.compare_files(pc, same, None, 0, _empty_volatile(tmp_path), control=True, declared_path=declared)
    assert quiet["verdict"] == "green" and quiet["stale_declared"] == [] and quiet["declared"] == []
    assert ab.main(["compare", str(pa), str(pb), "--volatile", str(_empty_volatile(tmp_path)), "--declared", str(declared), "--a-a"]) == 2


def _empty_volatile(tmp_path):
    path = tmp_path / "volatile.json"
    path.write_text(json.dumps({"format": ab.VOLATILE_FORMAT, "entries": []}), encoding="utf-8")
    return path


def test_the_a_b_of_the_files_applies_the_declaration_and_the_exit_code_follows(tmp_path):
    a, b = the_run()
    pa, pb = tmp_path / "a.json", tmp_path / "b.json"
    ab.write_json(pa, a)
    ab.write_json(pb, b)
    declared = tmp_path / "expected.json"
    declared.write_text(json.dumps({"format": ab.DECLARED_FORMAT, "declared": [entry()]}), encoding="utf-8")
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"format": ab.DECLARED_FORMAT, "declared": []}), encoding="utf-8")
    base = ["compare", str(pa), str(pb), "--volatile", str(_empty_volatile(tmp_path))]
    assert ab.main(base + ["--declared", str(declared)]) == 0
    assert ab.main(base + ["--declared", str(empty)]) == 1
    same = tmp_path / "same.json"
    ab.write_json(same, transcript("firefox-72"))
    assert ab.main(["compare", str(same), str(pb), "--volatile", str(_empty_volatile(tmp_path)), "--declared", str(declared)]) == 1, "an entry the run does not show is red"


# -
# The file.

def test_the_shipped_file_loads_and_declares_the_case_of_the_run_and_nothing_else():
    rows = ab.load_declared()
    assert [r["id"] for r in rows] == ["route-keeps-the-cache-on-the-partner-tab"]
    (row,) = rows
    assert row["os"] == ["linux", "windows"] and row["steps"] == ["10"] and row["published_trailing_headers"] == PAIR
    assert "48257879159" in row["source"] and "148231282064" in row["source"] and "bb414027" in row["source"]
    assert json.loads((ROOT / "ci" / "ab-network-expected.json").read_text(encoding="utf-8"))["format"] == "ab-network-expected/1"


def test_the_shipped_entry_explains_the_pair_of_the_run_and_the_journey_still_routes_its_context():
    a, b = the_run()
    assert compare(a, b, ab.load_declared())["verdict"] == "green"
    # the cause the entry names is in the journey: a context route installed before the first page, and a step that opens a tab of that context
    driver = (ROOT / "tests" / "fakeweb" / "profile_p4.py").read_text(encoding="utf-8")
    drive = driver[driver.index("def drive("):]
    assert drive.index("install_route(context)") < drive.index("context.new_page()")
    assert "self.ctx.expect_page()" in driver[driver.index("def s10_blank_tab"):driver.index("def s11_download")]


@pytest.mark.parametrize("document,word", [
    ({"format": "ab-network-expected/2", "declared": []}, "ab-network-expected/1"),
    ({"format": ab.DECLARED_FORMAT}, "exactly format and declared"),
    ({"format": ab.DECLARED_FORMAT, "declared": [], "about": "x"}, "exactly format and declared"),
    ({"format": ab.DECLARED_FORMAT, "declared": [{k: v for k, v in entry().items() if k != "source"}]}, "exactly"),
    ({"format": ab.DECLARED_FORMAT, "declared": [dict(entry(), who="me")]}, "exactly"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(reason=" ")]}, "no reason"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(source="")]}, "no source"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(id="")]}, "no id"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(), entry()]}, "twice"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(os=["macos"])]}, "os"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(os=[])]}, "os"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(os="linux")]}, "os"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(steps=[])]}, "steps"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(steps=["10", "10"])]}, "steps"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(steps=["ten"])]}, "steps"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(steps=[10])]}, "steps"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(published_trailing_headers=[])]}, "published_trailing_headers"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(published_trailing_headers=[["Pragma"]])]}, "published_trailing_headers"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(published_trailing_headers=[["", "x"]])]}, "published_trailing_headers"),
    ({"format": ab.DECLARED_FORMAT, "declared": [entry(published_trailing_headers="Pragma: no-cache")]}, "published_trailing_headers"),
    ({"format": ab.DECLARED_FORMAT, "declared": ["route"]}, "exactly"),
])
def test_a_malformed_file_is_refused_with_the_entry_and_what_to_fix(tmp_path, document, word):
    path = tmp_path / "expected.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SystemExit) as refused:
        ab.load_declared(path)
    assert word in str(refused.value) and str(path) in str(refused.value)


def test_a_malformed_file_stops_the_a_b_before_the_runs(tmp_path, monkeypatch):
    path = tmp_path / "expected.json"
    path.write_text(json.dumps({"format": "other"}), encoding="utf-8")
    ran = []
    monkeypatch.setattr(ab, "published_engine", lambda *args: ran.append("published") or ("firefox", None, None))
    with pytest.raises(SystemExit):
        ab.main(["ab", "--out", str(tmp_path / "out"), "--candidate", "firefox", "--candidate-seal", "seal.json", "--declared", str(path)])
    assert ran == []
