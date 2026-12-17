"""No-hardware commissioning tests."""
from small_item_classifier.config import load_config
from small_item_classifier.diagnose import collect
from small_item_classifier.runtime import class_map_id, make_classifier, synthetic_self_test


def test_self_test_without_camera():
    config = load_config()
    classifier = make_classifier(config["classifier"], search_roi=config["roi"])
    result = synthetic_self_test(classifier, config)
    assert result["type"] == "self_test"
    assert result["v"] == 1
    assert result["ok"]
    assert result["expected_class_id"] == result["class_id"]


def test_diagnostics_no_hardware_required():
    config = load_config()
    report = collect(config, port_override="/no-such-uart", probe_camera=False)
    assert report["schema"] == 1
    assert report["software_ok"]
    assert report["serial"]["exists"] is False
    assert report["device_ready"] is False


def test_class_map_hash_changes_only_when_labels_or_ids_change():
    import copy
    baseline = load_config()
    original = class_map_id(baseline)
    recalibrated = copy.deepcopy(baseline)
    recalibrated["classifier"]["classes"][0]["hue"] = 1
    assert class_map_id(recalibrated) == original
    modified = copy.deepcopy(baseline)
    modified["classifier"]["classes"][0]["label"] = "new_bin"
    assert class_map_id(modified) != original
