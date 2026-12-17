"""File-backed JSON/TOML operation profiles with explicit staged/loaded state."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
from .operational_profile import NULL_SENTINEL, export_profile, import_profile, load_document


def _literal(value):
    if value is None:
        return json.dumps(NULL_SENTINEL)
    if isinstance(value, (str, bool, int, float)):
        if isinstance(value, float) and not (-float("inf") < value < float("inf")):
            raise ValueError("TOML profile cannot store NaN/Infinity")
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_literal(x) for x in value) + "]"
    raise TypeError("unsupported TOML field " + type(value).__name__)


def _key(value):
    return json.dumps(str(value))  # quoted keys support numeric route IDs


def dump_toml(document):
    """Write inspectable TOML tables/arrays of tables without third-party deps."""
    out = []
    def table(data, path, *, header=False):
        if header:
            out.append("[" + ".".join(_key(p) for p in path) + "]")
        for k, v in data.items():
            if not isinstance(v, dict) and not (isinstance(v, list) and v and
                                                all(isinstance(x, dict) for x in v)):
                out.append(_key(k) + " = " + _literal(v))
        out.append("")
        for k, v in data.items():
            if isinstance(v, dict):
                table(v, path + [k], header=True)
            elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                for item in v:
                    out.append("[[" + ".".join(_key(p) for p in path + [k]) + "]]")
                    # Include only scalar contents; nested dicts are not part of current schema.
                    if any(isinstance(x, dict) for x in item.values()):
                        raise ValueError("nested tables in TOML array-of-tables unsupported")
                    for field, value in item.items():
                        out.append(_key(field) + " = " + _literal(value))
                    out.append("")
    table(document, [])
    return "\n".join(out).rstrip() + "\n"


def read_profile(path, baseline):
    path = Path(path)
    if path.suffix.lower() not in (".json", ".toml"):
        raise ValueError("profile must end in .json or .toml")
    document = load_document(path)
    config, route, name = import_profile(document, baseline)
    return export_profile(config, route, name, model_training_roi=document.get("model_training_roi"))


def save_profile_document(path, document):
    path = Path(path)
    if path.suffix.lower() == ".toml":
        payload = dump_toml(document)
    elif path.suffix.lower() == ".json":
        payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    else:
        raise ValueError("profile extension must be .json or .toml")
    if len(payload.encode("utf-8")) > 65536:
        raise ValueError("profile exceeds 64 KiB")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".profile-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fchmod(handle.fileno(), 0o640)
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class ProfileDraft:
    """A saved file and a live/applied profile are separate, inspectable states."""
    def __init__(self, document, path=None):
        self.loaded = deepcopy(document)
        self.draft = deepcopy(document)
        self.path = Path(path) if path else None

    @property
    def dirty(self):
        return self.draft != self.loaded

    def mark_saved(self, path):
        self.loaded = deepcopy(self.draft)
        self.path = Path(path)

    def invalid_model_crop(self):
        config = self.draft["config"]
        if config["classifier"]["backend"] not in ("classical", "onnx"):
            return False
        return self.draft.get("model_training_roi") != config["roi"]
