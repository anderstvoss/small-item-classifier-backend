"""Versioned, opt-in development API; never owns hardware or runs shell commands."""
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np

from .builtin_profiles import PRESETS, builtin_directory, stage_builtin_profile
from .operational_control import MAX_MESSAGE, request_control
from .operational_profile import export_profile, import_profile, validate_hot_swap
from .runtime import classify_frame, make_classifier
from .byte_uart import validate_classes

API_VERSION = "1.1"
MAX_DOWNLOAD = 8 * 1024 * 1024
MAX_MODEL = 2 * 1024 * 1024
MAX_ENTRIES = 200
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\Z")
SUFFIXES = {".png", ".jpg", ".jpeg", ".json", ".jsonl", ".toml", ".onnx"}
REPLAY_BACKENDS = {"hsv", "localized_hsv", "auto_object_hsv"}
CONTROL_FIELDS = {
    "get_active": [], "apply_profile": ["profile", "ack_class_map_change"],
    "set_mode": ["mode"], "set_queue_policy": ["policy"],
    "enqueue_classes": ["classes"], "clear_queue": [],
    "set_fixed_class": ["enabled", "class_id"],
    "set_continuous": ["enabled", "directory", "interval_s"],
    "capture_image": ["directory"],
    "set_annotation": ["enabled", "directory", "trust_injected_labels", "capture_group"],
    "submit_class": ["request_id", "class_id", "bbox", "object_id"],
    "set_lighting": ["lighting", "force"], "set_showcase_preview": ["enabled"],
}
DEV_ROUTES = {
    "GET": ["/v1/dev/health", "/v1/dev/events", "/v1/dev/schema",
            "/v1/dev/active", "/v1/dev/presets", "/v1/dev/profiles",
            "/v1/dev/models", "/v1/dev/datasets", "/v1/dev/file",
            "/v1/dev/fixture", "/v1/dev/fixture-image", "/v1/dev/raw-preview",
            "/v1/dev/timing", "/v1/dev/snapshot"],
    "POST": ["/v1/dev/validate-profile", "/v1/dev/stage-preset",
             "/v1/dev/save-profile", "/v1/dev/upload-model", "/v1/dev/replay"],
}


def clean_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError("invalid artifact name")
    return name


def safe_path(root, relative, *, directory=False):
    """Only existing, regular files/directories below a configured root; no symlinks."""
    root = Path(root)
    if not isinstance(relative, str) or len(relative) > 512:
        raise ValueError("invalid relative path")
    parts = relative.split("/") if relative else []
    if not parts and not directory:
        raise ValueError("file path required")
    current = root
    for part in parts:
        clean_name(part)
        current = current / part
        if current.is_symlink():
            raise ValueError("symlinks are not supported")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("path outside artifact root")
    if directory and not current.is_dir():
        raise ValueError("directory unavailable")
    if not directory and (not current.is_file() or current.suffix.lower() not in SUFFIXES):
        raise ValueError("file unavailable or unsupported")
    return current


def bounded_read(path, limit=MAX_DOWNLOAD):
    # O_NOFOLLOW on the final component; intermediate directories belong to
    # the local appliance account, not remotely writable through this API.
    if Path(path).is_symlink():
        raise ValueError("symlinks are not supported")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                 getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("file too large or not regular")
        data = handle.read(limit + 1)
        if len(data) > limit:
            raise ValueError("file exceeds transfer limit")
    return data


def listing(root, relative="", offset=0):
    if not 0 <= offset <= 100000:
        raise ValueError("invalid listing offset")
    path = safe_path(root, relative, directory=True)
    rows = []
    scanned = 0
    with os.scandir(path) as entries:
        for e in entries:
            scanned += 1
            if scanned <= offset:
                continue
            if scanned > offset + MAX_ENTRIES:
                break
            if not NAME.fullmatch(e.name) or e.is_symlink():
                continue
            info = e.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) or (
                    stat.S_ISREG(info.st_mode) and Path(e.name).suffix.lower() in SUFFIXES):
                rows.append({"name": e.name, "directory": stat.S_ISDIR(info.st_mode),
                             "bytes": info.st_size, "mtime": info.st_mtime})
    return {"path": relative, "entries": sorted(rows, key=lambda r: r["name"]),
            "truncated": scanned > offset + MAX_ENTRIES,
            "next_offset": offset + MAX_ENTRIES if scanned > offset + MAX_ENTRIES else None}


