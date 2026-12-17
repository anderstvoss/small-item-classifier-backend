"""Gallery decisions are tied to the original sort, even after profile edits."""
import numpy as np
import pytest

from small_item_classifier.config import load_config
from small_item_classifier.production_history import decision_metadata
from small_item_classifier.runtime import classify_frame, make_classifier
from small_item_classifier.types import Result


def test_real_object_decision_snapshot():
    config = load_config()
    config["roi"] = [20, 10, 60, 40]
    config["classifier"]["backend"] = "auto_object_hsv"
    classifier = make_classifier(config["classifier"], config["roi"])
    frame = np.full((80, 120, 3), 150, dtype=np.uint8)
    frame[20:30, 30:40] = (255, 0, 0)
    result = classify_frame(classifier, frame, config)
    assert result.class_id == 1
    row = decision_metadata(config, classifier, result, frame)
    assert row["decision_crop"] == [20, 10, 60, 40]
    assert row["decision_object"] == [30, 20, 10, 10]
    assert row["decision_frame_size"] == [120, 80]
    assert row["decision_mean_hue"] == pytest.approx(0)
    assert row["decision_hue_center"] == 0
    assert row["decision_hue_tolerance"] == 14
    config["roi"][0] = 0
    config["classifier"]["classes"][0]["hue"] = 30
    assert row["decision_crop"] == [20, 10, 60, 40]
    assert row["decision_hue_center"] == 0


def test_rejection_and_model_and_injected_metadata():
    config = load_config()
    config["classifier"]["backend"] = "auto_object_hsv"
    result = Result(0, "UNKNOWN", 0, 1, {"reason": "multiple_objects", "candidate_count": 2})
    row = decision_metadata(config, None, result, None)
    assert row["decision_reason"] == "multiple_objects"
    assert row["decision_candidate_count"] == 2
    assert "decision_object" not in row
    assert "decision_hue_center" not in row
    config["classifier"]["backend"] = "onnx"
    row = decision_metadata(config, None, Result(1, "red", .8, 1, {}), None)
    assert row["decision_kind"] == "model"
    assert "decision_mean_hue" not in row
    row = decision_metadata(config, None, Result(1, "red", 1, 0, {"injected": True}), None)
    assert row["decision_kind"] == "injected"
    assert row["decision_crop"] is None


def test_gallery_coordinates_and_source_image_unchanged():
    Image = pytest.importorskip("PIL.Image")
    pytest.importorskip("tkinter")
    from small_item_classifier.production_view import gallery_image, decision_caption
    # Saved thumbnail is half the original capture size.
    image = Image.new("RGB", (50, 40), (100, 100, 100))
    row = {"decision_frame_size": [100, 80], "decision_crop": [20, 10, 60, 40],
           "decision_object": [40, 20, 20, 10], "decision_kind": "hue",
           "class_id": 1, "label": "red", "decision_mean_hue": 2,
           "decision_hue_center": 0, "decision_hue_tolerance": 14}
    full = gallery_image(image, row, "Full frame")
    assert full.size == (50, 40)
    assert full.getpixel((10, 5)) == (75, 225, 240)
    assert full.getpixel((20, 10)) == (112, 229, 114)
    cropped = gallery_image(image, row, "Cropped")
    assert cropped.size == (30, 20)
    assert cropped.getpixel((10, 5)) == (112, 229, 114)
    assert cropped.getpixel((0, 0)) == (100, 100, 100)
    assert image.getpixel((10, 5)) == (100, 100, 100)
    assert "2.0" in decision_caption(row) and "± 14.0" in decision_caption(row)
    assert gallery_image(image, {}, "Cropped").size == image.size
    assert "unavailable" in decision_caption({})
    assert "Model decision: 1" in decision_caption({"decision_kind": "model",
        "decision_backend": "onnx", "class_id": 1, "label": "red"})
    assert "no classifier decision" in decision_caption({"decision_kind": "injected"})
    assert "multiple objects" in decision_caption({"decision_kind": "hue",
        "class_id": 0, "decision_reason": "multiple_objects"})
