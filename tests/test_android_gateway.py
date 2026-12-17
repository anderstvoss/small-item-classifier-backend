import json
import time

import cv2
import numpy as np
import pytest

from small_item_classifier.android_gateway import ACTIONS, HISTORY_NAME, crop_history, preview, read_state


def test_gateway_allowlist_and_image_paths():
    assert "apply_profile" in ACTIONS and "set_showcase_preview" in ACTIONS
    assert "exec" not in ACTIONS
    assert HISTORY_NAME.fullmatch("sort-012345abcdef-12.jpg")
    assert not HISTORY_NAME.fullmatch("../sort-012345abcdef-12.jpg")


def test_preview_exact_revision(tmp_path):
    img = np.zeros((64, 64, 3), dtype=np.uint8)
    path = tmp_path / "remote-preview.jpg"
    cv2.imwrite(str(path), img)
    raw = path.read_bytes()
    state = {"developer_result": {"preview_revision": path.stat().st_mtime_ns + 1,
                                  "details": {"bbox": [10, 10, 20, 20]}}}
    assert preview(tmp_path, state) == raw
    state["developer_result"]["preview_revision"] = path.stat().st_mtime_ns
    assert preview(tmp_path, state) != raw


def test_stale_state_rejected(tmp_path):
    path = tmp_path / "operational-state.json"
    path.write_text(json.dumps({"ready": True, "timestamp": time.time() - 10}))
    with pytest.raises(ValueError):
        read_state(tmp_path)


def test_history_crop_uses_recorded_geometry_and_no_overlay():
    image = np.zeros((40, 60, 3), dtype=np.uint8)
    image[10:30, 15:45] = (30, 60, 180)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    raw = encoded.tobytes()
    cropped = cv2.imdecode(np.frombuffer(crop_history(raw, [30, 20, 60, 40],
                                                    [120, 80]), np.uint8),
                          cv2.IMREAD_COLOR)
    assert cropped.shape == (20, 30, 3)
    # Two lossy JPEG encodes may shift individual color channels.
    assert np.allclose(cropped[10, 15], [30, 60, 180], atol=12)
    assert crop_history(raw, None) == raw
    clipped = cv2.imdecode(np.frombuffer(crop_history(raw, [-10, -10, 30, 30],
                                                    [120, 80]), np.uint8),
                          cv2.IMREAD_COLOR)
    assert clipped.shape[:2] == (10, 10)
    with pytest.raises(ValueError, match="empty historical crop"):
        crop_history(raw, [300, 300, 10, 10], [120, 80])
