"""Versioned, fail-closed JSON profiles for color-and-crop sorting.

These profiles specify recognition and *logical* bin routing. The MCU owns
physical movement and must independently apply/validate the route table.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np


PROFILE_VERSION = 1
THRESHOLD_FIELDS = (
    "min_saturation", "min_value", "min_area", "max_area_fraction",
    "min_concentration", "max_hue_distance", "min_dominance_ratio",
    "open_kernel", "close_kernel", "max_center_distance_fraction",
    "distance_weight",
)


def _number(value, name, lower, upper, *, integer=False, lower_open=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric")
    if integer and not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    value = float(value)
    if not np.isfinite(value) or (value <= lower if lower_open else value < lower) or value > upper:
        raise ValueError(f"{name} must be in {'(' if lower_open else '['}{lower}, {upper}]")
    return int(value) if integer else value


def validate_region(region: dict) -> dict:
    """Check pixel geometry against its reference frame (no silent rescaling)."""
    if not isinstance(region, dict):
        raise ValueError("region must be an object")
    region = deepcopy(region)
    size = region.get("reference_size")
    if not isinstance(size, list) or len(size) != 2:
        raise ValueError("region.reference_size must be [width,height]")
    width = _number(size[0], "reference width", 1, 16384, integer=True)
    height = _number(size[1], "reference height", 1, 16384, integer=True)
    shape = region.get("shape")
    if shape not in ("rectangle", "ellipse", "polygon"):
        raise ValueError("region.shape must be rectangle, ellipse, or polygon")
    _number(region.get("margin_px", 0), "margin_px", 0, 128, integer=True)
    if shape in ("rectangle", "ellipse"):
        bounds = region.get("bounds")
        if not isinstance(bounds, list) or len(bounds) != 4:
            raise ValueError("region.bounds must be [x,y,width,height]")
        x, y, w, h = (_number(v, f"bounds[{i}]", 0, 16384, integer=True)
                       for i, v in enumerate(bounds))
        if w < 1 or h < 1 or x + w > width or y + h > height:
            raise ValueError("region.bounds is outside the reference image")
    else:
        points = region.get("points")
        if not isinstance(points, list) or not 3 <= len(points) <= 128:
            raise ValueError("polygon requires 3–128 points")
        for i, point in enumerate(points):
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError(f"polygon point {i} must be [x,y]")
            x = _number(point[0], f"point[{i}].x", 0, width - 1, integer=True)
            y = _number(point[1], f"point[{i}].y", 0, height - 1, integer=True)
        pts = np.asarray(points, dtype=np.int32)
        if abs(cv2.contourArea(pts)) < 1.0:
            raise ValueError("polygon has zero area")
    region["reference_size"] = [width, height]
    return region


def region_mask(region: dict, frame_width: int, frame_height: int):
    """Return (ROI bounding box, boolean mask within ROI).

    Margin expands the drawn region in all directions; image edges clamp it.
    The *mask*, rather than just the bounding box, gates pixel segmentation.
    """
    region = validate_region(region)
    if region["reference_size"] != [frame_width, frame_height]:
        raise ValueError(
            f"profile reference frame {region['reference_size']} differs from "
            f"current image {[frame_width, frame_height]}; capture/reconfigure for this resolution"
        )
    mask = np.zeros((frame_height, frame_width), dtype=np.uint8)
    shape = region["shape"]
    if shape in ("rectangle", "ellipse"):
        x, y, w, h = region["bounds"]
        if shape == "rectangle":
            mask[y:y + h, x:x + w] = 1
        else:
            # Use actual drawn width/height, including tiny/narrow ellipses.
            # Shift=1 encodes half-pixel center/radius for even dimensions,
            # keeping the oval within exactly the selected rectangle.
            cv2.ellipse(mask, (2 * x + w - 1, 2 * y + h - 1),
                        (w - 1, h - 1), 0, 0, 360, 1, -1, shift=1)
    else:
        cv2.fillPoly(mask, [np.asarray(region["points"], dtype=np.int32)], 1)
    margin = region.get("margin_px", 0)
    if margin:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                                             (2 * margin + 1, 2 * margin + 1))
        mask = cv2.dilate(mask, kernel)
    pixels = cv2.findNonZero(mask)
    if pixels is None:
        raise ValueError("detection region is empty")
    x, y, w, h = cv2.boundingRect(pixels)
    return [x, y, w, h], mask[y:y + h, x:x + w].astype(bool)


def default_profile(config: dict, frame_size: tuple[int, int]) -> dict:
    """Safe initial routing sends every class to reject until assigned."""
    width, height = map(int, frame_size)
    classifier = config["classifier"]
    roi = config.get("roi")
    if (roi is not None and
            (roi[0] < 0 or roi[1] < 0 or roi[0] + roi[2] > width or
             roi[1] + roi[3] > height)):
        roi = None  # Legacy default may not fit a desktop still image.
    region = deepcopy(classifier.get("region"))
    if region is not None and region.get("reference_size") != [width, height]:
        region = None  # Never silently carry geometry across resolutions.
    if region is None:
        region = {
            "shape": "rectangle",
            "bounds": deepcopy(roi) if roi is not None else [0, 0, width, height],
            "margin_px": 0,
            "reference_size": [width, height],
        }
    method = (
        {"backend": classifier["backend"], "model": classifier["model"],
         "confidence_threshold": float(classifier.get("threshold", 0.7))}
        if classifier.get("backend") in ("onnx", "classical") and classifier.get("model")
        else {"backend": "localized_hsv"}
    )
    return validate_profile({
        "schema_version": PROFILE_VERSION,
        "method": method,
        "lighting": deepcopy(config["lighting"]),
        "name": "Color sorting",
        "region": region,
        "thresholds": {
            **{key: classifier[key] for key in THRESHOLD_FIELDS},
            "expected_center": deepcopy(classifier.get("expected_center") or [0.5, 0.5]),
        },
        "colors": deepcopy(classifier["classes"]),
        "bins": [{"id": 0, "name": "Reject"}, {"id": 1, "name": "Bin 1"}],
        "routes": {str(row["id"]): 0 for row in classifier["classes"]},
        "reject_bin": 0,
    })


def validate_profile(profile: dict) -> dict:
    if not isinstance(profile, dict):
        raise ValueError("profile must be a JSON object")
    result = deepcopy(profile)
    if type(result.get("schema_version")) is not int or result["schema_version"] != PROFILE_VERSION:
        raise ValueError(f"unsupported profile schema; expected {PROFILE_VERSION}")
    if not isinstance(result.get("name"), str) or not result["name"].strip():
        raise ValueError("profile.name must be nonempty")
    if len(result["name"]) > 120:
        raise ValueError("profile.name too long")
    # Optional for version-1 profiles. Legacy profiles remain localized HSV.
    method = result.get("method", {"backend": "localized_hsv"})
    if not isinstance(method, dict):
        raise ValueError("method must be an object")
    if method.get("backend") not in ("localized_hsv", "onnx", "classical"):
        raise ValueError("method.backend must be localized_hsv, onnx or classical")
    if method["backend"] in ("onnx", "classical"):
        model = method.get("model")
        if not isinstance(model, str) or not model.strip() or len(model) > 2048:
            raise ValueError("method.model must be a nonempty model artifact path")
        _number(method.get("confidence_threshold", 0.7),
                "method.confidence_threshold", 0, 1, lower_open=True)
        if "model_sha256" in method:
            import re
            if not isinstance(method["model_sha256"], str) or not re.fullmatch(
                    r"[0-9a-f]{64}", method["model_sha256"]):
                raise ValueError("method.model_sha256 must be a lowercase SHA-256 digest")
    elif set(method) != {"backend"}:
        raise ValueError("localized_hsv method accepts only backend")
    # Optional for PR15 profiles: missing lighting inherits appliance YAML.
    if "lighting" in result:
        from .config import validate_lighting
        validate_lighting(result["lighting"])
    result["region"] = validate_region(result.get("region"))
    if method["backend"] in ("onnx", "classical") and (
        result["region"]["shape"] != "rectangle" or
        result["region"].get("margin_px", 0) != 0
    ):
        raise ValueError("model profiles require an unexpanded rectangular crop")
    thresholds = result.get("thresholds")
    if not isinstance(thresholds, dict) or any(k not in thresholds for k in THRESHOLD_FIELDS):
        raise ValueError("thresholds must contain every supported color/geometry threshold")
    center = thresholds.get("expected_center")
    if not isinstance(center, list) or len(center) != 2:
        raise ValueError("thresholds.expected_center must be [x,y] normalized to the crop")
    for axis, value in zip(("x", "y"), center):
        _number(value, f"expected_center.{axis}", 0, 1)
    for key in ("min_saturation", "min_value"):
        _number(thresholds[key], key, 0, 255, integer=True)
    _number(thresholds["min_area"], "min_area", 1, 1000000, integer=True)
    _number(thresholds["max_area_fraction"], "max_area_fraction", 0, 1, lower_open=True)
    _number(thresholds["min_concentration"], "min_concentration", 0, 1)
    _number(thresholds["max_hue_distance"], "max_hue_distance", 0, 90, lower_open=True)
    _number(thresholds["min_dominance_ratio"], "min_dominance_ratio", 1, 100)
    _number(thresholds["max_center_distance_fraction"], "max_center_distance_fraction", 0, 1)
    _number(thresholds["distance_weight"], "distance_weight", 0, 100)
    for name in ("open_kernel", "close_kernel"):
        k = _number(thresholds[name], name, 1, 51, integer=True)
        if k % 2 == 0:
            raise ValueError(f"{name} must be odd")
    colors = result.get("colors")
    if not isinstance(colors, list) or not 1 <= len(colors) <= 255:
        raise ValueError("colors must contain 1–255 classes")
    ids = []
    for color in colors:
        if not isinstance(color, dict):
            raise ValueError("color must be an object")
        cid = _number(color.get("id"), "color.id", 1, 65535, integer=True)
        if not isinstance(color.get("label"), str) or not color["label"].strip():
            raise ValueError("color label must be nonempty")
        if len(color["label"]) > 80:
            raise ValueError("color label too long")
        if "hue" in color:
            _number(color["hue"], "color.hue", 0, 179.999)
        elif method["backend"] == "localized_hsv":
            raise ValueError("localized HSV requires a hue for every class")
        if "hue_tolerance" in color:
            _number(color["hue_tolerance"], "color.hue_tolerance", 0, 90, lower_open=True)
        ids.append(cid)
    if len(set(ids)) != len(ids):
        raise ValueError("color class IDs must be unique")
    bins = result.get("bins")
    if not isinstance(bins, list) or not 2 <= len(bins) <= 256:
        raise ValueError("bins must contain reject and at least one destination")
    bin_ids = []
    for bin_row in bins:
        if not isinstance(bin_row, dict):
            raise ValueError("bin must be an object")
        bid = _number(bin_row.get("id"), "bin.id", 0, 65535, integer=True)
        if not isinstance(bin_row.get("name"), str) or not bin_row["name"].strip():
            raise ValueError("bin name must be nonempty")
        if len(bin_row["name"]) > 80:
            raise ValueError("bin name too long")
        bin_ids.append(bid)
    if len(set(bin_ids)) != len(bin_ids):
        raise ValueError("bin IDs must be unique")
    if type(result.get("reject_bin")) is not int or result["reject_bin"] != 0 or 0 not in bin_ids:
        raise ValueError("bin ID 0 is reserved for reject and cannot be reassigned")
    routes = result.get("routes")
    if not isinstance(routes, dict):
        raise ValueError("routes must be a class-ID-to-bin-ID object")
    for class_id, bin_id in routes.items():
        if str(class_id) not in {str(i) for i in ids}:
            raise ValueError(f"route for undefined class {class_id}")
        if type(bin_id) is not int or bin_id not in bin_ids:
            raise ValueError(f"route {class_id} references undefined bin {bin_id}")
    # Unmapped positive IDs and UNKNOWN always go to reject.
    return result


def routing_map_id(profile: dict) -> str:
    """Stable fingerprint for an MCU to compare against its allowed routing map."""
    profile = validate_profile(profile)
    canonical = {
        "colors": sorted((c["id"], c["label"]) for c in profile["colors"]),
        "bins": sorted((b["id"], b["name"]) for b in profile["bins"]),
        "routes": profile["routes"],
        "reject_bin": profile["reject_bin"],
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:12]


def destination(profile: dict, class_id: int) -> dict:
    """Never route UNKNOWN or an unmapped class to a physical destination."""
    if class_id == 0:
        bid = profile["reject_bin"]
    else:
        bid = profile["routes"].get(str(class_id), profile["reject_bin"])
    return next(b for b in profile["bins"] if b["id"] == bid)


def config_from_profile(profile: dict, base_config: dict | None = None) -> dict:
    from .config import load_config
    profile = validate_profile(profile)
    config = deepcopy(base_config) if base_config is not None else load_config()
    c = config["classifier"]
    method = profile.get("method", {"backend": "localized_hsv"})
    c["backend"] = method["backend"]
    c["classes"] = deepcopy(profile["colors"])
    c.update(deepcopy(profile["thresholds"]))
    if config["serial"].get("protocol") == "byte":
        from .byte_uart import validate_classes
        validate_classes(c["classes"])
    if method["backend"] in ("onnx", "classical"):
        raw = Path(method["model"]).expanduser()
        source = profile.get("_source_dir")
        c["model"] = str((Path(source) / raw).resolve()) if source and not raw.is_absolute() else str(raw)
        c["threshold"] = float(method.get("confidence_threshold", 0.7))
        if "model_sha256" in method:
            c["model_sha256"] = method["model_sha256"]
            c["model_reference_size"] = deepcopy(profile["region"]["reference_size"])
        else:
            c.pop("model_sha256", None)
            c.pop("model_reference_size", None)
        c["region"] = None
        config["roi"] = deepcopy(profile["region"]["bounds"])
    else:
        c["model"] = None
        c.pop("model_sha256", None)
        c.pop("model_reference_size", None)
        c["region"] = deepcopy(profile["region"])
        config["roi"] = None
    if "lighting" in profile:
        config["lighting"] = deepcopy(profile["lighting"])
    return config


def classify_current_frame(profile: dict, rgb: np.ndarray | None,
                       base_config: dict | None = None):
    """Classify a *real* current RGB frame and resolve its logical bin.

    Deliberately refuses None, malformed frames and geometry resolution drift.
    The helper is shared with the Tk validation dialog and headless tests.
    """
    from .desktop_core import DesktopProcessor
    if rgb is None:
        raise ValueError("no current camera/image/video frame to validate")
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
        raise ValueError("current frame must be uint8 RGB [height,width,3]")
    verified = validate_profile(profile)
    config = config_from_profile(verified, base_config)
    result = DesktopProcessor(config).classify(rgb)
    return result, destination(verified, result.class_id)


def load_profile(path: str | Path) -> dict:
    path = Path(path)
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("profile exceeds 1 MiB")
    with path.open(encoding="utf-8") as f:
            profile = validate_profile(json.load(f))
    # Private in-memory origin resolves relative model references on any CWD.
    # It is deliberately excluded from on-disk exported JSON.
    if (profile.get("method", {}).get("backend") in ("onnx", "classical") and
            not Path(profile["method"]["model"]).is_absolute()):
        profile["_source_dir"] = str(path.resolve().parent)
    return profile


def save_profile(path: str | Path, profile: dict):
    verified = validate_profile(profile)
    source_dir = verified.pop("_source_dir", None)
    if (source_dir and verified.get("method", {}).get("backend") in ("onnx", "classical")):
        # Keep imported model references correct if JSON is exported elsewhere.
        import os
        model = Path(verified["method"]["model"])
        if not model.is_absolute():
            verified["method"]["model"] = os.path.relpath(
                (Path(source_dir) / model).resolve(), Path(path).resolve().parent)
    Path(path).write_text(json.dumps(verified, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")
