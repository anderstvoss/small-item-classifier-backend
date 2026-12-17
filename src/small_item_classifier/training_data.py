"""Versioned, non-destructive ground-truth capture for model training.

A capture is an RGB PNG plus an immutable JSONL annotation. User-labeled
bounding boxes describe the object, not the broader classifier search ROI.
Nothing in this module controls the MCU, GPIO, or lights.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

import cv2
import numpy as np

from .color_profile import region_mask, validate_profile


DATA_VERSION = 1
IDENTIFIER = re.compile(r"^[a-zA-Z0-9_.-]{1,100}$")


def clean_profile(profile):
    result = validate_profile(profile)
    result.pop("_source_dir", None)
    return result


def profile_hash(profile):
    data = json.dumps(clean_profile(profile), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def validate_bbox(box, width, height):
    if (not isinstance(box, (list, tuple)) or len(box) != 4 or
            any(type(v) is not int for v in box)):
        raise ValueError("object bounding box must be four integer pixels [x,y,w,h]")
    x, y, w, h = box
    if x < 0 or y < 0 or w < 2 or h < 2 or x + w > width or y + h > height:
        raise ValueError("object bounding box outside image or smaller than 2x2")
    return [x, y, w, h]


def suggest_bbox(frame, profile):
    """Optional HSV foreground suggestion, never ground truth without operator review."""
    profile = clean_profile(profile)
    height, width = frame.shape[:2]
    bounds, region = region_mask(profile["region"], width, height)
    x, y, w, h = bounds
    hsv = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_RGB2HSV)
    t = profile["thresholds"]
    mask = ((hsv[:, :, 1] >= t["min_saturation"]) &
            (hsv[:, :, 2] >= t["min_value"]) & region).astype(np.uint8) * 255
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n < 2:
        return None
    candidate = max(stats[1:], key=lambda row: int(row[cv2.CC_STAT_AREA]))
    bx, by, bw, bh, area = map(int, candidate)
    if area < t["min_area"] or area > w * h * t["max_area_fraction"]:
        return None
    if bw < 2 or bh < 2:
        return None
    return [x + bx, y + by, bw, bh]


def _write_json_atomic(path, data):
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    try:
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class DatasetStore:
    """One capture directory per immutable profile version.

    The caller must provide a distinct object_id for each *physical item*.
    Multiple frames of that item share the ID and cannot cross split boundaries.
    """

    def __init__(self, directory, profile):
        self.root = Path(directory).expanduser().resolve()
        self.profile = clean_profile(profile)
        self.sha = profile_hash(self.profile)
        self.root.mkdir(parents=True, exist_ok=True)
        for folder in ("images", "annotations", "previews"):
            (self.root / folder).mkdir(exist_ok=True)
        metadata = self.root / "dataset.json"
        existing = self.root / "profile.json"
        if metadata.exists() != existing.exists():
            raise ValueError("incomplete dataset metadata; do not overwrite")
        if existing.exists():
            saved = json.loads(existing.read_text(encoding="utf-8"))
            if profile_hash(saved) != self.sha:
                raise ValueError("profile changed; start a new dataset directory")
        else:
            _write_json_atomic(existing, self.profile)
            _write_json_atomic(metadata, {
                "schema_version": DATA_VERSION,
                "profile_sha256": self.sha,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "classes": [{"id": c["id"], "label": c["label"]}
                            for c in self.profile["colors"]],
            })
        self.manifest = self.root / "samples.jsonl"

    def capture(self, rgb, class_id, object_id, *, bbox=None,
                annotation_source="manual", trigger="operator", session_id="",
                camera_settings=None, allow_unboxed=False):
        if (not isinstance(rgb, np.ndarray) or rgb.dtype != np.uint8 or
                rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.size):
            raise ValueError("capture requires a real uint8 RGB frame")
        if type(class_id) is not int or class_id not in {
                row["id"] for row in self.profile["colors"]}:
            raise ValueError("select a defined, nonzero ground-truth class")
        if not isinstance(object_id, str) or not IDENTIFIER.fullmatch(object_id):
            raise ValueError("object ID must be 1–100 letters, numbers, _, - or .")
        if not isinstance(session_id, str) or (session_id and
                                                 not IDENTIFIER.fullmatch(session_id)):
            raise ValueError("invalid session ID")
        height, width = rgb.shape[:2]
        if self.profile["region"]["reference_size"] != [width, height]:
            raise ValueError("camera resolution differs from profile reference size")
        if bbox is None and not allow_unboxed:
            bbox = suggest_bbox(rgb, self.profile)
            annotation_source = "hsv_suggestion"
        if bbox is None and not allow_unboxed:
            raise ValueError("no object located; drag a manual bounding box")
        if bbox is None:
            annotation_source = "class_only"  # image label, NOT a fabricated object bounding box
        else:
            bbox = validate_bbox(bbox, width, height)
        label = next(x["label"] for x in self.profile["colors"] if x["id"] == class_id)
        sample_id = uuid.uuid4().hex
        image = f"images/{sample_id}.png"
        annotation = f"annotations/{sample_id}.json"
        preview = f"previews/{sample_id}.png"
        record = {
            "schema_version": DATA_VERSION, "sample_id": sample_id,
            "image": image, "annotation": annotation,
            "class_id": class_id, "label": label, "object_id": object_id,
            "session_id": session_id, "bbox_xywh": bbox,
            "annotation_source": annotation_source, "operator_verified": True,
            "trigger": trigger, "profile_sha256": self.sha,
            "lighting": self.profile.get("lighting"),
            "camera_settings": camera_settings or {},
            "utc": datetime.now(timezone.utc).isoformat(),
            "width": width, "height": height,
        }
        encoded = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))[1]
        overlay = rgb.copy()
        if bbox is not None:
            x, y, w, h = bbox
            cv2.rectangle(overlay, (x, y), (x+w-1, y+h-1), (0, 255, 255), 2)
        else:
            x, y = 4, 4
        cv2.putText(overlay, f"{class_id}: {label}", (x, max(16, y-5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        marked = cv2.imencode(".png", cv2.cvtColor(overlay, cv2.COLOR_RGB2BGR))[1]
        for relative, bytes_ in ((image, encoded.tobytes()),
                                 (preview, marked.tobytes())):
            target = self.root / relative
            with target.open("xb") as handle:
                handle.write(bytes_)
                handle.flush()
                os.fsync(handle.fileno())
        _write_json_atomic(self.root / annotation, record)
        with self.manifest.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record


def read_samples(directory):
    root = Path(directory).expanduser().resolve()
    info = json.loads((root / "dataset.json").read_text(encoding="utf-8"))
    profile = json.loads((root / "profile.json").read_text(encoding="utf-8"))
    if info["schema_version"] != DATA_VERSION or info["profile_sha256"] != profile_hash(profile):
        raise ValueError("dataset schema or profile fingerprint mismatch")
    records = []
    seen = set()
    for line in (root / "samples.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("schema_version") != DATA_VERSION or r.get("profile_sha256") != info["profile_sha256"]:
            raise ValueError("sample schema/profile mismatch")
        if r["sample_id"] in seen:
            raise ValueError("duplicate sample id")
        seen.add(r["sample_id"])
        if not r.get("operator_verified"):
            continue
        class_lookup = {c["id"]: c["label"] for c in profile["colors"]}
        if r["class_id"] not in class_lookup or r.get("label") != class_lookup[r["class_id"]]:
            raise ValueError("sample class/label not defined in profile")
        if r["bbox_xywh"] is not None:
            validate_bbox(r["bbox_xywh"], r["width"], r["height"])
        elif r.get("annotation_source") != "class_only":
            raise ValueError("unboxed sample requires explicit image-level label")
        if not IDENTIFIER.fullmatch(r["object_id"]):
            raise ValueError("sample physical object ID is invalid")
        img = (root / r["image"]).resolve()
        if not img.is_relative_to(root) or not img.is_file():
            raise ValueError("missing or unsafe sample image")
        records.append(r)
    return root, profile, records
