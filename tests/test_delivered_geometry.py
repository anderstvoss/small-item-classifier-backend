"""Delivered geometry must match the active profile before readiness."""
import numpy as np
import pytest

from small_item_classifier.config import load_config
from small_item_classifier.runtime import make_classifier, validate_frame_geometry


def test_delivered_frame_must_fit_inference_roi():
    cfg = load_config()
    classifier = make_classifier(cfg["classifier"], cfg["roi"])
    validate_frame_geometry(classifier, np.zeros((480, 640, 3), np.uint8), cfg)
    with pytest.raises(ValueError, match="ROI outside"):
        validate_frame_geometry(classifier, np.zeros((200, 200, 3), np.uint8), cfg)
