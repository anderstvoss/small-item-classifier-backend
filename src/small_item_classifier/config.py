"""Configuration with explicitly overridable deployment-specific values."""
from copy import deepcopy
from pathlib import Path
import json
import math
import yaml


DEFAULT = {
    "camera": {"backend": "picamera2", "device": 0, "pixel_format": None, "width": 640, "height": 480, "fps": 30,
               "exposure_us": None, "analogue_gain": None, "colour_gains": None},
    "roi": [120, 80, 400, 320],  # search window; item can move inside it
    "classifier": {
        "backend": "localized_hsv",
        "model": None,
        "min_pixels": 80,
        "min_area": 16,
        "max_area_fraction": 0.10,
        "open_kernel": 1,
        "close_kernel": 3,
        "expected_center": [0.5, 0.5],
        "max_center_distance_fraction": 0.65,
        "distance_weight": 0.5,
        "min_dominance_ratio": 1.6,
        "min_saturation": 55,
        "min_value": 45,
        "min_concentration": 0.72,
        "max_hue_distance": 14,
        "classes": [
            {"id": 1, "label": "red", "hue": 0},
            {"id": 2, "label": "orange", "hue": 15},
            {"id": 3, "label": "yellow", "hue": 30},
            {"id": 4, "label": "green", "hue": 62},
            {"id": 5, "label": "blue", "hue": 115},
            {"id": 6, "label": "purple", "hue": 145},
            {"id": 7, "label": "pink", "hue": 171},
        ],
    },
    "serial": {"port": "/dev/serial0", "baud": 115200, "heartbeat_s": 1.0, "protocol": "byte"},
    # Disabled by default for non-Pi development. Production profile enables the ring.
    "lighting": {"enabled": False, "rgb": [255, 255, 255],
                 "pixel_count": 12, "settle_ms": 250},
}


def _merge(dst: dict, src: dict) -> dict:
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            _merge(dst[key], value)
        else:
            dst[key] = value
    return dst


def validate_lighting(settings: dict) -> None:
    """Validate user RGB values and the fixed Pi SPI0 / 12 LED topology."""
    if not isinstance(settings, dict):
        raise ValueError("lighting must be a mapping")
    if type(settings.get("enabled")) is not bool:
        raise ValueError("lighting.enabled must be true or false")
    rgb = settings.get("rgb")
    if not isinstance(rgb, (tuple, list)) or len(rgb) != 3 or any(
        type(channel) is not int or not 0 <= channel <= 255 for channel in rgb
    ):
        raise ValueError("lighting.rgb must be [R, G, B] with integer values 0-255")
    if type(settings.get("pixel_count")) is not int or settings["pixel_count"] != 12:
        raise ValueError("lighting.pixel_count must equal 12 for this ring")
    delay = settings.get("settle_ms")
    if type(delay) is not int or not 0 <= delay <= 5000:
        raise ValueError("lighting.settle_ms must be an integer between 0 and 5000")


def load_config(path: str | Path | None = None) -> dict:
    conf = deepcopy(DEFAULT)
    if path:
        with open(path, encoding="utf-8") as handle:
            user = (json.load(handle) if Path(path).suffix.lower() == ".json"
                    else yaml.safe_load(handle)) or {}
        if not isinstance(user, dict):
            raise ValueError("machine configuration must contain a YAML/JSON mapping")
        if "schema_version" in user and "bins" in user and "routes" in user:
            raise ValueError("color-sort/bin JSON must use --profile, not --config")
        _merge(conf, user)
    validate_config(conf)
    return conf


