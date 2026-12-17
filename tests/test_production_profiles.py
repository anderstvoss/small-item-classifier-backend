"""Production profile method, import/export and fail-safe UART regression tests."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from small_item_classifier.color_profile import (
    config_from_profile, default_profile, destination, load_profile, save_profile,
    validate_profile,
)
from small_item_classifier.config import load_config


def test_new_profile_includes_method_and_profile_scoped_lighting(tmp_path):
    p = default_profile(load_config(), (640, 480))
    assert p["method"] == {"backend": "localized_hsv"}
    p["name"] = "Yellow sorting (warm white)"
    p["lighting"].update(enabled=True, rgb=[230, 200, 120], settle_ms=400)
    p["colors"] = [{"id": 1, "label": "Yellow", "hue": 30, "hue_tolerance": 8}]
    p["routes"] = {"1": 1}
    path = tmp_path / "production.json"
    save_profile(path, p)
    assert load_profile(path) == p
    assert destination(p, 1)["id"] == 1
    assert destination(p, 0)["id"] == 0
    combined = config_from_profile(load_profile(path), load_config())
    assert combined["lighting"]["rgb"] == [230, 200, 120]
    assert combined["classifier"]["backend"] == "localized_hsv"


def test_legacy_profile_without_method_or_lighting_is_preserved():
    p = default_profile(load_config(), (640, 480))
    del p["method"]
    del p["lighting"]
    assert validate_profile(p) == p
    base = load_config()
    base["lighting"]["rgb"] = [42, 50, 90]
    config = config_from_profile(p, base)
    assert config["classifier"]["backend"] == "localized_hsv"
    assert config["lighting"] == base["lighting"]


def test_onnx_method_maps_model_output_order_to_uart_codes():
    p = default_profile(load_config(), (640, 480))
    p["method"] = {
        "backend": "onnx",
        "model": "models/items.onnx",
        "confidence_threshold": 0.85,
    }
    p["colors"] = [{"id": 4, "label": "Metal"}, {"id": 2, "label": "Plastic"}]
    p["routes"] = {"4": 1, "2": 0}
    p["region"] = {
        "shape": "rectangle", "bounds": [20, 30, 100, 80],
        "margin_px": 0, "reference_size": [640, 480],
    }
    v = validate_profile(p)
    config = config_from_profile(v, load_config())
    assert config["classifier"]["backend"] == "onnx"
    assert config["classifier"]["model"] == "models/items.onnx"
    assert config["classifier"]["threshold"] == pytest.approx(0.85)
    assert config["classifier"]["classes"] == v["colors"]
    assert config["roi"] == [20, 30, 100, 80]
    assert config["classifier"]["region"] is None
    assert destination(v, 2)["id"] == 0


@pytest.mark.parametrize("edit", [
    lambda p: p["method"].update(backend="remote_vlm"),
    lambda p: p["method"].update(model=""),
    lambda p: p["method"].update(confidence_threshold=2),
    lambda p: p["method"].update(confidence_threshold=float("nan")),
    lambda p: p["region"].update(shape="ellipse"),
    lambda p: p["region"].update(margin_px=5),
])
def test_invalid_onnx_method_and_geometry_rejected(edit):
    p = default_profile(load_config(), (640, 480))
    p["method"] = {"backend": "onnx", "model": "items.onnx",
                   "confidence_threshold": 0.7}
    edit(p)
    with pytest.raises(ValueError):
        validate_profile(p)


def test_byte_uart_profiles_reject_output_codes_above_9_after_merge():
    p = default_profile(load_config(), (640, 480))
    p["colors"][0]["id"] = 12
    p["routes"]["12"] = p["routes"].pop("1")
    p = validate_profile(p)
    cfg = load_config()
    cfg["serial"]["protocol"] = "byte"
    with pytest.raises(ValueError, match="0 to 9"):
        config_from_profile(p, cfg)
    # JSON UART continues to support larger class IDs.
    cfg["serial"]["protocol"] = "json"
    assert config_from_profile(p, cfg)["classifier"]["classes"][0]["id"] == 12


def test_staging_profile_does_not_modify_active_config():
    """Tk-free test of the workspace's staged data model."""
    from small_item_classifier.profile_workspace import ProfileWorkspace

    class Variable:
        def __init__(self):
            self.value = None

        def set(self, value):
            self.value = value

    class Table:
        def __init__(self):
            self.rows = []

        def get_children(self):
            return list(range(len(self.rows)))

        def delete(self, *unused):
            self.rows.clear()

        def insert(self, parent, index, values):
            self.rows.append(values)

    config = load_config()
    before = deepcopy(config)
    editor = ProfileWorkspace.__new__(ProfileWorkspace)
    editor.app = SimpleNamespace(config=config)
    editor.title = Variable()
    editor.path_text = Variable()
    editor.method_text = Variable()
    editor.test_text = Variable()
    editor.lighting_enabled = Variable()
    editor.lighting_rgb = Variable()
    editor.lighting_settle = Variable()
    editor.table = Table()
    profile = default_profile(config, (640, 480))
    profile["lighting"]["rgb"] = [22, 33, 44]
    editor.set_draft(profile)
    assert config == before
    assert editor.lighting_rgb.value == "22,33,44"
    assert len(editor.table.rows) == len(profile["colors"])
    assert "localized_hsv" in editor.method_text.value
