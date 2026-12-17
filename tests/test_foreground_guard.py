from copy import deepcopy
from pathlib import Path
import cv2
import numpy as np
import pytest
from small_item_classifier.config import load_config
from small_item_classifier.operational_profile import import_profile, load_document
from small_item_classifier.runtime import make_classifier, classify_frame

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("backend", ["hsv", "localized_hsv", "auto_object_hsv"])
def test_capture_profiles_and_geometry(backend):
    path = ROOT / "configs/capture-replay" / (backend + ".json")
    cfg, _, _ = import_profile(load_document(path), load_config())
    classifier = make_classifier(cfg["classifier"], search_roi=cfg["roi"])
    frame = np.full((480, 640, 3), (120, 110, 150), dtype=np.uint8)
    blank = classify_frame(classifier, frame, cfg)
    assert blank.class_id == 0
    assert blank.details["reason"] == "no_valid_object"
    yellow = tuple(int(v) for v in cv2.cvtColor(np.array([[[26, 170, 250]]], dtype=np.uint8), cv2.COLOR_HSV2RGB)[0, 0])
    cv2.circle(frame, (390, 190), 35, yellow, -1)
    single = classify_frame(classifier, frame, cfg)
    assert single.class_id == 3
    assert single.details["foreground_bboxes"] == [[355, 155, 71, 71]]
    if backend != "hsv":
        assert "bbox" in single.details
    touching = frame.copy()
    cv2.circle(touching, (448, 190), 35, yellow, -1)
    result = classify_frame(classifier, touching, cfg)
    assert result.class_id == 0
    assert result.details["reason"] == "invalid_object_geometry"
    separate = frame.copy()
    cv2.circle(separate, (390, 280), 35, yellow, -1)
    result = classify_frame(classifier, separate, cfg)
    assert result.class_id == 0
    assert result.details["reason"] == "multiple_objects"
    invalid = deepcopy(cfg)
    invalid["foreground_guard"]["close_kernel"] = 4
    from small_item_classifier.config import validate_config
    with pytest.raises(ValueError):
        validate_config(invalid)