def validate_config(conf: dict) -> None:
    """Validate machine settings and full-profile settings identically."""
    if not isinstance(conf, dict):
        raise ValueError("configuration must be a mapping")
    from .camera import usb_device
    cam = conf.get("camera")
    if not isinstance(cam, dict) or cam.get("backend") not in ("usb", "picamera2"):
        raise ValueError("camera.backend must be usb or picamera2")
    for key in ("width", "height", "fps"):
        if type(cam.get(key)) is not int or cam[key] <= 0:
            raise ValueError(f"camera.{key} must be a positive integer")
    from .illumination_guard import validate_illumination_guard
    validate_illumination_guard(cam.get("illumination_guard"), cam["width"], cam["height"])
    if cam["backend"] == "usb":
        usb_device(cam.get("device"))
        fmt = cam.get("pixel_format")
        if fmt is not None and (not isinstance(fmt, str) or len(fmt) != 4 or not fmt.isascii()):
            raise ValueError("camera.pixel_format must be a four-character FOURCC or null")
        if any(cam.get(k) is not None for k in ("exposure_us", "analogue_gain", "colour_gains")):
            raise ValueError("USB camera requires CSI-only controls to be null; use V4L2 controls")
    validate_lighting(conf.get("lighting"))
    serial = conf.get("serial")
    if not isinstance(serial, dict) or serial.get("protocol") not in ("json", "byte"):
        raise ValueError("serial.protocol must be json or byte")
    if not isinstance(serial.get("port"), str) or not serial["port"].strip():
        raise ValueError("serial.port must be a nonempty string")
    if type(serial.get("baud")) is not int or serial["baud"] <= 0:
        raise ValueError("serial.baud must be a positive integer")
    heartbeat = serial.get("heartbeat_s")
    if type(heartbeat) not in (int, float) or not math.isfinite(heartbeat) or heartbeat <= 0:
        raise ValueError("serial.heartbeat_s must be positive and finite")
    roi = conf.get("roi")
    if "roi" not in conf or (roi is not None and (
            not isinstance(roi, list) or len(roi) != 4 or
            any(type(v) is not int for v in roi) or
            min(roi[:2]) < 0 or min(roi[2:]) <= 0)):
        raise ValueError("roi must be null or [x,y,width,height]")
    c = conf.get("classifier")
    if not isinstance(c, dict) or c.get("backend") not in (
            "hsv", "localized_hsv", "auto_object_hsv", "classical", "onnx", "remote_vlm"):
        raise ValueError("unsupported classifier backend")
    guard = conf.get("foreground_guard")
    if guard is not None:
        from .foreground_guard import validate_guard
        if c.get("region") is not None:
            raise ValueError("foreground_guard supports rectangular ROI only")
        if c["backend"] == "remote_vlm":
            raise ValueError("foreground_guard is for local backends only")
        validate_guard(guard, roi)
    entries = c.get("classes")
    if not isinstance(entries, list) or not entries or any(
            not isinstance(row, dict) for row in entries):
        raise ValueError("classifier.classes must be a nonempty list of mappings")
    ids = [row.get("id") for row in entries]
    if any(type(n) is not int or not 1 <= n <= 65535 for n in ids) or len(set(ids)) != len(ids):
        raise ValueError("class ids must be unique positive integers; 0 is reserved UNKNOWN")
    if serial["protocol"] == "byte":
        from .byte_uart import validate_classes
        validate_classes(entries)
    for row in entries:
        if not isinstance(row.get("label"), str) or not row["label"].strip():
            raise ValueError("class label must be a nonempty string")
        if "hue" in row or c["backend"] in ("hsv", "localized_hsv", "auto_object_hsv"):
            hue = row.get("hue")
            if type(hue) not in (int, float) or not math.isfinite(hue) or not 0 <= hue < 180:
                raise ValueError("OpenCV HSV hue centers must be in [0, 180)")
    if c["backend"] in ("hsv", "localized_hsv"):
        for key, low, high in (("min_saturation", 0, 255), ("min_value", 0, 255),
                               ("min_concentration", 0, 1), ("max_hue_distance", 0, 90)):
            value = c.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"invalid classifier.{key}")
        if c["backend"] == "hsv" and (
                type(c.get("min_pixels")) is not int or c["min_pixels"] < 1):
            raise ValueError("classifier.min_pixels must be a positive integer")
    if c["backend"] == "localized_hsv":
        def check(value, name, lo, hi, *, integer=False, positive=False):
            if (type(value) not in ((int,) if integer else (int, float)) or
                    not math.isfinite(value) or not lo <= value <= hi or
                    (positive and value == 0)):
                raise ValueError(f"invalid classifier.{name}")
        for key, default, low, high in (
                ("min_area", 16, 1, 1000000),
                ("max_area_fraction", 0.10, 0, 1),
                ("min_dominance_ratio", 1.6, 1, 100),
                ("max_center_distance_fraction", 0.65, 0, 1),
                ("distance_weight", 0.5, 0, 100)):
            check(c.get(key, default), key, low, high,
                  integer=key == "min_area", positive=key == "max_area_fraction")
        for key in ("open_kernel", "close_kernel"):
            value = c.get(key, 1)
            check(value, key, 1, 51, integer=True)
            if value % 2 == 0:
                raise ValueError(f"classifier.{key} must be odd")
        center = c.get("expected_center")
        if center is not None:
            if not isinstance(center, (list, tuple)) or len(center) != 2:
                raise ValueError("classifier.expected_center must contain two coordinates")
            for value in center:
                check(value, "expected_center", 0, 1)
        if c.get("region") is not None:
            from .color_profile import validate_region
            validate_region(c["region"])
        for row in entries:
            for key, low, high in (("hue_tolerance", 0, 90), ("min_concentration", 0, 1),
                                   ("min_saturation", 0, 255), ("min_value", 0, 255),
                                   ("min_area", 1, 1000000), ("max_area", 1, 1000000)):
                if key in row:
                    check(row[key], key, low, high, integer=key in ("min_area", "max_area"),
                          positive=key == "hue_tolerance")
            if row.get("min_area", 1) > row.get("max_area", 1000000):
                raise ValueError("classifier rule min_area exceeds max_area")
    if c["backend"] == "auto_object_hsv":
        from .auto_object_hsv import AutoObjectHSVClassifier
        AutoObjectHSVClassifier(c, roi)
    if c["backend"] in ("onnx", "classical"):
        threshold = c.get("threshold", 0.7)
        if type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 < threshold <= 1:
            raise ValueError("classifier.threshold must lie in (0,1]")
        if not isinstance(c.get("model"), str) or not c["model"].strip():
            raise ValueError("classifier.model must name a model artifact")
