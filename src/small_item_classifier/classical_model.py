"""Safe JSON inference for traditional image classifiers on Raspberry Pi.

No pickle, joblib or scikit-learn is needed on the deployed Pi.
Feature specification is versioned and shared with the training pipeline.
"""
import json
from pathlib import Path
import time

import cv2
import numpy as np

from .types import Result
from .model_integrity import verify_model_digest
from .experimental_models import foreground_features, probabilities as experimental_probabilities, validate_parameters

FORMAT = "sic-classical-v1"
FEATURES = "rgb-hsv-hist-v1"
GEOMETRY_FEATURES = "rgb-hsv-geometry-v2"
FOREGROUND_FEATURES = "foreground-hsv-v1"
FEATURE_COUNTS = {FEATURES: 58, GEOMETRY_FEATURES: 71, FOREGROUND_FEATURES: 8}


def image_features(rgb, feature_spec=FEATURES):
    """Fixed 58-dimensional signature of the same ROI used during inference."""
    if (rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8
            or min(rgb.shape[:2]) < 2):
        raise ValueError("expected nonempty uint8 RGB crop")
    if feature_spec == FOREGROUND_FEATURES:
        return foreground_features(rgb)
    sample = cv2.resize(rgb, (64, 64), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(sample, cv2.COLOR_RGB2HSV)
    features = []
    for channel in cv2.split(sample):
        counts, _ = np.histogram(channel, bins=8, range=(0, 256))
        features.extend((counts / channel.size).tolist())
    for channel, bins, upper in ((hsv[:, :, 0], 12, 180),
                                 (hsv[:, :, 1], 8, 256),
                                 (hsv[:, :, 2], 8, 256)):
        counts, _ = np.histogram(channel, bins=bins, range=(0, upper))
        features.extend((counts / channel.size).tolist())
    features.extend((sample.mean(axis=(0, 1)) / 255).tolist())
    features.extend((sample.std(axis=(0, 1)) / 255).tolist())
    if feature_spec == GEOMETRY_FEATURES:
        # Estimate foreground from its distance to the border background.
        # Assumes a single object on a reasonably uniform, unobstructed ROI.
        border = np.concatenate((sample[0], sample[-1], sample[:, 0], sample[:, -1]))
        background = np.median(border.astype(np.float32), axis=0)
        distance = np.linalg.norm(sample.astype(np.float32) - background, axis=2)
        distance = np.clip(distance, 0, 255).astype(np.uint8)
        threshold, mask = cv2.threshold(distance, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        mask[distance < max(8, threshold)] = 0
        contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        outer = [] if hierarchy is None else [
            i for i, h in enumerate(hierarchy[0]) if h[3] == -1]
        geometry = [0.0] * 13
        if outer:
            index = max(outer, key=lambda i: cv2.contourArea(contours[i]))
            contour = contours[index]
            area = cv2.contourArea(contour)
            perimeter = cv2.arcLength(contour, True)
            _, _, width, height = cv2.boundingRect(contour)
            hull = cv2.contourArea(cv2.convexHull(contour))
            holes = sum(h[3] == index for h in hierarchy[0])
            moments = cv2.HuMoments(cv2.moments(contour)).ravel()
            hu = [-np.sign(v) * np.log10(max(abs(v), 1e-30)) if v else 0.0
                  for v in moments]
            geometry = [area / 4096, perimeter / 256,
                        min(width, height) / max(width, height),
                        4 * np.pi * area / perimeter**2 if perimeter else 0,
                        area / hull if hull else 0, float(holes), *hu]
        features.extend(geometry)
    elif feature_spec != FEATURES:
        raise ValueError("unsupported feature specification")
    return np.asarray(features, dtype=np.float64)


def _probabilities(params, features, algorithm):
    if algorithm == "experimental":
        return experimental_probabilities(params, features)
    if algorithm == "logistic_regression":
        center = np.asarray(params["mean"], dtype=np.float64)
        scale = np.asarray(params["scale"], dtype=np.float64)
        if len(center) != len(features) or np.any(scale <= 0):
            raise ValueError("invalid exported scaler")
        x = (features - center) / scale
        coef = np.asarray(params["coef"], dtype=np.float64)
        bias = np.asarray(params["intercept"], dtype=np.float64)
        logits = coef @ x + bias
        if len(logits) == 1:  # sklearn binary decision function
            p1 = 1.0 / (1.0 + np.exp(-np.clip(logits[0], -100, 100)))
            return np.array([1.0-p1, p1])
        values = np.exp(logits - np.max(logits))
        return values / values.sum()
    if algorithm == "random_forest":
        total = None
        trees = params["trees"]
        if not trees:
            raise ValueError("empty random forest")
        for t in trees:
            idx = 0
            left, right, feat, cuts = (
                t["children_left"], t["children_right"], t["feature"], t["threshold"])
            for _ in range(len(left)):
                if left[idx] < 0:
                    break
                index = feat[idx]
                if index < 0 or index >= len(features):
                    raise ValueError("invalid forest feature index")
                idx = left[idx] if features[index] <= cuts[idx] else right[idx]
                if idx < 0 or idx >= len(left):
                    raise ValueError("invalid forest child index")
            else:
                raise ValueError("cyclic random forest tree")
            values = np.asarray(t["values"][idx], dtype=np.float64)
            if np.any(values < 0) or values.sum() <= 0:
                raise ValueError("invalid leaf distribution")
            p = values / values.sum()
            total = p if total is None else total + p
        return total / len(trees)
    raise ValueError("unsupported classical algorithm")


class ClassicalClassifier:
    def __init__(self, settings):
        path = Path(settings.get("model") or "")
        if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("classifier.model must be an existing JSON artifact under 32 MiB")
        verify_model_digest(path, settings.get("model_sha256"))
        model = json.loads(path.read_text(encoding="utf-8"))
        if model.get("format") != FORMAT or model.get("feature_spec") not in FEATURE_COUNTS:
            raise ValueError("unsupported classical model format/feature version")
        self.feature_spec = model["feature_spec"]
        self.algorithm = model.get("algorithm")
        if self.algorithm not in ("logistic_regression", "random_forest", "experimental"):
            raise ValueError("unsupported classical model algorithm")
        self.classes = model["classes"]
        expected = [(c["id"], c["label"]) for c in settings["classes"]]
        actual = [(c["id"], c["label"]) for c in self.classes]
        if expected != actual:
            raise ValueError("model class IDs/order differ from active profile")
        self.params = model["parameters"]
        if self.algorithm == "experimental":
            if self.feature_spec != FOREGROUND_FEATURES or len(self.classes) != 4:
                raise ValueError("experimental models require foreground-hsv-v1 and four classes")
            validate_parameters(self.params)
        self.threshold = float(settings.get("threshold", 0.7))
        if not 0 < self.threshold <= 1:
            raise ValueError("confidence threshold must lie in (0,1]")
        # Preflight catches incorrectly-shaped exports at activation time.
        probs = _probabilities(self.params, np.zeros(FEATURE_COUNTS[self.feature_spec], dtype=np.float64),
                               self.algorithm)
        if len(probs) != len(self.classes) or not np.all(np.isfinite(probs)):
            raise ValueError("model output dimension differs from class mapping")

    def classify(self, rgb):
        start = time.perf_counter()
        values = _probabilities(self.params, image_features(rgb, self.feature_spec), self.algorithm)
        if not np.all(np.isfinite(values)) or not np.isclose(values.sum(), 1, atol=0.0001):
            raise ValueError("invalid probability vector")
        index = int(np.argmax(values))
        score = float(values[index])
        if score < self.threshold:
            return Result(0, "UNKNOWN", score, (time.perf_counter()-start)*1000)
        row = self.classes[index]
        return Result(row["id"], row["label"], score,
                      (time.perf_counter()-start)*1000)
