from copy import deepcopy
import numpy as np
import pytest

from small_item_classifier.builtin_profiles import PRESETS, builtin_directory, stage_builtin_profile
from small_item_classifier.config import load_config
from small_item_classifier.operational_profile import import_profile, load_document
from small_item_classifier.runtime import make_classifier, classify_frame


@pytest.mark.parametrize("label", PRESETS)
def test_bundled_presets(label):
    baseline = load_config()
    baseline["camera"].update(backend="usb", device="/dev/video7")
    baseline["serial"]["port"] = "/dev/custom-uart"
    baseline["lighting"].update(enabled=False, rgb=[17, 23, 42], settle_ms=123)
    before = deepcopy(baseline)
    raw = load_document(builtin_directory() / PRESETS[label])
    cfg, _, _ = import_profile(raw, baseline)
    c = make_classifier(cfg["classifier"], search_roi=cfg["roi"])
    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    assert classify_frame(c, blank, cfg).class_id == 0
    staged = stage_builtin_profile(label, baseline)
    assert baseline == before
    for key in ("camera", "serial"):
        assert staged["config"][key] == before[key]
    assert staged["config"]["lighting"] == cfg["lighting"] == {
        "enabled": True, "rgb": [2, 2, 2], "pixel_count": 12,
        "settle_ms": 250,
        "editor": {"hue_deg": 0.0, "saturation_pct": 0.0,
                   "value_pct": 10.74, "brightness_pct": 7.21},
    }
    assert staged["config"]["foreground_guard"] == cfg["foreground_guard"]
    if cfg["classifier"]["backend"] == "classical":
        assert staged["model_training_roi"] == cfg["roi"]
        assert staged["config"]["classifier"]["model_sha256"] == cfg["classifier"]["model_sha256"]


def test_preset_rejects_resolution_mismatch():
    baseline = load_config()
    baseline["camera"]["width"] = 800
    with pytest.raises(ValueError, match="calibrated"):
        stage_builtin_profile("Localized HSV — generous", baseline)
