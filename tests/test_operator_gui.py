"""Operator GUI contract tests; no Pi hardware, display or serial port needed."""
from copy import deepcopy
from pathlib import Path

import cv2
import numpy as np
import pytest

from small_item_classifier.config import load_config
from small_item_classifier.injectable import InjectionController, store_injection
from small_item_classifier.localized_hsv import LocalizedHSVClassifier
from small_item_classifier.operational_profile import export_profile, import_profile
from small_item_classifier.profile_document import (ProfileDraft, read_profile,
                                                    save_profile_document)


def test_injectable_fifo_lifo_pending_and_timeout():
    c = InjectionController([1, 2, 3], timeout_s=10)
    frame = np.zeros((10, 10, 3), dtype=np.uint8)
    assert c.state()["mode"] == "automated"
    c.set_mode("injectable")
    c.enqueue([1, 2, 3])
    assert c.begin(frame)[0] == 1
    c.set_policy("lifo")
    assert c.begin(frame)[0] == 3
    assert c.state()["queue"] == [2]
    assert c.begin(frame)[0] == 2
    value, pending = c.begin(frame, seq=17, now=100)
    assert value is None and pending["seq"] == 17
    with pytest.raises(ValueError, match="pending"):
        c.set_mode("automated")
    with pytest.raises(ValueError, match="stale"):
        c.answer("wrong", 1)
    with pytest.raises(ValueError, match="pending"):
        c.begin(frame)
    assert c.expire(now=109) is None
    assert c.expire(now=110)[0] == 0
    assert c.state()["pending"] is None
    c.set_mode("automated")
    assert c.state()["mode"] == "automated"


def test_class_validation_and_queue_bounds():
    c = InjectionController([1, 2], timeout_s=10)
    with pytest.raises(ValueError):
        c.enqueue([9])
    with pytest.raises(ValueError):
        c.enqueue(["1"])
    with pytest.raises(ValueError, match="capacity"):
        c.enqueue([1] * 257)
    c.set_mode("injectable")
    _, pending = c.begin(np.zeros((2, 2, 3), dtype=np.uint8))
    with pytest.raises(ValueError):
        c.answer(pending["id"], 8)
    assert c.answer(pending["id"], 2)[0] == 2


def test_toml_json_roundtrip_and_staging(tmp_path):
    baseline = load_config()
    doc = export_profile(baseline, name="Default operator")
    for extension in (".json", ".toml"):
        path = tmp_path / ("profile" + extension)
        save_profile_document(path, doc)
        loaded = read_profile(path, baseline)
        assert import_profile(loaded, baseline)[0] == baseline
        assert loaded["name"] == "Default operator"
        workspace = ProfileDraft(loaded, path)
        assert not workspace.dirty
        workspace.draft["config"]["classifier"]["classes"].reverse()
        assert workspace.dirty
        workspace.mark_saved(path)
        assert not workspace.dirty


def test_changed_model_crop_requires_retraining():
    config = load_config()
    config["classifier"]["backend"] = "onnx"
    config["classifier"]["model"] = "/tmp/model.onnx"
    doc = export_profile(config, model_training_roi=deepcopy(config["roi"]))
    workspace = ProfileDraft(doc)
    assert not workspace.invalid_model_crop()
    workspace.draft["config"]["roi"] = [0, 0, 100, 100]
    assert workspace.invalid_model_crop()
    with pytest.raises(ValueError, match="retrain"):
        import_profile(workspace.draft, config)


def test_priority_hue_checks_rules_in_order():
    config = load_config()["classifier"]
    config["region"] = None
    config["ordered_priority"] = True
    config["classes"] = [
        {"id": 1, "label": "first", "hue": 0, "hue_tolerance": 10,
         "min_area": 1000},
        {"id": 2, "label": "second", "hue": 0, "hue_tolerance": 10, "min_area": 10},
    ]
    rgb = np.full((200, 200, 3), 255, dtype=np.uint8)
    rgb[90:110, 90:110] = (255, 0, 0)
    result = LocalizedHSVClassifier(config).classify(rgb)
    assert result.class_id == 2
    config["classes"][0]["min_area"] = 10
    result = LocalizedHSVClassifier(config).classify(rgb)
    assert result.class_id == 1
    assert result.details["matched_priority"] == 1


