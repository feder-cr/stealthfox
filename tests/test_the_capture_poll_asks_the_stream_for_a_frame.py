"""The capture test of test_webgl_noise_active.py asks the STREAM for a frame, as Firefox defines it.

Firefox defines `requestFrame` on CanvasCaptureMediaStream (dom/webidl/CanvasCaptureMediaStream.webidl) and its track has none (the
specification puts it on the track). The poll asked the track: `window.__track.requestFrame is not a function`, whenever the first look at
the video found no frame yet (1 run of 5 of the Linux e2e hunt 47889255064).
"""
import test_webgl_noise_active as capture


def test_the_capture_poll_asks_the_stream_for_a_frame_as_firefox_defines_it():
    assert "window.__stream = stream" in capture._CAPTURE_START_JS and "window.__stream.requestFrame()" in capture._CAPTURE_POLL_JS
    assert "__track" not in capture._CAPTURE_START_JS + capture._CAPTURE_POLL_JS
