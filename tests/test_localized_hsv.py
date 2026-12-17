"""Synthetic low-occupancy image tests; not a claim of physical accuracy."""
import cv2
import numpy as np
import pytest

from small_item_classifier.config import load_config
from small_item_classifier.localized_hsv import LocalizedHSVClassifier
from small_item_classifier.runtime import classify_frame, make_classifier


def frame():
    return np.full((480, 640, 3), 246, dtype=np.uint8)


def sprinkle(image, center=(320, 240), color=(255, 0, 0), axes=(5, 15)):
    cv2.ellipse(image, center, axes, 25, 0, 360, color, thickness=-1)
    return image


def classifier(**overrides):
    cfg = load_config()["classifier"].copy()
    cfg.update(overrides)
    return LocalizedHSVClassifier(cfg, search_roi=[130, 70, 380, 340])


@pytest.mark.parametrize("x,y", [(320, 240), (260, 210), (380, 280), (210, 150),
                                  (450, 345)])
def test_moving_single_small_sprinkle(x, y):
    image = sprinkle(frame(), (x, y))
    result = classifier().classify(image)
    assert result.label == "red", result
    assert result.class_id == 1
    assert abs(result.details["center"][0] - x) < 4
    assert abs(result.details["center"][1] - y) < 4
    assert result.details["foreground_fraction"] < 0.02


def test_noise_is_ignored():
    image = sprinkle(frame(), (320, 220), (0, 0, 255))
    image[150:153, 145:148] = (255, 0, 0)
    result = classifier().classify(image)
    assert result.label == "blue"
    assert result.details["candidate_count"] == 1


def test_two_similarly_sized_objects_fail_closed():
    image = sprinkle(frame(), (280, 240), (255, 0, 0))
    sprinkle(image, (360, 240), (0, 0, 255))
    result = classifier().classify(image)
    assert result.class_id == 0
    assert result.details["reason"] == "multiple_objects"


def test_empty_frame_fails_closed():
    result = classifier().classify(frame())
    assert result.class_id == 0
    assert result.details["reason"] == "no_valid_object"


def test_outside_search_region_fails_closed():
    result = classifier().classify(sprinkle(frame(), (50, 50)))
    assert result.class_id == 0


def test_large_foreground_fails_closed():
    image = frame()
    image[100:350, 180:450] = (255, 0, 0)
    result = classifier().classify(image)
    assert result.class_id == 0
    assert result.details["reason"] == "no_valid_object"


def test_wraparound_red_hues():
    image = frame()
    hsv = np.zeros((480, 640, 3), dtype=np.uint8)
    hsv[:, :, 1] = 0
    hsv[:, :, 2] = 246
    hsv[223:255, 313:325, 0] = 179
    hsv[223:255, 313:325, 1] = 230
    hsv[223:255, 313:325, 2] = 255
    hsv[223:255, 319:325, 0] = 1
    image = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    result = classifier().classify(image)
    assert result.label == "red", result


@pytest.mark.parametrize("field,value", [
    ("min_area", 0),
    ("close_kernel", 2),
    ("max_area_fraction", 2.0),
    ("min_dominance_ratio", 0.9),
])
def test_invalid_config(field, value):
    with pytest.raises(ValueError):
        classifier(**{field: value})



def test_ordered_priority_runtime_honors_crop():
    config = load_config()
    config["classifier"]["ordered_priority"] = True
    config["roi"] = [130, 70, 380, 340]
    model = make_classifier(config["classifier"], search_roi=config["roi"])
    outside = sprinkle(frame(), (50, 50), (0, 0, 255))
    rejected = classify_frame(model, outside, config)
    assert rejected.class_id == 0
    assert rejected.details["search_roi"] == config["roi"]
    inside = sprinkle(outside, (320, 240))
    result = classify_frame(model, inside, config)
    assert result.class_id == 1
    assert result.details["candidate_count"] == 1
    assert result.details["matched_priority"] == 1
    assert result.details["bbox"][0] > config["roi"][0]


def test_ordered_priority_without_crop_searches_full_frame():
    config = load_config()
    config["classifier"]["ordered_priority"] = True
    config["roi"] = None
    model = make_classifier(config["classifier"], search_roi=config["roi"])
    result = classify_frame(model, sprinkle(frame(), (50, 50)), config)
    assert result.class_id == 1
    assert result.details["search_roi"] == [0, 0, 640, 480]


@pytest.mark.parametrize("ordered", [False, True])
def test_explicit_region_takes_precedence_over_legacy_roi(ordered):
    config = load_config()
    config["classifier"]["ordered_priority"] = ordered
    config["classifier"]["region"] = {
        "shape": "rectangle", "bounds": [240, 160, 160, 160],
        "margin_px": 0, "reference_size": [640, 480],
    }
    model = make_classifier(config["classifier"], search_roi=config["roi"])
    assert classify_frame(model, sprinkle(frame(), (180, 130)), config).class_id == 0
    result = classify_frame(model, sprinkle(frame()), config)
    assert result.class_id == 1
    assert result.details["search_roi"] == [240, 160, 160, 160]


@pytest.mark.parametrize("centers,axes,expected_id,reason", [
    ([], [], 0, "no_valid_object"),
    ([(320, 240)], [(5, 15)], 1, None),
    ([(280, 240), (360, 240)], [(5, 15), (5, 15)], 0, "multiple_objects"),
    ([(280, 240), (360, 240)], [(12, 24), (4, 5)], 0, "multiple_objects"),
])
def test_ordered_priority_object_count_and_wire_output(centers, axes, expected_id, reason):
    from small_item_classifier.byte_uart import encode_class
    from small_item_classifier.protocol import result_message

    config = load_config()
    config["classifier"]["ordered_priority"] = True
    config["roi"] = [130, 70, 380, 340]
    model = make_classifier(config["classifier"], search_roi=config["roi"])
    image = frame()
    for center, axis in zip(centers, axes):
        sprinkle(image, center, axes=axis)
    result = classify_frame(model, image, config)
    assert result.details["candidate_count"] == len(centers)
    assert result.class_id == expected_id
    assert result.details.get("reason") == reason
    assert encode_class(result.class_id) == str(expected_id).encode("ascii")
    assert result_message(1, result).get("reason") == reason


def test_legacy_dominant_component_selection_is_unchanged():
    image = sprinkle(frame(), (280, 240), axes=(12, 24))
    sprinkle(image, (360, 240), axes=(4, 5))
    result = classifier(ordered_priority=False).classify(image)
    assert result.details["candidate_count"] == 2
    assert result.class_id == 1


def test_ordered_priority_single_unmatched_object_is_distinct():
    model = classifier(ordered_priority=True, classes=[
        {"id": 1, "label": "red", "hue": 0, "hue_tolerance": 5},
    ])
    result = model.classify(sprinkle(frame(), color=(0, 255, 0)))
    assert result.details["candidate_count"] == 1
    assert result.class_id == 0
    assert result.details["reason"] == "no_priority_rule_matched"