def test_dataset_preserves_full_frame_and_marks_missing_box_unverified(tmp_path):
    config = load_config()
    frame = np.full((48, 64, 3), 255, dtype=np.uint8)
    record = store_injection(tmp_path, frame, 1, config, "sample-a", source="queued")
    assert record["operator_verified"] is False
    raw = cv2.imread(record["image"])
    assert raw.shape[:2] == (48, 64)
    verified = store_injection(tmp_path, frame, 1, config, "sample-b",
                               bbox=[4, 5, 11, 12], source="operator", object_id="physical-a")
    assert verified["bbox_xywh"] == [4, 5, 11, 12]
    assert (tmp_path / "samples.jsonl").is_file()


def test_image_boot_defaults_to_operator_without_legacy_flag():
    root = Path(__file__).resolve().parents[1]
    hook = (root / "image/hooks/customize90-classifier").read_text()
    local = (root / "image/build-local.sh").read_text()
    build = (root / "image/build.sh").read_text()
    unit = (root / "image/rootfs-overlay/etc/systemd/system/small-item-classifier.service").read_text()
    assert hook.count("/opt/small-item-classifier/current/.venv/bin/small-item-operator --config") == 2
    assert "--legacy-gui" not in local and "--legacy-gui" not in build
    assert "SIC_PREVIEW_FPS=30" in unit
    assert "ReadWritePaths=/run /var/lib/small-item-classifier/datasets" in unit
    operator = (root / "src/small_item_classifier/operator_gui.py").read_text()
    compile(operator, "operator_gui.py", "exec")
    assert "small_item_classifier.operator_gui:main" in (root / "pyproject.toml").read_text()


def test_class_only_injection_requires_physical_id_and_omits_coco_box(tmp_path):
    import json
    from small_item_classifier.training_data import read_samples
    from small_item_classifier.train_dataset import write_external_exports
    config = load_config()
    frame = np.full((48, 64, 3), 255, dtype=np.uint8)
    pending = store_injection(tmp_path, frame, 1, config, "unidentified")
    assert pending["operator_verified"] is False
    record = store_injection(tmp_path, frame, 1, config, "identified", object_id="piece-1")
    assert record["bbox_xywh"] is None
    assert record["annotation_source"] == "class_only"
    root, profile, records = read_samples(tmp_path)
    assert len(records) == 1 and records[0]["object_id"] == "piece-1"
    out = tmp_path / "export"
    out.mkdir()
    write_external_exports(out, root, records, profile, [0], [], [])
    coco = json.loads((out / "coco.json").read_text())
    assert coco["annotations"] == [] and coco["images"] == []
    assert json.loads((out / "fine_tune.jsonl").read_text())["bbox_xywh"] is None


def test_injection_timeout_defaults_to_legacy_mcu_safe_window():
    c = InjectionController([1])
    c.set_mode("injectable")
    c.begin(np.zeros((2, 2, 3), dtype=np.uint8), now=10)
    assert c.expire(now=11.9) is None
    assert c.expire(now=12)[0] == 0
    for bad in (0, 60, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="timeout"):
            InjectionController([1], timeout_s=bad)


def test_developer_mode_cannot_consume_injections():
    c = InjectionController([1, 2])
    c.enqueue([1])
    assert c.set_mode("developer")["mode"] == "developer"
    with pytest.raises(ValueError, match="injectable"):
        c.begin(np.zeros((2, 2, 3), dtype=np.uint8))
    assert c.state()["queue"] == [1]
    c.set_mode("injectable")
    _, pending = c.begin(np.zeros((2, 2, 3), dtype=np.uint8))
    assert pending["source"] == "queued"
    c.begin(np.zeros((2, 2, 3), dtype=np.uint8))
    with pytest.raises(ValueError, match="pending"):
        c.set_mode("developer")


def test_fixed_class_preempts_queue_and_zero_is_valid():
    c = InjectionController([1, 2], timeout_s=10)
    with pytest.raises(ValueError):
        c.set_fixed_class(True, 1)
    c.set_mode("injectable")
    c.enqueue([2])
    c.set_fixed_class(True, 0)
    frame = np.zeros((4, 4, 3), dtype=np.uint8)
    for _ in range(3):
        decision, request = c.begin(frame)
        assert decision == 0 and request["source"] == "fixed"
    assert c.state()["queue"] == [2]
    with pytest.raises(ValueError):
        c.set_fixed_class(True, 9)
    assert c.state()["fixed_class"] == 0
    c.set_fixed_class(False)
    assert c.begin(frame)[0] == 2
    c.set_fixed_class(True, 1)
    c.set_mode("automated")
    assert c.state()["fixed_class"] is None


