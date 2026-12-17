"""Ordered per-hue connected-component detection inside an explicit crop."""
import math
import time

import cv2
import numpy as np

from .types import Result
from .vision import circular_hue, crop


class AutoObjectHSVClassifier:
    """Classify exactly one detected object using the first qualifying hue rule.

    Hue uses OpenCV bins [0,179]. Areas are in pixels and all reported bounding
    boxes are in original-frame coordinates. Score is hue concentration, not
    a calibrated probability.
    """

    def __init__(self, config, search_roi):
        if (not isinstance(search_roi, (list, tuple)) or len(search_roi) != 4
                or any(type(v) is not int for v in search_roi)
                or min(search_roi[:2]) < 0 or min(search_roi[2:]) < 1):
            raise ValueError("auto_object_hsv requires a rectangular ROI [x,y,w,h]")
        if config.get("region") is not None:
            raise ValueError("auto_object_hsv uses roi, not a legacy shaped region")
        self.roi = list(search_roi)
        self.rules = []
        rows = config.get("classes")
        if not isinstance(rows, list) or not rows:
            raise ValueError("auto_object_hsv requires at least one hue rule")
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("hue rule must be a mapping")
            ident, label = row.get("id"), row.get("label")
            if type(ident) is not int or not 1 <= ident <= 65535 or ident in seen:
                raise ValueError("hue rule IDs must be unique positive integers")
            if not isinstance(label, str) or not label.strip():
                raise ValueError("hue rule label is required")
            seen.add(ident)
            def number(key, default, low, high):
                value = row.get(key, config.get(key, default))
                if (type(value) not in (int, float) or not math.isfinite(value)
                        or not low <= value <= high):
                    raise ValueError(f"invalid hue rule {key}")
                return value
            hue = number("hue", None, 0, 179.999999)
            tolerance = number("hue_tolerance", config.get("max_hue_distance", 14), 0, 90)
            if tolerance <= 0:
                raise ValueError("hue_tolerance must be positive")
            area = number("min_area", 16, 1, self.roi[2] * self.roi[3])
            if type(area) is not int:
                raise ValueError("min_area must be an integer")
            saturation = number("min_saturation", 55, 0, 255)
            value = number("min_value", 45, 0, 255)
            concentration = number("min_concentration", 0.72, 0, 1)
            self.rules.append((ident, label, hue, tolerance, area,
                               saturation, value, concentration))

    def classify(self, rgb):
        started = time.perf_counter()
        x0, y0, _, _ = self.roi
        hsv = cv2.cvtColor(crop(rgb, self.roi), cv2.COLOR_RGB2HSV)
        hue = hsv[:, :, 0].astype(np.float32)
        details = {"search_roi": self.roi.copy(), "rules_evaluated": 0}
        qualified = np.zeros(hue.shape, dtype=np.uint8)
        first_match = None
        for priority, rule in enumerate(self.rules, 1):
            ident, label, center, tolerance, minimum, sat, val, concentration = rule
            details["rules_evaluated"] = priority
            delta = np.abs(hue - center)
            mask = ((np.minimum(delta, 180 - delta) <= tolerance)
                    & (hsv[:, :, 1] >= sat) & (hsv[:, :, 2] >= val))
            if int(mask.sum()) < minimum:
                continue
            count, labels, stats, _ = cv2.connectedComponentsWithStats(
                mask.astype(np.uint8), connectivity=8)
            candidates = sorted(range(1, count),
                                key=lambda i: (-int(stats[i, cv2.CC_STAT_AREA]), i))
            for idx in candidates:
                x, y, w, h, area = map(int, stats[idx])
                if area < minimum:
                    break
                selected = labels[y:y+h, x:x+w] == idx
                mean, quality = circular_hue(hsv[y:y+h, x:x+w, 0][selected])
                if quality < concentration:
                    continue
                qualified[y:y+h, x:x+w][selected] = 1
                if first_match is None:
                    first_match = (ident, label, quality, {
                        "matched_priority": priority, "area_pixels": area,
                        "bbox": [x0+x, y0+y, w, h], "mean_hue": round(mean, 2),
                        "concentration": round(quality, 4),
                    })
        # Count the union of qualifying pixels, so overlapping hue rules
        # cannot count the same object twice. Touching blobs remain one.
        count, _, _, _ = cv2.connectedComponentsWithStats(qualified, connectivity=8)
        details["candidate_count"] = count - 1
        if count == 2 and first_match is not None:
            ident, label, quality, match = first_match
            details.update(match)
            return Result(ident, label, round(quality, 4),
                          (time.perf_counter()-started)*1000, details)
        details["reason"] = "no_valid_object" if count == 1 else "multiple_objects"
        return Result(0, "UNKNOWN", 0.0, (time.perf_counter()-started)*1000, details)
