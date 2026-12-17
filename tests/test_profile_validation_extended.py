"""Profile validation and model-file resolution regressions."""
from copy import deepcopy
import json

import pytest

from small_item_classifier.config import load_config
from small_item_classifier.color_profile import default_profile, config_from_profile
from small_item_classifier.operational_profile import export_profile, import_profile, load_document


@pytest.mark.parametrize("edit", [
    lambda c: c["serial"].update(heartbeat_s=0),
    lambda c: c["classifier"].update(open_kernel=4),
    lambda c: c["classifier"].update(distance_weight=-1),
    lambda c: c["classifier"].update(expected_center=[0.5, 2]),
    lambda c: c["classifier"]["classes"][0].update(min_area=5, max_area=3),
])
def test_bad_localized_profile_rejected(edit):
    cfg = load_config()
    candidate = deepcopy(cfg)
    edit(candidate)
    with pytest.raises(ValueError):
        import_profile(export_profile(candidate), cfg)


def test_inconsistent_routing_rejected_at_import():
    base = load_config()
    routing = default_profile(base, (640, 480))
    cfg = config_from_profile(routing, base)
    cfg["classifier"]["classes"][0]["hue"] = 10
    with pytest.raises(ValueError, match="disagree"):
        import_profile(export_profile(cfg, routing), base)


def test_relative_model_path_resolves_from_profile_directory(tmp_path):
    cfg = load_config()
    cfg["classifier"].update(backend="onnx", model="model.onnx")
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(export_profile(cfg)))
    imported, _, _ = import_profile(load_document(path), cfg)
    assert imported["classifier"]["model"] == str(tmp_path / "model.onnx")
