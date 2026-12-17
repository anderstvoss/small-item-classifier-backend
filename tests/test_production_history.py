"""Production history retention, source-frame fidelity, and actual crop reporting."""
from types import SimpleNamespace
import time

import cv2
import numpy as np

from small_item_classifier.production_history import ProductionHistory, active_crop


def test_history_retains_newest_and_evicts_images(tmp_path):
    history = ProductionHistory(tmp_path / "sort-history", "test", limit=2)
    try:
        for i in range(1, 4):
            frame = np.zeros((80, 120, 3), dtype=np.uint8)
            frame[:, :, 0] = i * 70
            history.record({"number": i, "timestamp": time.time()}, frame)
            # Mutation of the caller's buffer must not affect queued thumbnails.
            frame[:] = 0
            history.jobs.join()
        rows = history.state()
        assert [r["number"] for r in rows] == [3, 2]
        assert all(r["image_status"] == "ready" for r in rows)
        assert len(list(history.directory.glob("*.jpg"))) == 2
        newest = cv2.imread(str(history.directory / rows[0]["image"]))
        assert newest[0, 0, 2] > 190
    finally:
        history.close()


def test_active_crop_uses_backend_not_staged_config():
    config = {"roi": [1, 2, 30, 40], "classifier": {"backend": "localized_hsv"}}
    assert active_crop(config, SimpleNamespace(search_roi=None, region_bounds=None)) is None
    assert active_crop(config, SimpleNamespace(search_roi=[2, 3, 10, 20], region_bounds=None)) == [2, 3, 10, 20]
    assert active_crop(config, SimpleNamespace(search_roi=None, region_bounds=[3, 4, 20, 30])) == [3, 4, 20, 30]
    config["classifier"]["backend"] = "hsv"
    assert active_crop(config, None) == [1, 2, 30, 40]
