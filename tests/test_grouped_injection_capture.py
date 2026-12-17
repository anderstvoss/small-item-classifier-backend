import json
from copy import deepcopy

import cv2
import numpy as np
import pytest

from small_item_classifier import injectable
from small_item_classifier.config import DEFAULT
from small_item_classifier.injectable import CaptureWriter, InjectionController, store_injection
from small_item_classifier.training_data import read_samples


def test_trusted_grouped_captures(tmp_path):
    rgb = np.zeros((32, 48, 3), dtype=np.uint8)
    rgb[:, :, 0] = 213
    config = deepcopy(DEFAULT)
    for request, source, class_id, group in (
        ("one", "fixed", 1, "batch1"),
        ("two", "queued", 1, "batch1"),
        ("three", "queued", 2, "batch1"),
        ("four", "fixed", 1, "batch2"),
    ):
        store_injection(tmp_path, rgb, class_id, config, request,
                        source=source, trust_injected_labels=True, capture_group=group)
    root, _, samples = read_samples(tmp_path)
    assert len({r["sample_id"] for r in samples}) == 4
    assert [r["object_id"] for r in samples] == [
        "batch1-c1", "batch1-c1", "batch1-c2", "batch2-c1"]
    assert all(r["bbox_xywh"] is None and r["operator_verified"] for r in samples)
    assert all(r["annotation_source"] == "class_only" for r in samples)
    assert np.array_equal(cv2.cvtColor(cv2.imread(str(root / samples[0]["image"])),
                                     cv2.COLOR_BGR2RGB), rgb)


def test_untrusted_and_reject_stay_pending(tmp_path):
    rgb = np.zeros((32, 48, 3), dtype=np.uint8)
    for request, source, class_id, trust in (
        ("one", "fixed", 1, False), ("two", "queued", 0, True),
        ("three", "timeout", 0, True),
    ):
        result = store_injection(tmp_path, rgb, class_id, deepcopy(DEFAULT), request,
                                 source=source, trust_injected_labels=trust, capture_group="batch")
        assert not result["operator_verified"]
        assert (tmp_path / "pending" / (request + ".png")).exists()
        assert json.loads((tmp_path / "pending" / (request + ".json")).read_text())["class_id"] == class_id
    assert not (tmp_path / "samples.jsonl").exists()


def test_capture_authorization(tmp_path, monkeypatch):
    monkeypatch.setattr(injectable, "DATA_ROOT", tmp_path)
    controller = InjectionController([1, 2])
    destination = str(tmp_path / "dataset")
    with pytest.raises(ValueError, match="collection group"):
        controller.set_annotation(True, destination, True, "")
    assert not controller.annotation_enabled
    state = controller.set_annotation(True, destination, True, "batch1")
    assert state["trust_injected_labels"] and state["capture_group"] == "batch1"
    state = controller.set_annotation(False, destination, True, "batch1")
    assert not state["trust_injected_labels"]
    assert not list((tmp_path / "dataset").iterdir())


def test_annotation_writer_counts(tmp_path):
    rgb = np.zeros((32, 48, 3), dtype=np.uint8)
    writer = CaptureWriter()
    try:
        for request, trust in (("one", True), ("two", False)):
            assert writer.submit("annotation", store_injection, tmp_path, rgb, 1,
                                 deepcopy(DEFAULT), request, source="fixed",
                                 trust_injected_labels=trust, capture_group="batch")
        writer.jobs.join()
        stats = writer.state()["annotation"]
        assert stats["saved"] == 2
        assert stats["trainable"] == stats["pending"] == 1
        assert stats["failed"] == stats["dropped"] == 0
        assert stats["last_path"].endswith("pending/two.png")
    finally:
        writer.close()
