"""Release-bundled, opt-in sorting presets with calibrated production lighting."""
from copy import deepcopy
from pathlib import Path
import sys

from .operational_profile import export_profile, import_profile, load_document

METHODS = (
    ("hsv", "Global HSV"),
    ("localized_hsv", "Localized HSV"),
    ("auto_object_hsv", "Auto-object HSV"),
    ("logistic", "Logistic regression"),
    ("forest", "Random forest"),
    ("mlp_tiny", "Experimental MLP tiny"),
    ("mlp_small", "Experimental MLP small"),
    ("mlp_medium", "Experimental MLP medium"),
    ("mlp_large", "Experimental MLP large"),
    ("gradient_boosting", "Experimental gradient boosting"),
    ("adaboost", "Experimental AdaBoost"),
    ("voting_hard", "Experimental hard voting"),
    ("voting_soft", "Experimental soft voting"),
)
PRESETS = {f"{label} — {variant}": key + suffix + ".json"
           for key, label in METHODS
           for variant, suffix in (("strict", ""), ("generous", "-generous"))}


def builtin_directory():
    """Editable checkout or the data files installed alongside a wheel."""
    candidates = (
        Path(__file__).resolve().parents[2] / "configs" / "capture-replay",
        Path(sys.prefix) / "share" / "small-item-classifier" / "capture-replay",
        Path("/opt/small-item-classifier/current/configs/capture-replay"),
    )
    for directory in candidates:
        if all((directory / name).is_file() for name in PRESETS.values()):
            return directory
    raise FileNotFoundError("Bundled sorting profiles not installed")


def stage_builtin_profile(label, baseline):
    """Preserve hardware bindings; presets carry their calibrated lighting."""
    path = builtin_directory() / PRESETS[label]
    raw = load_document(path)
    config, routing, _ = import_profile(raw, baseline)
    expected = config["camera"]["width"], config["camera"]["height"]
    actual = baseline["camera"]["width"], baseline["camera"]["height"]
    if expected != actual:
        raise ValueError(f"Preset calibrated at {expected}, camera configured at {actual}")
    for key in ("camera", "serial"):
        config[key] = deepcopy(baseline[key])
    from .config import validate_config
    from .runtime import make_classifier
    validate_config(config)
    make_classifier(config["classifier"], search_roi=config["roi"])
    return export_profile(config, routing, label,
                          model_training_roi=raw.get("model_training_roi"))
