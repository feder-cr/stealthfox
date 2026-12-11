"""The WebGL renderer a session declares is ONE value, whichever way a page reads it: its own document, a worker, an iframe of another site.

A site reads the unmasked renderer (``WEBGL_debug_renderer_info``, ``UNMASKED_RENDERER_WEBGL``) from more places than the canvas of its own
document: from a dedicated Worker that draws on an ``OffscreenCanvas('webgl')``, and from an iframe on another site, which with site isolation
runs in a content process of its own. Each of those reads is born in a different part of the engine (the document's context, the worker's
context, the other process's context), and the declared renderer reaches each one by its own road. A road that is missing there gives the
page the host's GPU (or another persona) in that one place only, and a site that asks twice, in the page and in a frame, reads two machines:
the loudest mismatch there is. The value is declared by the core (``zoom.stealth.webgl.renderer``) and every way of reading it has to give
that one value, the same in all of them.

Three reads with seed 1234, all made by the pages themselves (the top document sends them to itself with ``postMessage``; nothing depends
on how the driver reaches a frame):

- the top document, ``canvas.getContext('webgl')``;
- a dedicated Worker of the top document, ``new OffscreenCanvas(...).getContext('webgl')``;
- an iframe of ANOTHER SITE (``127.0.0.2`` under a top on ``127.0.0.1``: sites are told apart by host, never by port), run with site
  isolation (``fission.webContentIsolationStrategy=1``) and proved by the page itself to run in another process (the top's 10 ms timer ticks
  while the iframe spins; ``_fission_frames.other_process_proved``), so that the frame is not the top's own process under another name.

The iframe also draws in a Worker of its own: the same read, from the other process.

What each test says:

1. the three reads are present, non-empty, and equal to each other (an absence is not an agreement: two empty answers prove nothing);
2. that one value is the renderer the installed core declares for the seed (``translate_profile_to_prefs`` of ``generate_profile(seed=1234)``,
   what the launch writes), and not the host's: the test holds no renderer string, so it is the same test with the core as published and with the
   core that moves the renderer of the AMD integrated slot to another bucket. The page reads the declared name as the engine's ``SanitizeRenderer``
   gives it, which keeps the device and may rewrite what follows the Direct3D suffix, so the declared name up to its closing ``, D3D11)`` is
   what must open the read;
3. seed 1234 falls in slot 3 of the core's GPU pool, the AMD integrated device (a pool entry that names its own device): the test reads the pool
   and says so if the seeds or the pool move, because the comparison above is about that slot;
4. the iframe ran in a process of its own.

Not compared here: the vendor, the masked ``RENDERER`` and the numeric parameters (``test_webgl_declared_parameters_e2e.py`` and the fission
parity test read them); a different seed (``test_fission_identity_parity_e2e.py``).
"""
from __future__ import annotations

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _fission_frames import PROOF_SECONDS, Sites, other_process_proved, spin_trial, ticks_inside, wait_frame  # noqa: E402
from _waits import wait_until  # noqa: E402

pytestmark = pytest.mark.e2e

SEED = 1234

#: The slot of the core's GPU pool (index in ``_webgl_personas._gpu_pool()``) the seed falls in: the AMD integrated device.
SLOT = 3

#: Site isolation, passed explicitly so that the case keeps its meaning on the day the core writes another strategy by default
#: (``dom.ipc.processCount.webIsolated`` stays at its default of 1, which is one process per site).
ISOLATION_PREFS = {"fission.autostart": True, "fission.webContentIsolationStrategy": 1}

#: The ways of reading, in the order the test reports them.
WAYS = ("top_document", "top_worker", "frame_document", "frame_worker")

#: What every document does: reads the unmasked renderer on its own canvas and in a worker on an OffscreenCanvas, and sends both to the top.
#: The worker answers by message: the test waits for the condition, there is no timer in the page.
READ_JS = r"""
function readHere() {
  try {
    const gl = document.createElement('canvas').getContext('webgl');
    if (!gl) return {error: 'no webgl context'};
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    if (!ext) return {error: 'no WEBGL_debug_renderer_info'};
    return {renderer: String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL))};
  } catch (e) { return {error: 'error:' + e}; }
}
const WORKER_SRC = "onmessage = () => { try {" +
  "const gl = new OffscreenCanvas(32, 32).getContext('webgl');" +
  "if (!gl) { postMessage({error: 'no webgl context'}); return; }" +
  "const ext = gl.getExtension('WEBGL_debug_renderer_info');" +
  "if (!ext) { postMessage({error: 'no WEBGL_debug_renderer_info'}); return; }" +
  "postMessage({renderer: String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL))});" +
  "} catch (e) { postMessage({error: 'error:' + e}); } };";
function readInWorker() {
  return new Promise(resolve => {
    const w = new Worker(URL.createObjectURL(new Blob([WORKER_SRC])));
    w.onmessage = e => { w.terminate(); resolve(e.data); };
    w.onerror = e => { w.terminate(); resolve({error: 'worker error: ' + e.message}); };
    w.postMessage(1);
  });
}
async function report(name) {
  const out = {name: name, origin: location.origin, document: readHere(), worker: await readInWorker()};
  window.top.postMessage({renderer_reads: out}, '*');
}
"""


def _top_page(frame_url: str) -> bytes:
    """The top document: reads its own two ways, holds the iframe, and gathers what both documents report in ``window.__reads``."""
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>webgl renderer reads</title>"
        "<script>window.__reads = {}; window.__done = false;\n"
        "window.addEventListener('message', e => {\n"
        "  const r = e.data && e.data.renderer_reads;\n"
        "  if (!r) return;\n"
        "  window.__reads[r.name] = r;\n"
        "  window.__done = 'top' in window.__reads && 'frame' in window.__reads;\n"
        "});</script></head><body>"
        "<iframe id=\"other\" src=\"%s\" width=\"320\" height=\"120\"></iframe>"
        "<script>%s\nreport('top');</script></body></html>" % (frame_url, READ_JS)
    ).encode("utf-8")


