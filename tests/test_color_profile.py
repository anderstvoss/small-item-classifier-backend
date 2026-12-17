"""Color sorting JSON, crop masks and end-to-end desktop classification tests."""
import cv2
import numpy as np
import pytest

from small_item_classifier.config import load_config
from small_item_classifier.color_profile import (
    config_from_profile, default_profile, destination, load_profile,
    region_mask, routing_map_id, save_profile, classify_current_frame, validate_profile,
)
from small_item_classifier.desktop_core import DesktopProcessor


def image():
    return np.full((480, 640, 3), 245, dtype=np.uint8)


def profile():
    p = default_profile(load_config(), (640, 480))
    p["region"] = {
        "shape": "rectangle", "bounds": [100, 100, 250, 240],
        "margin_px": 0, "reference_size": [640, 480],
    }
    p["bins"].append({"id": 2, "name": "Other"})
    p["routes"] = {"1": 1, "2": 2, "3": 2}
    return validate_profile(p)


def red_at(x, y, side=16):
    frame = image()
    frame[y:y + side, x:x + side] = (255, 0, 0)
    return frame


def predict(p, frame):
    return DesktopProcessor(config_from_profile(p)).classify(frame)


def test_json_round_trip_and_routing(tmp_path):
    p = profile()
    target = tmp_path / "color.json"
    save_profile(target, p)
    loaded = load_profile(target)
    assert loaded == p
    assert destination(loaded, 1) == {"id": 1, "name": "Bin 1"}
    assert destination(loaded, 3)["id"] == 2
    assert destination(loaded, 4)["id"] == 0  # unmapped: reject
    assert destination(loaded, 0)["id"] == 0  # unknown: always reject
    assert routing_map_id(loaded) == routing_map_id(p)
    loaded["routes"]["1"] = 2
    assert routing_map_id(loaded) != routing_map_id(p)


def test_rectangle_gate_and_expansion_margin():
    p = profile()
    # A red patch immediately outside the drawn rectangle should not be seen.
    frame = red_at(354, 150, side=12)
    assert predict(p, frame).class_id == 0
    p["region"]["margin_px"] = 12
    result = predict(p, frame)
    assert result.class_id == 1
    assert result.details["region_shape"] == "rectangle"
    assert destination(p, result.class_id)["id"] == 1


def test_ellipse_masks_bbox_corners():
    p = profile()
    p["region"].update(shape="ellipse", bounds=[250, 170, 100, 100])
    # Inside ellipse bounding box but outside its curved edge.
    assert predict(p, red_at(251, 171, side=5)).class_id == 0
    assert predict(p, red_at(292, 210)).class_id == 1


def test_polygon_gates_foreground_and_preserves_full_frame_bbox():
    p = profile()
    p["region"] = {
        "shape": "polygon", "points": [[200, 100], [400, 100], [200, 300]],
        "reference_size": [640, 480], "margin_px": 0,
    }
    assert predict(p, red_at(365, 255)).class_id == 0
    result = predict(p, red_at(230, 140))
    assert result.class_id == 1
    assert result.details["bbox"][:2] == [230, 140]
    assert result.details["region_shape"] == "polygon"


def test_only_region_mask_pixels_count_toward_max_area():
    p = profile()
    p["region"] = {
        "shape": "rectangle", "bounds": [200, 200, 80, 80],
        "reference_size": [640, 480], "margin_px": 0,
    }
    p["thresholds"]["max_area_fraction"] = 0.02
    assert predict(p, red_at(220, 220, 15)).class_id == 0
    p["thresholds"]["max_area_fraction"] = 0.1
    assert predict(p, red_at(220, 220, 15)).class_id == 1


def test_per_color_hue_tolerance_rejects_wrong_hue():
    p = profile()
    p["colors"][0]["hue_tolerance"] = 2
    # OpenCV red hue 4 is deliberately outside a narrow red tolerance.
    hsv = np.zeros((480, 640, 3), dtype=np.uint8)
    hsv[:, :, 2] = 245
    hsv[200:220, 250:270] = (4, 255, 255)
    frame = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    assert predict(p, frame).class_id == 0
    p["colors"][0]["hue_tolerance"] = 15
    assert predict(p, frame).class_id == 1


