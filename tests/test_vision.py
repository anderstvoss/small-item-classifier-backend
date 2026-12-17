import numpy as np
import pytest
from small_item_classifier.config import load_config
from small_item_classifier.vision import HSVClassifier, circular_hue, crop, hue_distance


def test_wraparound_mean():
    mean, concentration = circular_hue(np.array([179, 1], dtype=np.uint8))
    assert hue_distance(mean, 0) < 2
    assert concentration > 0.99


@pytest.mark.parametrize("rgb,label", [
    ((255, 0, 0), "red"), ((0, 255, 0), "green"),
    ((0, 0, 255), "blue"), ((255, 255, 0), "yellow"),
])
def test_synthetic_colors(rgb, label):
    arr = np.full((80, 80, 3), (255, 255, 255), dtype=np.uint8)
    arr[20:60, 20:60] = rgb
    c = load_config()["classifier"]
    result = HSVClassifier(c).classify(arr)
    assert result.label == label
    assert result.class_id > 0


def test_background_rejected():
    blank = np.full((80, 80, 3), 255, dtype=np.uint8)
    assert HSVClassifier(load_config()["classifier"]).classify(blank).class_id == 0


def test_mixed_colors_rejected():
    image = np.zeros((80, 80, 3), np.uint8)
    image[:, :40] = (255, 0, 0)
    image[:, 40:] = (0, 255, 255)
    c = load_config()["classifier"]
    assert HSVClassifier(c).classify(image).class_id == 0


def test_out_of_bounds_roi():
    with pytest.raises(ValueError):
        crop(np.zeros((50, 50, 3), dtype=np.uint8), [10, 10, 50, 50])
