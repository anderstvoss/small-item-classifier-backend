"""Fast component-localized hue classifier for one tiny, slightly displaced item.

Input is RGB888 from Picamera2. The expected setup has a low-saturation,
uniform background and one saturated item somewhere within a search ROI.
Reject competing components rather than guessing which one to sort.
"""
import time

import cv2
import numpy as np

from .types import Result
from .vision import crop, circular_hue, hue_distance
from .color_profile import validate_region, region_mask


class LocalizedHSVClassifier:
    """HSV segmentation -> connected components -> candidate selection -> hue.

    All bounding boxes in Result.details are *full frame* [x,y,width,height].
    The quality score is not a calibrated probability.
    """

    def __init__(self, config: dict, search_roi: list[int] | None = None):
        self.config = config
        self.search_roi = search_roi
        self.region = (validate_region(config['region']) if config.get('region') is not None
                       else None)
        if self.region is not None and search_roi is not None:
            raise ValueError('region and legacy search_roi cannot both be set')
        # Geometry is constant for a configured classifier. Precompute once,
        # not per captured frame (especially important for thick crop margins).
        self.region_bounds = self.spatial_mask = None
        if self.region is not None:
            width, height = self.region["reference_size"]
            self.region_bounds, self.spatial_mask = region_mask(
                self.region, width, height)
        minimum = int(config.get("min_area", 16))
        if minimum < 1:
            raise ValueError("min_area must be >= 1")
        max_fraction = float(config.get("max_area_fraction", 0.10))
        if not 0 < max_fraction <= 1:
            raise ValueError("max_area_fraction must be in (0, 1]")
        for name in ("open_kernel", "close_kernel"):
            kernel = int(config.get(name, 1))
            if kernel < 1 or kernel % 2 != 1:
                raise ValueError(f"{name} must be a positive odd integer")
        ratio = float(config.get("min_dominance_ratio", 1.6))
        if ratio < 1:
            raise ValueError("min_dominance_ratio must be >= 1")
        if not config.get("classes"):
            raise ValueError("HSV classifier requires at least one calibrated class")

    def classify(self, rgb: np.ndarray) -> Result:
        start = time.perf_counter()
        c = self.config
        if self.region is None:
            region = crop(rgb, self.search_roi)
            offset_x, offset_y = (self.search_roi[:2] if self.search_roi else (0, 0))
            spatial_mask = None
        else:
            width, height = self.region["reference_size"]
            if rgb.shape[1] != width or rgb.shape[0] != height:
                raise ValueError(
                    f"profile reference frame {[width, height]} differs from "
                    f"current image {[rgb.shape[1], rgb.shape[0]]}; "
                    "capture/reconfigure for this resolution")
            offset_x, offset_y = self.region_bounds[:2]
            region = crop(rgb, self.region_bounds)
            spatial_mask = self.spatial_mask
        hsv = cv2.cvtColor(region, cv2.COLOR_RGB2HSV)
        mask = ((hsv[:, :, 1] >= int(c["min_saturation"])) &
                (hsv[:, :, 2] >= int(c["min_value"]))).astype(np.uint8)
        if spatial_mask is not None:
            mask &= spatial_mask.astype(np.uint8)
        for key, operation in (("open_kernel", cv2.MORPH_OPEN),
                               ("close_kernel", cv2.MORPH_CLOSE)):
            size = int(c.get(key, 1))
            if size > 1:
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
                mask = cv2.morphologyEx(mask, operation, kernel)
        # Reapply the drawn polygon/ellipse after morphology to prevent leakage.
        if spatial_mask is not None:
            mask &= spatial_mask.astype(np.uint8)
        region_height, region_width = mask.shape
        count, labels, stats, centroids = cv2.connectedComponentsWithStats(
            mask, connectivity=8
        )
        min_area = int(c.get("min_area", 16))
        eligible_pixels = int(spatial_mask.sum()) if spatial_mask is not None else region_height * region_width
        max_area = int(eligible_pixels * float(c.get("max_area_fraction", 0.10)))
        center = c.get("expected_center")
        if center is None:
            cx, cy = (region_width - 1) / 2, (region_height - 1) / 2
        else:
            if len(center) != 2 or not all(0 <= float(v) <= 1 for v in center):
                raise ValueError("expected_center must be two normalized coordinates [0,1]")
            cx, cy = center[0] * region_width, center[1] * region_height
        diagonal = max(1.0, float(np.hypot(region_width, region_height)))
        max_distance = float(c.get("max_center_distance_fraction", 0.65))
        weight = float(c.get("distance_weight", 0.5))
        candidates = []
        for idx in range(1, count):
            x, y, w, h, area = map(int, stats[idx])
            if not min_area <= area <= max_area:
                continue
            distance = float(np.hypot(centroids[idx, 0] - cx,
                                      centroids[idx, 1] - cy)) / diagonal
            if distance > max_distance:
                continue
            # The expected placement biases selection; it does not force a
            # fixed pixel coordinate. Area is the stronger signal by default.
            priority = area / (1 + weight * distance)
            candidates.append((priority, idx, (x, y, w, h), area, distance))
        candidates.sort(reverse=True)
        details = {"candidate_count": len(candidates),
                   "foreground_pixels": int(mask.sum()),
                   "search_roi": [int(offset_x), int(offset_y), region_width, region_height],
                   "region_shape": self.region["shape"] if self.region else "rectangle",
                   "eligible_pixels": eligible_pixels}

        def reject(reason: str):
            return Result(0, "UNKNOWN", 0.0,
                          (time.perf_counter() - start) * 1000,
                          {**details, "reason": reason})

        if not candidates:
            return reject("no_valid_object")
        # Ordered-priority object sorting requires exactly one eligible
        # component; a dominant item must not mask another valid object.
        if c.get("ordered_priority", False) and len(candidates) > 1:
            return reject("multiple_objects")

        best_priority, best_id, (x, y, w, h), area, distance = candidates[0]
        ratio = float(c.get("min_dominance_ratio", 1.6))
        if len(candidates) > 1 and best_priority < ratio * candidates[1][0]:
            return reject("multiple_objects")

        selected = labels[y:y + h, x:x + w] == best_id
        hue_pixels = hsv[y:y + h, x:x + w, 0][selected]
        mean_hue, concentration = circular_hue(hue_pixels)
        details.update({"bbox": [x + int(offset_x), y + int(offset_y), w, h],
                        "center": [round(float(centroids[best_id, 0]) + offset_x, 2),
                                   round(float(centroids[best_id, 1]) + offset_y, 2)],
                        "area_pixels": area, "center_offset_fraction": round(distance, 4),
                        "foreground_fraction": round(area / mask.size, 6),
                        "valid_pixels": len(hue_pixels),
                        "mean_hue": round(mean_hue, 2),
                        "concentration": round(concentration, 4)})
        # Legacy profiles retain nearest-hue behavior. Operator GUI enables
        # ordered_priority: each row has its own acceptance thresholds, and
        # the first accepted class wins (no implicit score reordering).
        if c.get("ordered_priority", False):
            candidate_rules = c["classes"]
        else:
            candidate_rules = [min(c["classes"], key=lambda item:
                                   hue_distance(mean_hue, item["hue"]))]
        mean_sat = float(hsv[y:y+h, x:x+w, 1][selected].mean())
        mean_val = float(hsv[y:y+h, x:x+w, 2][selected].mean())
        details.update({"mean_saturation": round(mean_sat, 2),
                        "mean_value": round(mean_val, 2)})
        for rule in candidate_rules:
            if concentration < float(rule.get("min_concentration", c["min_concentration"])):
                continue
            if area < int(rule.get("min_area", min_area)):
                continue
            if area > int(rule.get("max_area", max_area)):
                continue
            if mean_sat < float(rule.get("min_saturation", c["min_saturation"])):
                continue
            if mean_val < float(rule.get("min_value", c["min_value"])):
                continue
            hue_error = hue_distance(mean_hue, rule["hue"])
            tolerance = float(rule.get("hue_tolerance", c["max_hue_distance"]))
            if tolerance <= 0 or hue_error > tolerance:
                continue
            details["hue_distance"] = round(hue_error, 2)
            details["matched_priority"] = c["classes"].index(rule) + 1
            quality = max(0, 1 - hue_error / tolerance) * concentration
            return Result(int(rule["id"]), str(rule["label"]), round(quality, 4),
                          (time.perf_counter() - start) * 1000, details)
        return reject("no_priority_rule_matched" if c.get("ordered_priority", False)
                      else "unclassified_hue")