def test_reference_frame_mismatch_refuses_silent_scaling():
    p = profile()
    frame = np.full((240, 320, 3), 255, dtype=np.uint8)
    with pytest.raises(ValueError, match="reference frame"):
        predict(p, frame)
    with pytest.raises(ValueError, match="reference frame"):
        region_mask(p["region"], 320, 240)


@pytest.mark.parametrize("edit", [
    lambda p: p.update(schema_version=77),
    lambda p: p["region"].update(bounds=[610, 0, 80, 40]),
    lambda p: p["region"].update(margin_px=-1),
    lambda p: p["region"].update(shape="banana"),
    lambda p: p["routes"].update({"1": 17}),
    lambda p: p["routes"].update({"777": 1}),
    lambda p: p["bins"].append({"id": 1, "name": "Duplicate"}),
    lambda p: p.update(reject_bin=1),
    lambda p: p["colors"].append({"id": 1, "label": "Duplicate", "hue": 0}),
    lambda p: p["thresholds"].update(open_kernel=4),
    lambda p: p["thresholds"].update(min_value=999),
    lambda p: p["thresholds"].update(max_hue_distance=float("nan")),
])
def test_profile_validation_fail_closed(edit):
    p = profile()
    edit(p)
    with pytest.raises(ValueError):
        validate_profile(p)


def test_invalid_json_file_rejected(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"schema_version": 1, "name": "invalid"}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_profile(path)
    path.write_text("{" + " " * (1024*1024 + 1), encoding="utf-8")
    with pytest.raises(ValueError, match="1 MiB"):
        load_profile(path)


def test_legacy_classifier_unmodified_without_profile():
    from small_item_classifier.runtime import classify_frame, make_classifier
    config = load_config()
    expected = classify_frame(make_classifier(config["classifier"], config["roi"]),
                              red_at(310, 220), config)
    actual = DesktopProcessor(config).classify(red_at(310, 220))
    assert (expected.class_id, expected.details["bbox"]) == (
        actual.class_id, actual.details["bbox"])


def test_default_profile_routes_every_class_to_reject():
    p = default_profile(load_config(), (640, 480))
    assert all(destination(p, c["id"])["id"] == 0 for c in p["colors"])
    assert destination(p, 0)["id"] == 0


def test_rect_and_ellipse_mask_dimensions():
    p = profile()
    rect, mask = region_mask(p["region"], 640, 480)
    assert rect == [100, 100, 250, 240]
    assert mask.shape == (240, 250)
    assert mask.all()
    p["region"]["shape"] = "ellipse"
    bounds, ellipse_mask = region_mask(p["region"], 640, 480)
    assert bounds[2] <= 252 and bounds[3] <= 242
    assert ellipse_mask.sum() < mask.sum()


def test_current_image_required_and_annotated_result():
    from small_item_classifier.color_profile_dialog import ColorProfileDialog
    assert ColorProfileDialog.__name__ == "ColorProfileDialog"
    p = profile()
    with pytest.raises(ValueError, match="no current"):
        classify_current_frame(p, None)
    result, bin_row = classify_current_frame(p, red_at(150, 150))
    assert result.class_id == 1
    assert result.details["bbox"] == [150, 150, 16, 16]
    assert bin_row["id"] == 1
    with pytest.raises(ValueError, match="reference frame"):
        classify_current_frame(p, red_at(150, 150)[:240, :320])