def immutable_write(directory, name, data):
    path = directory / clean_name(name)
    # Bound remote staging growth independently of dataset storage.
    total = 0
    count = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            count += 1
            if count >= 256:
                raise ValueError("artifact count limit reached; local cleanup required")
            if entry.is_file(follow_symlinks=False):
                total += entry.stat(follow_symlinks=False).st_size
    if total + len(data) > 64 * 1024 * 1024:
        raise ValueError("artifact storage quota exceeded")
    if shutil.disk_usage(directory).free < 256 * 1024 * 1024 + len(data):
        raise ValueError("insufficient disk reserve")
    # No overwriting active artifacts. Publish complete data atomically using
    # a hard link; O_EXCL and no symlink following for the temporary file.
    import tempfile
    fd, temp = tempfile.mkstemp(dir=directory, prefix=".upload-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), 0o640)
        os.link(temp, path)
    finally:
        os.unlink(temp)
    return path


def json_bytes(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def fixture_image(index=0):
    colors = [(210, 110, 150), (20, 215, 245), (95, 190, 95), (120, 125, 245)]
    image = np.full((480, 640, 3), 38, np.uint8)
    cv2.circle(image, (320, 240), 210, (58, 58, 58), 10)
    cv2.ellipse(image, (320, 240), (31, 10), -25, 0, 360, colors[index % 4], -1)
    cv2.rectangle(image, (170, 100), (470, 380), (240, 225, 75), 2)
    cv2.rectangle(image, (284, 219), (356, 261), (114, 229, 112), 2)
    ok, encoded = cv2.imencode(".jpg", image)
    if not ok:
        raise ValueError("fixture encode failed")
    return encoded.tobytes()


class DevAPI:
    def __init__(self, runtime, storage, datasets):
        self.runtime, self.storage, self.datasets = map(Path, (runtime, storage, datasets))
        self.profiles = self.storage / "profiles"
        self.models = self.storage / "models"
        for path in (self.profiles, self.models):
            path.mkdir(parents=True, exist_ok=True)
        self.started = time.time()
        self.events = deque(maxlen=128)
        self.last_replay = 0.0

    def event(self, action, ok, elapsed):
        # Never record auth tokens, URLs, file paths, bodies or exception text.
        self.events.append({"timestamp": time.time(), "action": action,
                            "ok": bool(ok), "elapsed_ms": round(elapsed * 1000, 2)})

    def active(self):
        answer = request_control({"type": "get_active"}, str(self.runtime / "control.sock"))
        if not answer.get("ok"):
            raise ValueError("active profile unavailable")
        return answer["profile"]

    def health(self):
        result = {"api_version": API_VERSION, "gateway_uptime_s": time.time() - self.started,
                  "runtime": {"ready": False}, "disk_free_bytes": shutil.disk_usage(self.storage).free,
                  "load_average": list(os.getloadavg()) if hasattr(os, "getloadavg") else None}
        try:
            state = json.loads(bounded_read(self.runtime / "operational-state.json"))
            age = time.time() - float(state["timestamp"])
            result["runtime"] = {k: state.get(k) for k in
                                 ("boot_id", "ready", "error", "backend", "profile_name",
                                  "frame_number", "result_number", "active_profile_digest")}
            result["runtime"]["age_s"] = age
            result["runtime"]["ready"] = bool(state.get("ready") and 0 <= age <= 5)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        for name in ("remote-preview.jpg", "injection-preview.jpg", "control.sock"):
            try:
                info = (self.runtime / name).stat()
                result[name] = {"present": True, "age_s": time.time()-info.st_mtime,
                                "bytes": info.st_size}
            except OSError:
                result[name] = {"present": False}
        try:
            result["temperature_c"] = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text())/1000
        except (OSError, ValueError):
            pass
        return result

    def validate(self, document, active=None):
        active = self.active() if active is None else active
        config, routing, name = import_profile(document, active["config"])
        config = validate_hot_swap(active["config"], config, routing)
        settings = config["classifier"]
        old = active["config"]["classifier"]
        if settings["backend"] == "remote_vlm" and settings != old:
            raise ValueError("remote endpoint changes require local administration")
        if settings["backend"] in ("classical", "onnx"):
            model = Path(settings["model"])
            if not model.is_absolute():
                raise ValueError("model reference must be absolute")
            if settings.get("model") != old.get("model"):
                roots = [self.models.resolve()]
                try:
                    roots.append(builtin_directory().resolve())
                except OSError:
                    pass
                if not any(model.resolve().is_relative_to(root) for root in roots):
                    raise ValueError("new models must be stored in approved model directories")
            if settings.get("model") == old.get("model") and config["roi"] != active["config"]["roi"]:
                raise ValueError("model crop changed; retrain before activation")
        if config["serial"].get("protocol", "byte") == "byte":
            validate_classes(settings["classes"])
        old_map = sorted((c["id"], c["label"]) for c in old["classes"])
        new_map = sorted((c["id"], c["label"]) for c in settings["classes"])
        return export_profile(config, routing, name, document.get("model_training_roi")), old_map != new_map

    def get(self, url):
        parsed = urlsplit(url)
        query = parse_qs(parsed.query, strict_parsing=True, max_num_fields=4)
        def param(key, default=""):
            values = query.get(key, [default])
            if len(values) != 1:
                raise ValueError("duplicate query parameter")
            return values[0]
        route = parsed.path
        if route == "/v1/dev/health":
            return self.health(), "application/json"
        if route in ("/v1/dev/timing", "/v1/dev/snapshot"):
            state = json.loads(bounded_read(self.runtime / "operational-state.json"))
            if route == "/v1/dev/snapshot":
                return {"health": self.health(), "state": state,
                        "events": list(self.events)}, "application/json"
            rows = state.get("sort_history", [])
            timing = {}
            for key in ("inference_ms", "response_ms"):
                values = sorted(r[key] for r in rows if isinstance(r.get(key), (int, float)))
                timing[key] = {"count": len(values), "min": min(values) if values else None,
                               "mean": sum(values)/len(values) if values else None,
                               "max": max(values) if values else None}
            return {"window": len(rows), "boot_id": state.get("boot_id"),
                    "rejects": sum(r.get("class_id") == 0 for r in rows),
                    "timing": timing}, "application/json"
        if route == "/v1/dev/events":
            return {"events": list(self.events)}, "application/json"
        if route == "/v1/dev/schema":
            return {"api_version": API_VERSION, "controls": CONTROL_FIELDS, "routes": DEV_ROUTES,
                    "max_download_bytes": MAX_DOWNLOAD, "max_model_bytes": MAX_MODEL,
                    "max_control_bytes": MAX_MESSAGE, "replay_backends": sorted(REPLAY_BACKENDS),
                    "execution_modes": ["automated", "injectable", "developer"],
                    "profile_formats": ["sic-profile-v1", "legacy color sorting v1"],
                    "limits": {"history": 24, "events": 128, "listing": MAX_ENTRIES}}, "application/json"
        if route == "/v1/dev/active":
            return {"profile": self.active()}, "application/json"
        if route == "/v1/dev/presets":
            return {"presets": list(PRESETS)}, "application/json"
        if route in ("/v1/dev/profiles", "/v1/dev/models", "/v1/dev/datasets"):
            root = {"/v1/dev/profiles": self.profiles, "/v1/dev/models": self.models,
                    "/v1/dev/datasets": self.datasets}[route]
            return listing(root, param("path"), int(param("offset", "0"))), "application/json"
        if route == "/v1/dev/file":
            root = {"profiles": self.profiles, "models": self.models,
                    "datasets": self.datasets}.get(param("root"))
            if root is None:
                raise ValueError("unknown artifact root")
            path = safe_path(root, param("path"))
            return bounded_read(path), "application/octet-stream"
        if route == "/v1/dev/raw-preview":
            path = self.runtime / "remote-preview.jpg"
            if time.time() - path.stat().st_mtime > 3:
                raise ValueError("preview stale")
            return bounded_read(path), "image/jpeg"
        if route == "/v1/dev/fixture":
            labels = ["Blue / Purple", "Yellow", "Green", "Pink / Orange"]
            rows = [{"number": 24-i, "class_id": [1,3,4,2][i%4],
                     "label": labels[i%4], "source": "fixture", "decision_kind": "hue",
                     "image_url": "/v1/dev/fixture-image?index="+str(i)}
                    for i in range(24)]
            return {"synthetic": True, "ready": True, "boot_id": "fixture",
                    "profile_name": "Simulated sprinkles", "last_result": rows[0],
                    "sort_history": rows, "injection": {"mode": "automated"}}, "application/json"
        if route == "/v1/dev/fixture-image":
            index = int(param("index", "0"))
            if not 0 <= index < 24:
                raise ValueError("fixture index outside range")
            return fixture_image(index), "image/jpeg"
        raise ValueError("unknown dev endpoint")

    def post(self, route, message):
        if not isinstance(message, dict):
            raise ValueError("expected JSON object")
        if route == "/v1/dev/validate-profile":
            profile, map_changed = self.validate(message.get("profile"))
            return {"ok": True, "profile": profile, "class_map_changed": map_changed,
                    "applied": False, "model_loaded": False}
        if route == "/v1/dev/stage-preset":
            active = self.active()
            name = message.get("name")
            if not isinstance(name, str) or name not in PRESETS:
                raise ValueError("unknown built-in preset")
            profile = stage_builtin_profile(name, active["config"])
            return {"ok": True, "profile": profile, "applied": False}
        if route == "/v1/dev/save-profile":
            profile, _ = self.validate(message.get("profile"))
            data = json_bytes(profile)
            if len(data) > MAX_MESSAGE:
                raise ValueError("profile exceeds control limit")
            name = clean_name(message.get("name"))
            if not name.endswith(".json"):
                raise ValueError("profile name must end in .json")
            immutable_write(self.profiles, name, data)
            return {"ok": True, "name": name, "sha256": hashlib.sha256(data).hexdigest(),
                    "applied": False}
        if route == "/v1/dev/upload-model":
            model = message.get("model")
            if not isinstance(model, dict) or model.get("format") != "sic-classical-v1":
                raise ValueError("only safe classical JSON model format supported")
            data = json_bytes(model)
            if len(data) > MAX_MODEL:
                raise ValueError("model too large")
            digest = hashlib.sha256(data).hexdigest()
            path = self.models / (digest+".json")
            if path.exists():
                if bounded_read(path, MAX_MODEL) != data:
                    raise ValueError("existing model digest collision")
            else:
                path = immutable_write(self.models, digest+".json", data)
            return {"ok": True, "path": str(path), "sha256": digest,
                    "validated_for_inference": False, "applied": False}
        if route == "/v1/dev/replay":
            if time.monotonic() - self.last_replay < 2:
                raise ValueError("replay rate limit: one per two seconds")
            self.last_replay = time.monotonic()
            active = self.active()
            profile, _ = self.validate(message.get("profile", active), active)
            config = profile["config"]
            backend = config["classifier"]["backend"]
            if backend not in REPLAY_BACKENDS:
                raise ValueError("backend unavailable for isolated replay")
            if message.get("source") == "dataset":
                path = safe_path(self.datasets, message.get("path"))
                if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                    raise ValueError("replay requires an image")
            elif message.get("source") == "preview":
                path = self.runtime / "remote-preview.jpg"
                if time.time() - path.stat().st_mtime > 3:
                    raise ValueError("preview stale")
            else:
                raise ValueError("source must be dataset or preview")
            raw = bounded_read(path)
            frame = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None or frame.shape[0]*frame.shape[1] > 4096*2160:
                raise ValueError("invalid or oversized image")
            classifier = make_classifier(config["classifier"], config["roi"])
            result = classify_frame(classifier, cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), config)
            return {"ok": True, "class_id": result.class_id, "label": result.label,
                    "score": result.score, "latency_ms": result.latency_ms,
                    "details": json.loads(json.dumps(result.details, default=str)),
                    "transmitted": False, "applied": False}
        raise ValueError("unknown dev endpoint")