def _frame_page() -> bytes:
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>webgl renderer reads, frame</title></head><body>"
        "<script>%s\nreport('frame');</script></body></html>" % READ_JS
    ).encode("utf-8")


def _declared_by_the_core() -> dict:
    """What the installed core declares for ``SEED``: the renderer the launch writes, the slot of its pool, and the pool entry."""
    from invisible_core import generate_profile, translate_profile_to_prefs
    from invisible_core._webgl_personas import _gpu_pool, select_persona

    prefs = translate_profile_to_prefs(generate_profile(seed=SEED), timezone="America/New_York")
    persona = select_persona(SEED)
    pool = _gpu_pool()
    return {"renderer": prefs["zoom.stealth.webgl.renderer"], "persona": persona, "pool": pool,
            "slot": pool.index(persona)}


@pytest.fixture(scope="module")
def run(firefox_binary):
    """One launch: what the four reads gave, and the spin trials that say where the iframe ran."""
    from invisible_playwright import InvisiblePlaywright

    with Sites() as sites:
        sites.route("C", "/frame", _frame_page())
        sites.route("A", "/", _top_page(sites.url("C", "/frame")))
        with InvisiblePlaywright(seed=SEED, binary_path=firefox_binary, humanize=False, headless=True,
                                 locale="en-US", timezone="America/New_York", extra_prefs=ISOLATION_PREFS) as browser:
            page = browser.new_context().new_page()
            page.goto(sites.url("A", "/"), wait_until="load", timeout=60_000)
            reported = wait_until(lambda: page.evaluate("() => window.__done"), 60, lambda: page.wait_for_timeout(200))
            reads = page.evaluate("() => window.__reads")
            trials = []
            if reported:
                frame = wait_frame(page, sites.origin["C"])
                # spins until one shows the top's ticks inside it (a healthy machine needs one), within the deadline
                end = time.monotonic() + PROOF_SECONDS
                while not other_process_proved(trials) and time.monotonic() < end:
                    trials.append(spin_trial(page.main_frame, frame))
    return {"reported": reported, "reads": reads, "trials": trials,
            "ways": {"top_document": reads.get("top", {}).get("document"), "top_worker": reads.get("top", {}).get("worker"),
                     "frame_document": reads.get("frame", {}).get("document"), "frame_worker": reads.get("frame", {}).get("worker")}}


def _renderer(answer):
    """The renderer an answer holds, or None for an absence (no answer, an error, an empty string)."""
    value = (answer or {}).get("renderer")
    return value if isinstance(value, str) and value else None


def _the_four_reads(run) -> dict:
    assert run["reported"], "the documents did not all report before the deadline: %r" % run["reads"]
    found = {way: _renderer(run["ways"][way]) for way in WAYS}
    absent = {way: run["ways"][way] for way in WAYS if found[way] is None}
    assert not absent, "a way of reading the unmasked renderer gave no renderer (an absence is not an agreement): %r" % absent
    return found


def test_seed_1234_falls_in_the_amd_integrated_slot_of_the_core_pool():
    """The comparison below is about this slot: if the seeds or the pool move, this says so."""
    core = _declared_by_the_core()
    entry = core["pool"][SLOT]
    assert core["slot"] == SLOT, (
        "seed %d falls in slot %d of the core's GPU pool, this test is about slot %d (renderer %r); the pool, with the renderers in slot order: %r"
        % (SEED, core["slot"], SLOT, core["renderer"], [e["renderer"] for e in core["pool"]]))
    assert core["persona"] == entry
    assert "AMD" in entry["vendor"] and entry["device"], (
        "slot %d is no longer an AMD integrated device (a pool entry with a device of its own): %r" % (SLOT, {k: entry[k] for k in ("renderer", "vendor", "device")}))
    assert core["renderer"] == entry["prefs"]["zoom.stealth.webgl.renderer"], (
        "the launch writes %r for seed %d, the persona of slot %d declares %r" % (core["renderer"], SEED, SLOT, entry["prefs"]["zoom.stealth.webgl.renderer"]))


def test_the_page_a_worker_and_a_frame_of_another_site_read_one_renderer(run):
    found = _the_four_reads(run)
    assert len(set(found.values())) == 1, "the unmasked renderer depends on where it is read: %r" % found


def test_that_one_renderer_is_the_one_the_core_declares(run):
    found = _the_four_reads(run)
    declared = _declared_by_the_core()["renderer"]
    # the name the page reads opens with the declared one up to its closing Direct3D suffix (the engine may rewrite what follows it)
    opening = declared[:-len(", D3D11)")] if declared.endswith(", D3D11)") else declared
    wrong = {way: value for way, value in found.items() if not value.startswith(opening)}
    assert not wrong, "the core declares %r for seed %d, and these ways read something else: %r (all four: %r)" % (declared, SEED, wrong, found)


def test_the_iframe_of_the_other_site_runs_in_a_process_of_its_own(run):
    """The precondition of the third read: read from the page, with no help from the driver."""
    trials = run["trials"]
    seen = [(ticks_inside(ticks, spun), len(ticks), (spun[1] - spun[0]) if spun else None) for ticks, spun in trials]
    assert other_process_proved(trials), (
        "with site isolation the iframe on another site should run in a process of its own, so the top's timer should tick inside its spin; in %d spins it never did "
        "(ticks inside, ticks in all, spin ms): %r" % (len(trials), seen))