def test_lighting_json_roundtrip_overrides_yaml_without_losing_bin_mapping(tmp_path):
    base = load_config()
    base["lighting"]["rgb"] = [5, 6, 7]
    p = default_profile(base, (640, 480))
    p["lighting"] = {
        "enabled": True, "rgb": [16, 64, 192], "pixel_count": 12,
        "settle_ms": 350,
    }
    p["routes"]["1"] = 1
    path = tmp_path / "sort-and-light.json"
    save_profile(path, p)
    loaded = load_profile(path)
    combined = config_from_profile(loaded, base)
    assert loaded["lighting"] == p["lighting"]
    assert combined["lighting"] == p["lighting"]
    assert combined["classifier"]["region"] == p["region"]
    assert combined["classifier"]["classes"] == p["colors"]
    assert destination(loaded, 1)["id"] == 1
    assert routing_map_id(loaded) == routing_map_id(p)
    p["lighting"]["rgb"] = [255, 0, 0]
    assert routing_map_id(loaded) == routing_map_id(p)


def test_legacy_color_profile_without_lighting_inherits_yaml():
    p = profile()
    p.pop("lighting", None)
    base = load_config()
    base["lighting"].update({"enabled": True, "rgb": [22, 33, 44]})
    assert validate_profile(p) == p
    merged = config_from_profile(p, base)
    assert merged["lighting"] == base["lighting"]


@pytest.mark.parametrize("value", [
    {"enabled": True, "rgb": [256, 0, 0], "pixel_count": 12, "settle_ms": 0},
    {"enabled": "true", "rgb": [1, 2, 3], "pixel_count": 12, "settle_ms": 0},
    {"enabled": True, "rgb": [1, 2, 3], "pixel_count": 10, "settle_ms": 0},
    {"enabled": True, "rgb": [1, 2, 3], "pixel_count": 12, "settle_ms": -1},
])
def test_json_profile_rejects_invalid_ring_settings(value):
    p = profile()
    p["lighting"] = value
    with pytest.raises(ValueError, match="lighting"):
        validate_profile(p)


def test_setup_dialog_collect_preserves_center_bins_and_rgb_without_tk():
    """Exercise the actual dialog serializer without requiring a display."""
    from types import SimpleNamespace
    from small_item_classifier.color_profile import THRESHOLD_FIELDS
    from small_item_classifier.color_profile_dialog import ColorProfileDialog
    p = profile()
    def getter(value):
        return SimpleNamespace(get=lambda: value)
    dialog = ColorProfileDialog.__new__(ColorProfileDialog)
    dialog.profile = p
    dialog.name_var = getter(p["name"])
    dialog.shape_var = getter(p["region"]["shape"])
    dialog.margin_var = getter(str(p["region"]["margin_px"]))
    dialog.threshold_vars = {
        k: getter(str(p["thresholds"][k])) for k in THRESHOLD_FIELDS
    }
    dialog.center_vars = [getter(str(v)) for v in p["thresholds"]["expected_center"]]
    dialog.light_enabled = getter(True)
    dialog.light_rgb = getter("18, 42, 120")
    dialog.light_settle = getter("350")
    combined = dialog.collect()
    assert combined["thresholds"]["expected_center"] == [0.5, 0.5]
    assert combined["routes"] == p["routes"]
    assert combined["bins"] == p["bins"]
    assert combined["region"] == p["region"]
    assert combined["lighting"] == {
        "enabled": True, "rgb": [18, 42, 120],
        "pixel_count": 12, "settle_ms": 350,
    }


def test_expected_center_saved_and_used_for_candidate_selection():
    p = profile()
    p["thresholds"]["expected_center"] = [0.0, 0.0]
    p["thresholds"]["max_center_distance_fraction"] = 0.1
    assert predict(p, red_at(110, 110)).class_id == 1
    assert predict(p, red_at(300, 300)).class_id == 0


def test_example_json_and_small_image_reference():
    from pathlib import Path
    p = load_profile(Path(__file__).parents[1] / "configs" / "color-sort.example.json")
    assert p["region"]["reference_size"] == [640, 480]
    assert p["thresholds"]["expected_center"] == [0.5, 0.5]
    smaller = default_profile(load_config(), (120, 90))
    assert smaller["region"]["bounds"] == [0, 0, 120, 90]