def test_continuous_capture_unlabeled(tmp_path, monkeypatch):
    from small_item_classifier import injectable
    monkeypatch.setattr(injectable, "DATA_ROOT", tmp_path)
    c = InjectionController([1])
    with pytest.raises(ValueError):
        c.set_continuous(True, str(tmp_path), 1)
    c.set_mode("injectable")
    with pytest.raises(ValueError):
        c.set_continuous(True, str(tmp_path.parent), 1)
    with pytest.raises(ValueError):
        c.set_continuous(True, str(tmp_path), float("nan"))
    c.set_continuous(True, str(tmp_path), 1)
    assert c.capture_due(10)
    c.mark_capture(10)
    assert not c.capture_due(10.5)
    assert c.capture_due(11)
    frame = np.zeros((4, 6, 3), dtype=np.uint8)
    frame[:, :] = (200, 10, 30)
    writer = injectable.CaptureWriter()
    try:
        assert writer.submit("continuous", injectable.store_continuous, tmp_path, frame)
        assert writer.submit("continuous", injectable.store_continuous, tmp_path, frame)
    finally:
        writer.close()
    assert writer.state()["continuous"]["saved"] == 2
    images = list(tmp_path.glob("*.png"))
    assert len(images) == 2
    assert np.array_equal(cv2.cvtColor(cv2.imread(str(images[0])), cv2.COLOR_BGR2RGB), frame)
    assert not (tmp_path / "samples.jsonl").exists()
    c.set_mode("automated")
    assert not c.capture_due(100)


def test_capture_writer_reports_backpressure_and_failure():
    import threading
    from small_item_classifier.injectable import CaptureWriter
    started = threading.Event()
    release = threading.Event()

    def blocked():
        started.set()
        assert release.wait(2)

    def failed():
        raise OSError("disk full")

    writer = CaptureWriter()
    try:
        assert writer.submit("continuous", blocked)
        assert started.wait(1)
        for _ in range(4):
            assert writer.submit("continuous", lambda: None)
        assert not writer.submit("continuous", lambda: None)
        assert writer.submit("annotation", failed)
    finally:
        release.set()
        writer.close()
    stats = writer.state()
    assert stats["continuous"]["dropped"] == 1
    assert stats["annotation"]["failed"] == 1
    assert stats["annotation"]["error"] == "disk full"


def test_capture_free_space_reserve(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from small_item_classifier import injectable

    monkeypatch.setattr(injectable.shutil, "disk_usage",
                        lambda _: SimpleNamespace(free=100))
    frame = np.zeros((4, 6, 3), dtype=np.uint8)
    with pytest.raises(OSError, match="disk reserve"):
        injectable.store_continuous(tmp_path, frame)
    assert not list(tmp_path.glob("*.png"))


def test_manual_capture_directory_and_writer(tmp_path, monkeypatch):
    from small_item_classifier import injectable

    monkeypatch.setattr(injectable, "DATA_ROOT", tmp_path)
    controller = injectable.InjectionController([1, 2])
    target = tmp_path / "manual"
    with pytest.raises(ValueError, match="injectable"):
        controller.manual_capture_directory(str(target))
    controller.set_mode("injectable")
    with pytest.raises(ValueError, match="inside"):
        controller.manual_capture_directory(str(tmp_path.parent))
    directory = controller.manual_capture_directory(str(target))
    frame = np.full((8, 12, 3), (200, 30, 10), dtype=np.uint8)
    controller.enqueue([1])
    writer = injectable.CaptureWriter()
    try:
        request_id = writer.submit_manual(directory, frame)
    finally:
        writer.close()
    result = writer.state()["manual"]
    assert result["request_id"] == request_id
    assert result["status"] == "saved"
    assert result["saved"] == 1
    assert np.array_equal(cv2.cvtColor(cv2.imread(result["path"]), cv2.COLOR_BGR2RGB), frame)
    assert controller.state()["queue"] == [1]
    assert not (target / "samples.jsonl").exists()


def test_manual_capture_write_error_is_reported(tmp_path, monkeypatch):
    from small_item_classifier import injectable

    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(injectable, "store_continuous", fail)
    writer = injectable.CaptureWriter()
    try:
        request_id = writer.submit_manual(tmp_path, np.zeros((4, 6, 3), dtype=np.uint8))
    finally:
        writer.close()
    result = writer.state()["manual"]
    assert result["request_id"] == request_id
    assert result["status"] == "failed"
    assert result["path"] is None
    assert result["error"] == "disk full"
