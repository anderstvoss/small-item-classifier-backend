"""Profile-locked dataset, leakage-proof splits, and portable inference tests."""
import argparse
import json

import numpy as np
import pytest

from small_item_classifier.classical_model import (
    FEATURES, FORMAT, ClassicalClassifier, image_features)
from small_item_classifier.color_profile import (
    config_from_profile, default_profile, load_profile, save_profile)
from small_item_classifier.config import load_config
from small_item_classifier.desktop_core import DesktopProcessor
from small_item_classifier.training_data import DatasetStore, read_samples, suggest_bbox
from small_item_classifier.train_dataset import partition


def profile():
    p = default_profile(load_config(), (64, 64))
    p["colors"] = [
        {"id": 1, "label": "red", "hue": 0},
        {"id": 5, "label": "blue", "hue": 115},
    ]
    p["routes"] = {"1": 0, "5": 0}
    return p


def frame(color):
    rgb = np.full((64, 64, 3), 245, dtype=np.uint8)
    rgb[23:42, 23:42] = color
    return rgb


def test_dataset_is_profile_bound_and_preserves_unmarked_image(tmp_path):
    p = profile()
    store = DatasetStore(tmp_path / "dataset", p)
    rgb = frame((255, 0, 0))
    bbox = suggest_bbox(rgb, p)
    assert bbox == [23, 23, 19, 19]
    row = store.capture(rgb, 1, "red-object-1", bbox=bbox,
                        session_id="session-1")
    root, loaded, records = read_samples(store.root)
    assert records == [row]
    assert loaded == p
    assert row["class_id"] == 1
    assert (root / row["image"]).exists()
    assert (root / "previews" / (row["sample_id"] + ".png")).exists()
    import cv2
    raw = cv2.imread(str(root / row["image"]))
    assert np.array_equal(cv2.cvtColor(raw, cv2.COLOR_BGR2RGB), rgb)
    changed = profile()
    changed["lighting"]["rgb"] = [50, 60, 70]
    with pytest.raises(ValueError, match="profile changed"):
        DatasetStore(store.root, changed)
    with pytest.raises(ValueError, match="outside|smaller"):
        store.capture(rgb, 1, "item-new", bbox=[63, 63, 5, 5])
    with pytest.raises(ValueError, match="defined"):
        store.capture(rgb, 0, "item-new", bbox=bbox)


def test_partition_never_leaks_physical_object():
    rows = [{"object_id": f"{class_id}-{j}", "class_id": class_id}
            for class_id in (1, 5) for j in range(6) for _ in range(3)]
    train, test, cv = partition(rows, folds=3, seed=7)
    def obj(ids):
        return {rows[i]["object_id"] for i in ids}
    assert obj(train).isdisjoint(obj(test))
    assert sorted(train + test) == list(range(len(rows)))
    for a, b in cv:
        assert obj(a).isdisjoint(obj(b))
        assert obj(a) | obj(b) == obj(train)
    for cls in (1, 5):
        assert all(any(rows[i]["class_id"] == cls for i in b) for _, b in cv)
    invalid = rows.copy()
    invalid[-1] = {"object_id": "1-0", "class_id": 5}
    with pytest.raises(ValueError, match="multiple classes"):
        partition(invalid)


def test_classical_json_loader_no_sklearn_on_device(tmp_path):
    p = profile()
    classes = [{"id": r["id"], "label": r["label"]} for r in p["colors"]]
    sample = frame((0, 0, 255))
    assert len(image_features(sample)) == 58
    forest = {
        "format": FORMAT, "feature_spec": FEATURES,
        "algorithm": "random_forest", "classes": classes,
        "parameters": {"trees": [{
            "children_left": [-1], "children_right": [-1],
            "feature": [-2], "threshold": [-2.0],
            "values": [[0, 2]],
        }]},
    }
    path = tmp_path / "model.json"
    path.write_text(json.dumps(forest), encoding="utf-8")
    p["method"] = {"backend": "classical", "model": "model.json",
                   "confidence_threshold": 0.75}
    save_profile(tmp_path / "profile.json", p)
    loaded = load_profile(tmp_path / "profile.json")
    assert loaded["method"]["model"] == "model.json"
    cfg = config_from_profile(loaded)
    assert cfg["classifier"]["model"] == str(path.resolve())
    assert DesktopProcessor(cfg).classify(sample).class_id == 5
    cfg["classifier"]["classes"].reverse()
    with pytest.raises(ValueError, match="order"):
        ClassicalClassifier(cfg["classifier"])


