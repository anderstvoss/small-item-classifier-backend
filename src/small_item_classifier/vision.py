"""Fast calibrated hue segmentation for isolated colorful items."""
import time
import cv2
import numpy as np
from .types import Result


def crop(rgb: np.ndarray, roi: list[int] | None) -> np.ndarray:
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
        raise ValueError("expected uint8 RGB array [height,width,3]")
    if roi is None:
        return rgb
    x, y, w, h = map(int, roi)
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > rgb.shape[1] or y + h > rgb.shape[0]:
        raise ValueError("ROI outside image")
    return rgb[y:y + h, x:x + w]


# OpenCV's 8-bit hue is one of only 180 bins. Histogram + table lookup avoids
# allocating a complex exponential for every pixel in each classification.
_ANGLES = np.arange(180, dtype=np.float64) * (2.0 * np.pi / 180.0)
_HUE_SIN = np.sin(_ANGLES)
_HUE_COS = np.cos(_ANGLES)


def circular_hue(h: np.ndarray) -> tuple[float, float]:
    """Mean OpenCV hue and resultant concentration using 180-bin statistics."""
    if not h.size:
        return 0.0, 0.0
    pixels = np.asarray(h, dtype=np.uint8).reshape(-1)
    if np.any(pixels >= 180):
        raise ValueError("OpenCV hue must be in [0,180)")
    counts = np.bincount(pixels, minlength=180).astype(np.float64, copy=False)
    x = float(np.dot(counts, _HUE_COS))
    y = float(np.dot(counts, _HUE_SIN))
    concentration = min(1.0, float(np.hypot(x, y) / pixels.size))
    return (float(np.arctan2(y, x)) * 180.0 / (2.0 * np.pi)) % 180.0, concentration


def hue_distance(a: float, b: float) -> float:
    diff = abs(a - b) % 180.0
    return min(diff, 180.0 - diff)


class HSVClassifier:
    """Hue-based classifier; requires a contrasting background and calibrated light.

    Low-saturation items (white/black/brown) need another segmentation/backend.
    The score is a heuristic quality metric, not a probability.
    """

    def __init__(self, config: dict):
        self.config = config

    def classify(self, rgb: np.ndarray) -> Result:
        t0 = time.perf_counter()
        c = self.config
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        mask = (hsv[:, :, 1] >= c["min_saturation"]) & (hsv[:, :, 2] >= c["min_value"])
        pixels = hsv[:, :, 0][mask]
        details = {"valid_pixels": int(pixels.size)}
        if pixels.size < c["min_pixels"]:
            return Result(0, "UNKNOWN", 0.0, (time.perf_counter()-t0)*1000, details)
        mean, concentration = circular_hue(pixels)
        details.update({"mean_hue": round(mean, 2), "concentration": round(concentration, 3)})
        if concentration < c["min_concentration"]:
            return Result(0, "UNKNOWN", 0.0, (time.perf_counter()-t0)*1000, details)
        nearest = min(c["classes"], key=lambda row: hue_distance(mean, row["hue"]))
        distance = hue_distance(mean, nearest["hue"])
        details["distance"] = round(distance, 2)
        if distance > c["max_hue_distance"]:
            return Result(0, "UNKNOWN", 0.0, (time.perf_counter()-t0)*1000, details)
        score = max(0.0, 1.0 - distance / max(1, c["max_hue_distance"])) * concentration
        return Result(nearest["id"], nearest["label"], round(score, 4),
                      (time.perf_counter()-t0)*1000, details)
