"""Desktop adapter regressions run headless (no display, Pi, UART or webcam)."""
from copy import deepcopy
import time

import cv2
import numpy as np
import pytest

from small_item_classifier.config import load_config
from small_item_classifier.desktop import CaptureWorker, parse_roi
from small_item_classifier.desktop_core import (
    DesktopProcessor, SourceSpec, open_source,
)
from small_item_classifier.runtime import classify_frame, make_classifier


def sample():
    rgb = np.full((480, 640, 3), 246, dtype=np.uint8)
    rgb[224:252, 313:326] = (255, 0, 0)
    return rgb


def test_still_source_decodes_bgr_as_rgb_and_returns_copies(tmp_path):
    target = tmp_path / "red.png"
    original = sample()
    assert cv2.imwrite(str(target), cv2.cvtColor(original, cv2.COLOR_RGB2BGR))
    src = open_source(SourceSpec("image", str(target)))
    try:
        first = src.read_rgb()
        np.testing.assert_array_equal(first, original)
        first[:] = 0
        np.testing.assert_array_equal(src.read_rgb(), original)
    finally:
        src.close()


def test_reject_invalid_or_missing_sources(tmp_path):
    with pytest.raises(ValueError, match="unsupported"):
        SourceSpec("device", "0")
    with pytest.raises(ValueError, match="numeric"):
        SourceSpec("webcam", "camera")
    with pytest.raises(ValueError, match="positive"):
        SourceSpec("webcam", "0", width=0)
    with pytest.raises(FileNotFoundError):
        SourceSpec("video", str(tmp_path / "absent.mp4"))


def test_desktop_uses_exact_runtime_classifier_and_crop():
    config = load_config()
    desktop = DesktopProcessor(config)
    expected = classify_frame(make_classifier(config["classifier"], config["roi"]),
                              sample(), config)
    actual = desktop.classify(sample())
    assert actual.class_id == expected.class_id == 1
    assert actual.label == expected.label == "red"
    assert actual.details["bbox"] == expected.details["bbox"]


def test_desktop_uses_global_hsv_backend():
    config = load_config()
    config["classifier"]["backend"] = "hsv"
    config["roi"] = [280, 200, 70, 80]
    result = DesktopProcessor(config).classify(sample())
    assert result.label == "red"


def test_failed_reconfiguration_keeps_previous_classifier():
    proc = DesktopProcessor(load_config())
    bad = deepcopy(proc.config)
    bad["classifier"]["min_area"] = 0
    with pytest.raises(ValueError, match="min_area"):
        proc.reconfigure(bad)
    assert proc.classify(sample()).class_id == 1
    assert proc.config["classifier"]["min_area"] == 16


def test_no_remote_upload_or_invalid_roi():
    config = load_config()
    config["classifier"]["backend"] = "remote_vlm"
    with pytest.raises(ValueError, match="disabled"):
        DesktopProcessor(config)
    config["classifier"]["backend"] = "localized_hsv"
    config["roi"] = [0, 0, -1, 20]
    with pytest.raises(ValueError, match="ROI"):
        DesktopProcessor(config)


@pytest.mark.parametrize(("text", "expected"), [
    ("full", None), ("", None), ("none", None),
    ("10, 20, 30, 40", [10, 20, 30, 40]),
])
def test_roi_parser(text, expected):
    assert parse_roi(text) == expected


@pytest.mark.parametrize("text", ["-1,0,20,20", "10,20,0,30", "3,4,5",
                                  "not a number"])
def test_roi_parser_rejects_invalid(text):
    with pytest.raises(ValueError):
        parse_roi(text)


def test_manual_capture_worker_uses_same_pipeline(tmp_path):
    target = tmp_path / "sample.png"
    cv2.imwrite(str(target), cv2.cvtColor(sample(), cv2.COLOR_RGB2BGR))
    worker = CaptureWorker(SourceSpec("image", str(target)),
                           load_config(), live=False, rate_hz=60)
    worker.start()
    try:
        # No classifications while live is disabled.
        time.sleep(0.05)
        assert all(kind != "result" for kind, _ in _drain(worker.events))
        worker.commands.put(("once", None))
        deadline = time.monotonic() + 3
        received = None
        while time.monotonic() < deadline:
            for kind, payload in _drain(worker.events):
                if kind == "result":
                    received = payload
            if received is not None:
                break
            time.sleep(0.01)
        assert received is not None
        index, timestamp, result, frame, hz = received
        assert index >= 1
        assert result.class_id == 1
        assert frame.shape == (480, 640, 3)
        assert hz >= 0
        assert timestamp.tzinfo is not None
    finally:
        assert worker.stop()


def _drain(q):
    from queue import Empty
    items = []
    while True:
        try:
            items.append(q.get_nowait())
        except Empty:
            return items
