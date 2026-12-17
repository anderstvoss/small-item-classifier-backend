"""Service-owned injectable sorting decisions and training-image persistence.

The GUI never opens UART or camera devices. All pending request state is held
here, including decisions consumed from the preloaded FIFO/LIFO queue.
"""
from collections import deque
from datetime import datetime, timezone
import json
import math
import logging
import queue
import shutil
import threading
import tempfile
from pathlib import Path
import time
import uuid

import cv2

from .byte_uart import encode_class
from .training_data import DatasetStore, IDENTIFIER

DATA_ROOT = Path("/var/lib/small-item-classifier/datasets")
MAX_QUEUE = 256
CAPTURE_FREE_RESERVE = 256 * 1024 * 1024


def require_capture_space(directory, frame):
    """Leave reserve space for the OS; include conservative frame/preview overhead."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(directory).free < CAPTURE_FREE_RESERVE + 3 * frame.nbytes:
        raise OSError("capture paused: less than 256 MiB free disk reserve")


class InjectionController:
    def __init__(self, valid_ids, timeout_s=2.0, *, data_root=None):
        self.data_root = Path(data_root if data_root is not None else DATA_ROOT).resolve()
        if not math.isfinite(timeout_s) or not 0 < timeout_s <= 55:
            raise ValueError("injection timeout must be finite and between 0 and 55 seconds")
        self.valid_ids = set(valid_ids) | {0}
        self.timeout_s = timeout_s
        self.mode = "automated"
        self.policy = "fifo"
        self.queue = deque()
        self.pending = None
        self.fixed_class = None
        self.continuous_enabled = False
        self.continuous_directory = str(self.data_root / "continuous")
        self.continuous_interval_s = 1.0
        self.next_capture = 0.0
        self.annotation_enabled = False
        self.trust_injected_labels = False
        self.capture_group = ""
        self.directory = str(self.data_root / "injection")

    def validate_id(self, class_id):
        if type(class_id) is not int or class_id not in self.valid_ids:
            raise ValueError("class must be a configured integer ID (0 means reject)")
        encode_class(class_id) if max(self.valid_ids) <= 9 else None
        return class_id

    def set_mode(self, mode):
        if mode not in ("automated", "injectable", "developer"):
            raise ValueError("mode must be automated, injectable or developer")
        if self.pending is not None:
            raise ValueError("resolve the pending request before switching modes")
        self.mode = mode
        if mode != "injectable":
            self.fixed_class = None
            self.continuous_enabled = False
        return self.state()

    def set_policy(self, policy):
        if policy not in ("fifo", "lifo"):
            raise ValueError("queue policy must be fifo or lifo")
        self.policy = policy
        return self.state()

    def enqueue(self, ids):
        if not isinstance(ids, list) or len(ids) + len(self.queue) > MAX_QUEUE:
            raise ValueError("queue capacity is 256 entries")
        self.queue.extend([self.validate_id(x) for x in ids])
        return self.state()

    def begin(self, frame, seq=None, now=None):
        if self.mode != "injectable":
            raise ValueError("not in injectable mode")
        if self.pending is not None:
            raise ValueError("another sorting request is pending")
        if self.fixed_class is not None:
            return self.fixed_class, {"frame": frame.copy(), "seq": seq,
                                      "id": uuid.uuid4().hex, "source": "fixed"}
        if self.queue:
            result = self.queue.popleft() if self.policy == "fifo" else self.queue.pop()
            return result, {"frame": frame.copy(), "seq": seq, "id": uuid.uuid4().hex,
                            "source": "queued"}
        self.pending = {"id": uuid.uuid4().hex, "seq": seq, "frame": frame.copy(),
                        "started": time.monotonic() if now is None else now}
        return None, self.pending

    def answer(self, request_id, class_id):
        if self.pending is None or self.pending["id"] != request_id:
            raise ValueError("pending request is absent or stale")
        self.validate_id(class_id)
        request = self.pending
        self.pending = None
        return class_id, request

    def cancel(self):
        """Discard an outstanding request after a service-side fault."""
        request, self.pending = self.pending, None
        return request

    def expire(self, now=None):
        if self.pending is None:
            return None
        at = time.monotonic() if now is None else now
        if at - self.pending["started"] < self.timeout_s:
            return None
        request, self.pending = self.pending, None
        return 0, request

    def check_class_update(self, classes):
        new = {x["id"] for x in classes} | {0}
        if self.pending is not None or self.queue or self.fixed_class is not None:
            raise ValueError("cannot change class mapping with pending/queued/fixed injections")
        return new

    def update_classes(self, classes):
        self.valid_ids = self.check_class_update(classes)

    def set_fixed_class(self, enabled, class_id=None):
        if type(enabled) is not bool:
            raise ValueError("fixed class enabled must be boolean")
        if enabled and self.mode != "injectable":
            raise ValueError("fixed class requires injectable mode")
        self.fixed_class = self.validate_id(class_id) if enabled else None
        return self.state()

    def set_continuous(self, enabled, directory=None, interval_s=None):
        if type(enabled) is not bool:
            raise ValueError("continuous enabled must be boolean")
        if enabled:
            if self.mode != "injectable":
                raise ValueError("continuous capture requires injectable mode")
            if type(interval_s) not in (int, float) or not math.isfinite(interval_s) or not 0.2 <= interval_s <= 3600:
                raise ValueError("capture interval must be between 0.2 and 3600 seconds")
            target = Path(directory).expanduser().resolve()
            if not target.is_relative_to(self.data_root):
                raise ValueError("capture directory must be inside " + str(self.data_root))
            target.mkdir(parents=True, exist_ok=True)
            if not target.is_dir():
                raise ValueError("capture destination must be a directory")
            self.continuous_directory = str(target)
            self.continuous_interval_s = float(interval_s)
            self.next_capture = 0.0
        self.continuous_enabled = enabled
        return self.state()

    def manual_capture_directory(self, directory):
        if self.mode != "injectable":
            raise ValueError("manual capture requires injectable mode")
        if not isinstance(directory, str) or not directory.strip():
            raise ValueError("capture directory is required")
        target = Path(directory).expanduser().resolve()
        if not target.is_relative_to(self.data_root):
            raise ValueError("capture directory must be inside " + str(self.data_root))
        return target

    def capture_due(self, now):
        return self.mode == "injectable" and self.continuous_enabled and now >= self.next_capture

    def mark_capture(self, now):
        self.next_capture = now + self.continuous_interval_s

    def set_annotation(self, enabled, directory, trust_injected_labels=False, capture_group=""):
        if type(enabled) is not bool:
            raise ValueError("annotation enabled must be boolean")
        if type(trust_injected_labels) is not bool:
            raise ValueError("trust_injected_labels must be boolean")
        if not isinstance(capture_group, str):
            raise ValueError("capture group must be a string")
        capture_group = capture_group.strip()
        if enabled and trust_injected_labels and (len(capture_group) > 90 or not IDENTIFIER.fullmatch(capture_group)):
            raise ValueError("enter a collection group (1–90 letters, digits, _, -, .)")
        target = Path(directory).expanduser().resolve()
        if not target.is_relative_to(self.data_root):
            raise ValueError("dataset must be inside " + str(self.data_root))
        if enabled:
            target.mkdir(parents=True, exist_ok=True)
            if not target.is_dir():
                raise ValueError("dataset destination must be a directory")
            # Test actual service write access without leaving a dataset file.
            with tempfile.TemporaryFile(dir=target):
                pass
        self.directory = str(target)
        self.annotation_enabled = enabled
        self.trust_injected_labels = enabled and trust_injected_labels
        self.capture_group = capture_group
        return self.state()

    def state(self):
        p = self.pending
        return {"mode": self.mode, "queue_policy": self.policy,
                "queue": list(self.queue), "annotation_enabled": self.annotation_enabled,
                "annotation_directory": self.directory,
                "trust_injected_labels": self.trust_injected_labels,
                "capture_group": self.capture_group,
                "fixed_class": self.fixed_class,
                "continuous_enabled": self.continuous_enabled,
                "continuous_directory": self.continuous_directory,
                "continuous_interval_s": self.continuous_interval_s,
                "pending": None if p is None else {
                    "id": p["id"], "seq": p["seq"], "elapsed_s": round(
                        time.monotonic() - p["started"], 2),
                    "timeout_s": self.timeout_s}}


def store_injection(directory, frame, class_id, config, request_id, *, bbox=None,
                    source="operator", object_id=None, trust_injected_labels=False,
                    capture_group=""):
    """Keep original RGB images with verified class and physical object ID.

    Fixed/queued labels are trainable only with explicit authorization and a
    collection group. Rejects and unverified samples remain pending. Disk
    writes do not determine the UART response.
    """
    root = Path(directory)
    require_capture_space(root, frame)
    from .color_profile import default_profile
    profile = default_profile(config, (frame.shape[1], frame.shape[0]))
    # Dataset collection is independent of the active inference crop. Training
    # uses an explicit crop chosen later; the stored original remains unmodified.
    profile["region"] = {"shape": "rectangle", "bounds": [0, 0, frame.shape[1], frame.shape[0]],
                         "margin_px": 0, "reference_size": [frame.shape[1], frame.shape[0]]}
    if class_id != 0 and source in ("fixed", "queued") and trust_injected_labels:
        if not isinstance(capture_group, str) or len(capture_group) > 90 or not IDENTIFIER.fullmatch(capture_group):
            raise ValueError("invalid collection group")
        # All captures of this class in the same collection are one split group,
        # not independent physical objects. DatasetStore generates unique sample IDs.
        object_id = f"{capture_group}-c{class_id}"
        return DatasetStore(root, profile).capture(
            frame, class_id, object_id, allow_unboxed=True, trigger=source,
            session_id="injection", camera_settings=config.get("camera"))
    verified_id = isinstance(object_id, str) and IDENTIFIER.fullmatch(object_id)
    if class_id != 0 and source == "operator" and verified_id:
        return DatasetStore(root, profile).capture(
            frame, class_id, object_id, bbox=bbox, allow_unboxed=True,
            annotation_source="operator_bbox", trigger=source,
            session_id="injection", camera_settings=config.get("camera"))
    pending = root / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    image = pending / (request_id + ".png")
    metadata = pending / (request_id + ".json")
    ok, encoded = cv2.imencode(".png", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
    if not ok:
        raise OSError("unable to encode injection frame")
    with image.open("xb") as handle:
        handle.write(encoded.tobytes())
    metadata.write_text(json.dumps({
        "schema_version": 1, "request_id": request_id, "class_id": class_id,
        "label": next((x["label"] for x in config["classifier"]["classes"]
                       if x["id"] == class_id), "UNKNOWN"),
        "image": image.name, "object_id": object_id or request_id,
        "bbox_xywh": None, "operator_verified": False,
        "reason": ("reject class" if not class_id else
                   "operator-confirmed class and physical object ID required"),
        "source": source, "utc": datetime.now(timezone.utc).isoformat(),
        "lighting": config["lighting"], "camera_settings": config["camera"],
    }, indent=2), encoding="utf-8")
    return {"image": str(image), "annotation": str(metadata),
            "operator_verified": False}


def store_continuous(directory, frame):
    """Write an unlabeled, uncropped RGB acquisition atomically."""
    root = Path(directory)
    require_capture_space(root, frame)
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ") + "_" + uuid.uuid4().hex
    image = root / (name + ".png")
    temp = root / (name + ".tmp")
    ok, encoded = cv2.imencode(".png", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
    if not ok:
        raise OSError("unable to encode continuous frame")
    try:
        temp.write_bytes(encoded.tobytes())
        temp.replace(image)
    finally:
        temp.unlink(missing_ok=True)
    return image


class CaptureWriter:
    """Bounded, nonblocking submission; one disk writer owns dataset writes."""
    def __init__(self):
        self.jobs = queue.Queue(maxsize=8)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.stats = {kind: {"saved": 0, "dropped": 0, "failed": 0, "error": ""}
                      for kind in ("continuous", "annotation", "manual")}
        self.stats["manual"].update({"request_id": None, "status": "idle", "path": None})
        self.stats["annotation"].update({"trainable": 0, "pending": 0, "last_path": None})
        self.worker = threading.Thread(target=self._run, daemon=True, name="sic-capture-writer")
        self.worker.start()

    def state(self):
        with self.lock:
            return {kind: dict(stats) for kind, stats in self.stats.items()}

    def _count(self, kind, key, error=None):
        with self.lock:
            self.stats[kind][key] += 1
            if error is not None:
                self.stats[kind]["error"] = str(error)[:200]

    def submit(self, kind, callback, *args, **kwargs):
        try:
            if self.stop.is_set() or (kind == "continuous" and self.jobs.qsize() >= 4):
                raise queue.Full
            self.jobs.put_nowait((kind, callback, args, kwargs))
        except queue.Full:
            self._count(kind, "dropped", "capture writer backlog full")
            return False
        return True

    def submit_manual(self, directory, frame):
        """Queue one manual acquisition; expose its actual disk-write outcome."""
        with self.lock:
            if self.stats["manual"]["status"] == "pending":
                raise ValueError("a manual capture is already pending")
            request_id = uuid.uuid4().hex
            self.stats["manual"].update(request_id=request_id, status="pending", path=None, error="")
        if not self.submit("manual", store_continuous, directory, frame.copy()):
            with self.lock:
                self.stats["manual"]["status"] = "failed"
            raise ValueError("capture writer backlog full or stopped")
        return request_id

    def _run(self):
        while not self.stop.is_set() or not self.jobs.empty():
            try:
                kind, callback, args, kwargs = self.jobs.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                result = callback(*args, **kwargs)
                if kind == "manual":
                    with self.lock:
                        self.stats[kind].update(status="saved", path=str(result), error="")
                        self.stats[kind]["saved"] += 1
                elif kind == "annotation" and isinstance(result, dict):
                    with self.lock:
                        stats = self.stats[kind]
                        stats["saved"] += 1
                        stats["trainable" if result.get("operator_verified") else "pending"] += 1
                        stats["last_path"] = str(result.get("image", ""))
                else:
                    self._count(kind, "saved")
            except Exception as exc:
                if kind == "manual":
                    with self.lock:
                        self.stats[kind].update(status="failed", path=None, error=str(exc)[:200])
                        self.stats[kind]["failed"] += 1
                else:
                    self._count(kind, "failed", exc)
                logging.getLogger(__name__).exception("capture write failed")
            finally:
                self.jobs.task_done()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=3)
