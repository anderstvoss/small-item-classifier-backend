"""Editable application profiles shared by the monitor and live runtime.

The full-config envelope retains camera, serial, model, ROI, classifier, and
lighting settings for export. Only classifier/ROI/lighting are hot-swappable:
camera and UART changes require a controlled restart. Legacy v1 color sorting
profiles continue to load unchanged.
"""
from copy import deepcopy
import json
import tomllib
from pathlib import Path

from .color_profile import config_from_profile, validate_profile
from .config import validate_config

FORMAT = "sic-profile-v1"
MAX_PROFILE_BYTES = 65536
NULL_SENTINEL = "__sic_null_v1__"


def _decode_toml(value):
    if value == NULL_SENTINEL:
        return None
    if isinstance(value, dict):
        return {k: _decode_toml(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode_toml(v) for v in value]
    return value


def import_profile(document, baseline):
    if not isinstance(document, dict):
        raise ValueError("profile must be a JSON object")
    if document.get("format") == FORMAT:
        if not isinstance(document.get("name"), str) or not document["name"].strip():
            raise ValueError("profile name is required")
        if not isinstance(document.get("config"), dict):
            raise ValueError("profile.config must be an object")
        new = deepcopy(document["config"])
        # Require full settings to avoid silently inheriting surprising values.
        if any(key not in new for key in ("camera", "serial", "classifier", "roi", "lighting")):
            raise ValueError("profile.config must contain camera, serial, classifier, roi, lighting")
        validate_config(new)
        if (new["classifier"]["backend"] in ("classical", "onnx") and
                "model_training_roi" in document and
                document["model_training_roi"] != new["roi"]):
            raise ValueError("model crop changed; retrain before activation")
        routing = (validate_profile(document["color_sort"])
                   if document.get("color_sort") is not None else None)
        if routing is not None:
            validate_routing_consistency(new, routing)
        return new, routing, document["name"]
    if document.get("schema_version") == 1 and "bins" in document and "routes" in document:
        legacy = validate_profile(document)
        new = config_from_profile(legacy, baseline)
        validate_config(new)
        return new, legacy, legacy["name"]
    raise ValueError("unsupported profile format (expected sic-profile-v1 or legacy color sorting v1)")


def export_profile(config, color_sort=None, name="Sorting profile", model_training_roi=None):
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("profile name must be 1-120 characters")
    result = {
        "format": FORMAT,
        "name": name.strip(),
        "config": deepcopy(config),
        "color_sort": validate_profile(color_sort) if color_sort is not None else None,
    }
    if model_training_roi is not None:
        result["model_training_roi"] = deepcopy(model_training_roi)
    return result


def load_document(path):
    path = Path(path)
    with path.open("rb") as handle:
        raw = handle.read(MAX_PROFILE_BYTES + 1)
    if len(raw) > MAX_PROFILE_BYTES:
        raise ValueError("profile exceeds 64 KiB")
    if path.suffix.lower() == ".toml":
        document = _decode_toml(tomllib.loads(raw.decode("utf-8")))
    else:
        document = json.loads(raw)
    if isinstance(document, dict):
        def resolve_model(settings):
            if isinstance(settings, dict) and settings.get("backend") in ("onnx", "classical"):
                model = settings.get("model")
                if isinstance(model, str) and model.strip():
                    candidate = Path(model).expanduser()
                    if not candidate.is_absolute():
                        settings["model"] = str((path.resolve().parent / candidate).resolve())
        if document.get("format") == FORMAT:
            config = document.get("config")
            if isinstance(config, dict):
                resolve_model(config.get("classifier"))
            routing = document.get("color_sort")
            if isinstance(routing, dict):
                resolve_model(routing.get("method"))
        else:
            resolve_model(document.get("method"))
    return document


def validate_hot_swap(current, candidate, routing=None):
    """Reject changes requiring hardware restart; validate all active fields."""
    if not isinstance(candidate, dict):
        raise ValueError("candidate config must be a mapping")
    if candidate.get("camera") != current.get("camera"):
        raise ValueError("camera settings require a service restart, not live apply")
    if candidate.get("serial") != current.get("serial"):
        raise ValueError("serial settings require a service restart, not live apply")
    validate_config(candidate)
    if routing is not None:
        validate_routing_consistency(candidate, routing)
    return deepcopy(candidate)


def validate_routing_consistency(candidate, routing):
    verified = validate_profile(routing)
    derived = config_from_profile(verified, candidate)
    if (candidate["classifier"] != derived["classifier"] or
            candidate["roi"] != derived["roi"] or
            candidate["lighting"] != derived["lighting"]):
        raise ValueError("color routing profile and classifier settings disagree")
