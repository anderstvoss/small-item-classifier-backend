from pathlib import Path
import cv2
import numpy as np
from small_item_classifier.config import load_config
from small_item_classifier.vision import circular_hue, hue_distance
from tools.benchmark_dataset import evaluate


def test_histogram_matches_complex_reference():
    rng = np.random.default_rng(97)
    values = rng.integers(0, 180, 12000, dtype=np.uint8)
    angles = values.astype(np.float64) * (2 * np.pi / 180)
    z = np.mean(np.exp(1j * angles))
    mean, concentration = circular_hue(values)
    old_mean = (float(np.angle(z)) * 180 / (2*np.pi)) % 180
    assert hue_distance(mean, old_mean) < 1e-6
    assert abs(concentration - abs(z)) < 1e-6


def test_offline_dataset_evaluator(tmp_path: Path):
    root = tmp_path / "dataset"
    for label, bgr in [("red", (0, 0, 255)), ("blue", (255, 0, 0))]:
        directory = root / label
        directory.mkdir(parents=True)
        img = np.full((480, 640, 3), 255, dtype=np.uint8)
        img[220:260, 300:340] = bgr
        assert cv2.imwrite(str(directory / "item.png"), img)
    report = evaluate(root, load_config())
    assert report["images"] == 2
    assert report["accuracy"] == 1.0
    assert report["reject_rate"] == 0.0
    assert report["p95_ms"] >= 0


def test_auto_object_benchmark_uses_runtime_roi_once_and_negative_images(tmp_path):
    cfg = load_config()
    cfg["roi"] = [40, 30, 60, 60]
    cfg["classifier"].update(backend="auto_object_hsv",
                             classes=[{"id": 1, "label": "red", "hue": 0}],
                             min_area=10)
    for label in ("red", "_reject"):
        folder = tmp_path / label
        folder.mkdir()
        frame = np.full((120, 160, 3), 255, np.uint8)
        if label == "red":
            frame[50:60, 60:70] = (0, 0, 255)
        assert cv2.imwrite(str(folder / "sample.png"), frame)
    report = evaluate(tmp_path, cfg)
    assert report["accuracy"] == 1
    assert report["wrong_route_rate"] == 0
    assert report["reject_rate"] == 0.5
    assert report["rejection_reasons"] == {"no_valid_object": 1}
