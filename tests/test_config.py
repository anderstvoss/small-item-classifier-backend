from pathlib import Path
import pytest
from small_item_classifier.config import load_config


def test_defaults():
    cfg = load_config()
    assert cfg["serial"]["protocol"] == "byte"
    assert cfg["camera"]["width"] == 640
    assert cfg["classifier"]["classes"][0]["id"] == 1


def test_merged_configuration(tmp_path: Path):
    conf = tmp_path / "config.yaml"
    conf.write_text("camera:\n  width: 320\n")
    cfg = load_config(conf)
    assert cfg["serial"]["protocol"] == "byte"
    assert cfg["camera"]["width"] == 320
    assert cfg["camera"]["height"] == 480


def test_duplicate_ids_are_rejected(tmp_path: Path):
    path = tmp_path / "bad.yaml"
    path.write_text("classifier:\n  classes:\n    - {id: 1, label: A, hue: 1}\n    - {id: 1, label: B, hue: 2}\n")
    with pytest.raises(ValueError):
        load_config(path)


@pytest.mark.parametrize("rgb", [
    [-1, 0, 1], [0, 256, 0], [True, 0, 0], [0, 0], "255,0,0",
    [0, 0, 0.0],
])
def test_invalid_lighting_rgb_rejected(tmp_path, rgb):
    import json
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"lighting": {"enabled": True, "rgb": rgb}}))
    with pytest.raises(ValueError, match="lighting.rgb"):
        load_config(path)


def test_lighting_json_profile_load_and_merge(tmp_path):
    import json
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"lighting": {"enabled": True, "rgb": [3, 12, 40],
                                              "settle_ms": 500}}))
    cfg = load_config(path)
    assert cfg["lighting"] == {"enabled": True, "rgb": [3, 12, 40],
                               "pixel_count": 12, "settle_ms": 500}
    assert cfg["classifier"]["backend"] == "localized_hsv"


def test_lighting_enabled_requires_bool(tmp_path):
    path = tmp_path / "invalid.yaml"
    path.write_text("lighting:\n  enabled: yes-no\n")
    with pytest.raises(ValueError, match="lighting.enabled"):
        load_config(path)


def test_sorting_json_not_accepted_as_machine_configuration(tmp_path):
    import json
    path = tmp_path / "sort-profile.json"
    path.write_text(json.dumps({"schema_version": 1, "bins": [], "routes": {}}))
    with pytest.raises(ValueError, match="--profile"):
        load_config(path)


def test_byte_protocol_range_validation(tmp_path):
    config = tmp_path / "byte.yaml"
    config.write_text("serial:\n  protocol: byte\n")
    assert load_config(config)["serial"]["protocol"] == "byte"
    config.write_text("serial:\n  protocol: byte\nclassifier:\n  classes:\n    - {id: 10, label: beyond_byte, hue: 0}\n")
    with pytest.raises(ValueError, match="byte UART class ID"):
        load_config(config)


def test_unknown_serial_protocol_rejected(tmp_path):
    config = tmp_path / "bad.yaml"
    config.write_text("serial:\n  protocol: auto\n")
    with pytest.raises(ValueError, match="serial.protocol"):
        load_config(config)


def test_json_protocol_explicit_opt_in(tmp_path):
    config = tmp_path / "json.yaml"
    config.write_text("serial:\n  protocol: json\nclassifier:\n  classes:\n    - {id: 10, label: beyond_byte, hue: 0}\n")
    assert load_config(config)["serial"]["protocol"] == "json"
    assert load_config(config)["classifier"]["classes"][0]["id"] == 10