@pytest.mark.parametrize("engine", ["logistic", "tree", "forest"])
def test_classical_training_end_to_end(tmp_path, engine):
    pytest.importorskip("sklearn")
    p = profile()
    store = DatasetStore(tmp_path / "dataset", p)
    for label, color in [(1, (255, 0, 0)), (5, (0, 0, 255))]:
        for object_number in range(6):
            rgb = frame(color)
            for _ in range(2):
                store.capture(rgb, label, f"{label}-{object_number}",
                              bbox=[23, 23, 19, 19])
    from small_item_classifier.train_dataset import train
    output = tmp_path / "export"
    train(argparse.Namespace(
        dataset=str(store.root), output=str(output), engine=engine,
        cv_folds=3, holdout=0.2, seed=42, threshold=0.6, trees=5,
        epochs=1, batch_size=2, lr=0.001, pretrained=False))
    report = json.loads((output / "metrics.json").read_text())
    assert report["holdout_count"] > 0
    assert len(report["cv_folds"]) == 3
    assert report["holdout"]["accuracy"] == 1
    assert report["deployed_holdout"]["wrong"] == 0
    assert report["deployed_holdout"]["count"] == report["holdout_count"]
    assert (output / "model.json").exists()
    from small_item_classifier.model_integrity import model_digest
    assert report["model_sha256"] == model_digest(output / "model.json")
    assert (output / "fine_tune.jsonl").exists()
    assert (output / "coco.json").exists()
    train_rows = [json.loads(line) for line in
                  (output / "fine_tune.jsonl").read_text().splitlines()]
    holdout_rows = [json.loads(line) for line in
                    (output / "evaluation_holdout.jsonl").read_text().splitlines()]
    assert len(holdout_rows) == report["holdout_count"]
    assert len(train_rows) == report["train_count"]
    assert {r["object_id"] for r in train_rows}.isdisjoint(
        {r["object_id"] for r in holdout_rows})
    assert (output / train_rows[0]["image"]).exists()
    cfg = config_from_profile(load_profile(output / "profile.json"))
    assert DesktopProcessor(cfg).classify(frame((0, 0, 255))).class_id == 5
    with (output / "model.json").open("a") as handle:
        handle.write(" ")
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        DesktopProcessor(cfg)
    with pytest.raises(ValueError, match="new or empty"):
        train(argparse.Namespace(output=str(output)))


def test_uart_request_requires_human_class_before_image_capture():
    from small_item_classifier.training_workspace import TrainingWorkspace

    class Value:
        def __init__(self):
            self.text = ""
        def set(self, value):
            self.text = value

    class Notebook:
        def __init__(self):
            self.selected = None
        def select(self, tab):
            self.selected = tab

    class Tab:
        master = Notebook()

    workspace = TrainingWorkspace.__new__(TrainingWorkspace)
    workspace.active = True
    workspace.pending_request = False
    workspace.status = Value()
    workspace.tab = Tab()
    def no_automatic_capture(*args):
        raise AssertionError("UART must not capture before operator selects class")
    workspace.capture = no_automatic_capture
    workspace.on_uart_request()
    assert workspace.pending_request
    assert workspace.tab.master.selected is workspace.tab
    assert "Select the REAL class" in workspace.status.text
    workspace.on_uart_request()
    assert "ignored duplicate" in workspace.status.text


def test_geometry_features_distinguish_hole():
    import cv2
    from small_item_classifier.classical_model import GEOMETRY_FEATURES
    solid = np.full((64, 64, 3), 245, dtype=np.uint8)
    cv2.circle(solid, (32, 32), 18, (30, 30, 30), -1)
    ring = solid.copy()
    cv2.circle(ring, (32, 32), 8, (245, 245, 245), -1)
    a = image_features(solid, GEOMETRY_FEATURES)
    b = image_features(ring, GEOMETRY_FEATURES)
    assert len(a) == len(b) == 71
    assert a[63] == 0 and b[63] == 1
    assert np.isfinite(a).all() and np.isfinite(b).all()
