from copy import deepcopy

import cv2
import numpy as np
import pytest

from small_item_classifier.auto_object_hsv import AutoObjectHSVClassifier
from small_item_classifier.config import DEFAULT
from small_item_classifier.runtime import classify_frame, make_classifier


def config():
    c = deepcopy(DEFAULT)
    c["roi"] = [10, 10, 40, 40]
    c["classifier"].update(backend="auto_object_hsv", classes=[
        {"id": 5, "label": "blue", "hue": 115, "hue_tolerance": 5, "min_area": 16},
        {"id": 1, "label": "red", "hue": 0, "hue_tolerance": 5, "min_area": 16},
    ])
    return c


def frame():
    return np.zeros((60, 60, 3), dtype=np.uint8)


def paint(rgb, box, hue, saturation=255):
    x, y, w, h = box
    hsv = np.empty((h, w, 3), dtype=np.uint8)
    hsv[:] = (hue, saturation, 255)
    rgb[y:y+h, x:x+w] = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)


def run(c, rgb):
    return classify_frame(make_classifier(c["classifier"], c["roi"]), rgb, c)


def test_overlapping_rules_use_priority_without_double_counting():
    c, rgb = config(), frame()
    c["classifier"]["classes"][1].update(hue=116)
    paint(rgb, [12, 12, 5, 5], 115)
    result = run(c, rgb)
    assert result.class_id == 5
    assert result.details["bbox"] == [12, 12, 5, 5]
    assert result.details["matched_priority"] == 1
    assert result.details["candidate_count"] == 1
    c["classifier"]["classes"].reverse()
    assert run(c, rgb).class_id == 1


@pytest.mark.parametrize("second_hue", [0, 115])
def test_multiple_objects_rejected_regardless_of_priority_or_area(second_hue):
    from small_item_classifier.byte_uart import encode_class
    from small_item_classifier.protocol import result_message
    c, rgb = config(), frame()
    paint(rgb, [12, 12, 5, 5], 115)
    paint(rgb, [25, 25, 20, 20], second_hue)
    result = run(c, rgb)
    assert result.class_id == 0
    assert result.details["candidate_count"] == 2
    assert result.details["reason"] == "multiple_objects"
    assert encode_class(result.class_id) == b"0"
    assert result_message(1, result).get("reason") == "multiple_objects"
    c["classifier"]["classes"].reverse()
    assert run(c, rgb).details["reason"] == "multiple_objects"


def test_crop_noise_wraparound_and_fallback():
    c, rgb = config(), frame()
    paint(rgb, [0, 0, 9, 9], 115)
    paint(rgb, [12, 12, 3, 3], 115)
    paint(rgb, [18, 18, 3, 3], 115)  # disconnected noise; total area is not enough
    paint(rgb, [25, 25, 5, 5], 179)
    result = run(c, rgb)
    assert result.class_id == 1
    assert result.details["matched_priority"] == 2


def test_empty_and_low_saturation_are_unknown():
    c, rgb = config(), frame()
    paint(rgb, [20, 20, 20, 20], 0, saturation=0)
    result = run(c, rgb)
    assert result.class_id == 0
    assert result.details["candidate_count"] == 0
    assert result.details["reason"] == "no_valid_object"
    from small_item_classifier.byte_uart import encode_class
    from small_item_classifier.protocol import result_message
    assert encode_class(result.class_id) == b"0"
    assert result_message(1, result).get("reason") == "no_valid_object"


@pytest.mark.parametrize("roi", [None, [0, 0, 0, 10], [-1, 0, 10, 10]])
def test_invalid_crop(roi):
    with pytest.raises(ValueError):
        AutoObjectHSVClassifier(config()["classifier"], roi)


def test_out_of_bounds_frame_rejected():
    c = config()
    c["roi"] = [30, 30, 40, 40]
    with pytest.raises(ValueError, match="ROI outside"):
        run(c, frame())


@pytest.mark.parametrize("field,value", [
    ("hue", 180), ("hue_tolerance", 0), ("min_area", 0),
    ("min_concentration", float("nan")), ("min_saturation", 256),
])
def test_invalid_rules(field, value):
    c = config()
    c["classifier"]["classes"][0][field] = value
    with pytest.raises(ValueError):
        AutoObjectHSVClassifier(c["classifier"], c["roi"])


@pytest.mark.parametrize("saturation", [90, 210])
def test_per_rule_background_rejection(saturation):
    c, rgb = config(), frame()
    # Bucket and sprinkle share a hue, but the bucket is darker.
    hsv = np.full((40, 40, 3), (115, 70, 160), dtype=np.uint8)
    rgb[10:50, 10:50] = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    paint(rgb, [25, 25, 10, 10], 115, saturation=saturation)
    assert run(c, rgb).details["bbox"] == [10, 10, 40, 40]
    c["classifier"]["classes"][0].update(min_saturation=65, min_value=190)
    result = run(c, rgb)
    assert result.class_id == 5
    assert result.details["bbox"] == [25, 25, 10, 10]
    assert result.details["area_pixels"] == 100
    rgb[25:35, 25:35] = rgb[10, 10]
    assert run(c, rgb).details["reason"] == "no_valid_object"
