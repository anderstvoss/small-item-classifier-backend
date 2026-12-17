"""Bounded, service-owned history of UART sort responses and their source images."""
from collections import deque
from pathlib import Path
import logging
import queue
import threading

import cv2

HISTORY_LIMIT = 24
LOG = logging.getLogger(__name__)


def active_crop(config, classifier):
    """Report the actual inference bounds, not the GUI's staged profile."""
    if config["classifier"]["backend"] == "localized_hsv":
        if classifier is None:
            return None
        bounds = getattr(classifier, "region_bounds", None)
        if bounds is None:
            bounds = getattr(classifier, "search_roi", None)
        return None if bounds is None else [int(v) for v in bounds]
    roi = config.get("roi")
    return None if roi is None else list(roi)


def decision_metadata(config, classifier, result, frame):
    """Snapshot the geometry and decision inputs of this sort, not a later profile."""
    if result.details.get("injected"):
        return {"decision_backend": None, "decision_crop": None,
                "decision_kind": "injected"}
    settings = config["classifier"]
    backend = settings["backend"]
    details = result.details
    bounds = details.get("search_roi", active_crop(config, classifier))
    data = {
        "decision_backend": backend,
        "decision_kind": "hue" if backend in ("hsv", "localized_hsv", "auto_object_hsv") else "model",
        "decision_crop": list(bounds) if bounds is not None else None,
        "decision_region_shape": details.get("region_shape", "rectangle"),
        "decision_frame_size": [int(frame.shape[1]), int(frame.shape[0])] if frame is not None else None,
    }
    if backend in ("localized_hsv", "auto_object_hsv") and details.get("bbox") is not None:
        data["decision_object"] = list(details["bbox"])
    if data["decision_kind"] == "hue":
        for key in ("mean_hue", "reason", "candidate_count"):
            if key in details:
                data["decision_" + key] = details[key]
        if result.class_id:
            rule = next((r for r in settings["classes"] if r["id"] == result.class_id), None)
            if rule is not None:
                data["decision_hue_center"] = rule["hue"]
                data["decision_hue_tolerance"] = (
                    settings["max_hue_distance"] if backend == "hsv"
                    else rule.get("hue_tolerance", settings.get("max_hue_distance", 14)))
    return data


class ProductionHistory:
    """Newest-first metadata ring; asynchronous JPEG thumbnails in runtime storage."""
    def __init__(self, directory, boot_id, limit=HISTORY_LIMIT):
        self.directory = Path(directory)
        self.boot_id = boot_id
        self.limit = limit
        self.rows = deque()
        self.lock = threading.Lock()
        self.jobs = queue.Queue(maxsize=4)
        self.stop = threading.Event()
        self.available = True
        try:
            self.directory.mkdir(exist_ok=True)
            # Service owns this dedicated directory. Remove orphaned thumbnails.
            for path in self.directory.glob("sort-*.jpg*"):
                path.unlink(missing_ok=True)
        except OSError:
            self.available = False
            LOG.exception("production thumbnail storage unavailable")
        self.worker = threading.Thread(target=self._run, daemon=True,
                                       name="sic-production-history")
        self.worker.start()

    def state(self):
        with self.lock:
            return [dict(row) for row in self.rows]

    def _path(self, number):
        return self.directory / f"sort-{self.boot_id}-{number}.jpg"

    def record(self, result, frame):
        row = dict(result)
        row["image"] = None
        row["image_status"] = "pending" if self.available and frame is not None else "unavailable"
        with self.lock:
            self.rows.appendleft(row)
            if len(self.rows) > self.limit:
                expired = self.rows.pop()
                try:
                    self._path(expired["number"]).unlink(missing_ok=True)
                except OSError:
                    LOG.warning("could not evict production thumbnail", exc_info=True)
            if row["image_status"] == "pending":
                try:
                    self.jobs.put_nowait((row, frame.copy()))
                except queue.Full:
                    row["image_status"] = "dropped"

    def _run(self):
        while not self.stop.is_set() or not self.jobs.empty():
            try:
                row, frame = self.jobs.get(timeout=0.1)
            except queue.Empty:
                continue
            temp = self._path(row["number"]).with_suffix(".jpg.tmp")
            try:
                height, width = frame.shape[:2]
                scale = min(1, 480 / max(width, height))
                if scale < 1:
                    frame = cv2.resize(frame, (max(1, round(width * scale)),
                                               max(1, round(height * scale))),
                                       interpolation=cv2.INTER_AREA)
                ok, encoded = cv2.imencode(".jpg", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR),
                                          [cv2.IMWRITE_JPEG_QUALITY, 85])
                if not ok:
                    raise OSError("JPEG encoding failed")
                temp.write_bytes(encoded.tobytes())
                temp.chmod(0o640)
                with self.lock:
                    if any(r is row for r in self.rows):
                        path = self._path(row["number"])
                        temp.replace(path)
                        row["image"] = path.name
                        row["image_status"] = "ready"
            except Exception:
                with self.lock:
                    row["image_status"] = "failed"
                LOG.exception("production thumbnail failed")
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    LOG.warning("could not remove temporary thumbnail", exc_info=True)
                self.jobs.task_done()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=3)
