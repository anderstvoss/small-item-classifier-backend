from pathlib import Path

import cv2
import numpy as np
import pytest

from small_item_classifier.calibrate import calibrate
from small_item_classifier.config import load_config


def test_calibrate_from_shifted_small_objects(tmp_path: Path):
    for name, rgb in (("amber", (255, 155, 0)), ("cyan", (0, 255, 255))):
        folder = tmp_path / name
        folder.mkdir()
        for index, position in enumerate(((290, 220), (320, 260), (360, 240))):
            arr = np.full((480, 640, 3), 250, np.uint8)
            cv2.ellipse(arr, position, (8, 17), 0, 0, 360,
                        tuple(reversed(rgb)), -1)
            assert cv2.imwrite(str(folder / f"{index}.png"), arr)
    results = calibrate(str(tmp_path), load_config())
    assert [row["label"] for row in results] == ["amber", "cyan"]
    assert all(row["concentration"] > 0.9 for row in results)
    assert all(row["image_count"] == 3 for row in results)


def test_empty_calibration_class_is_rejected(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="no usable foreground"):
        calibrate(str(tmp_path), load_config())
