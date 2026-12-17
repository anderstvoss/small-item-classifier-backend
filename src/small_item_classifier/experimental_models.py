"""Versioned eight-feature color model inference; no training dependencies."""
import cv2
import numpy as np


def foreground_features(rgb):
    """Circular hue, saturation/value moments, concentration and mask fraction."""
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    mask = (hsv[:, :, 1] >= 50) & (hsv[:, :, 2] >= 190)
    pixels = hsv[mask].astype(float)
    if not len(pixels):
        return np.zeros(8)
    h = pixels[:, 0] * np.pi / 90
    s, v = pixels[:, 1:].T / 255
    c, z = np.cos(h).mean(), np.sin(h).mean()
    return np.array([c, z, s.mean(), v.mean(), s.std(), v.std(),
                     np.hypot(c, z), mask.mean()])


def softmax(x):
    x = np.asarray(x, dtype=float)
    p = np.exp(x - x.max())
    return p / p.sum()


def tree(t, x):
    while len(t) == 4 and isinstance(t[2], list):
        f, cut, left, right = t
        t = left if x[f] <= cut else right
    return np.asarray(t, dtype=float)


def probabilities(p, x):
    """Scores sum to one; AdaBoost and voting scores are not calibrated probabilities."""
    kind = p["kind"]
    if kind == "mlp":
        for i, (w, b) in enumerate(p["layers"]):
            x = np.asarray(w) @ x + np.asarray(b)
            if i < len(p["layers"]) - 1:
                x = np.maximum(x, 0.05 * x)
        return softmax(x)
    if kind == "boost":
        scores = np.array(p["prior"], dtype=float)
        for stage in p["trees"]:
            scores += p["rate"] * np.array([tree(t, x)[0] for t in stage])
        return softmax(scores)
    if kind == "ada":
        votes = sum(w * tree(t, x) for w, t in zip(p["weights"], p["trees"]))
        return votes / votes.sum()
    if kind == "forest":
        return np.mean([tree(t, x) for t in p["trees"]], axis=0)
    if kind == "vote":
        ps = [probabilities(q, x) for q in p["models"]]
        if p["hard"]:
            ps = np.eye(4)[np.argmax(ps, axis=1)]
        return np.mean(ps, axis=0)
    raise ValueError("unknown experimental algorithm")


def _array(value, shape):
    a = np.asarray(value, dtype=float)
    if a.shape != shape or not np.isfinite(a).all():
        raise ValueError("invalid experimental parameter array")
    return a


def _validate_tree(t, width, depth=0):
    if not isinstance(t, list) or depth > 16:
        raise ValueError("invalid experimental tree")
    if len(t) == 4 and isinstance(t[2], list):
        f, cut, left, right = t
        if type(f) is not int or not 0 <= f < 8 or not np.isfinite(float(cut)):
            raise ValueError("invalid experimental split")
        _validate_tree(left, width, depth + 1)
        _validate_tree(right, width, depth + 1)
    else:
        a = _array(t, (width,))
        if width == 4 and (np.any(a < 0) or not np.isclose(a.sum(), 1, atol=1e-6)):
            raise ValueError("invalid experimental leaf votes")


def validate_parameters(p, nested=False):
    """Validate complete model structure once at activation, not per frame."""
    if not isinstance(p, dict):
        raise ValueError("invalid experimental model")
    kind = p.get("kind")
    if kind == "mlp":
        layers = p["layers"]
        if not 1 <= len(layers) <= 5:
            raise ValueError("invalid layer count")
        width = 8
        for w, b in layers:
            size = len(b)
            if not 1 <= size <= 128:
                raise ValueError("invalid layer width")
            _array(w, (size, width))
            _array(b, (size,))
            width = size
        if width != 4:
            raise ValueError("invalid model output width")
    elif kind in ("boost", "ada", "forest"):
        trees = p["trees"]
        if not 1 <= len(trees) <= 256:
            raise ValueError("invalid tree count")
        if kind == "boost":
            _array(p["prior"], (4,))
            if not 0 < p["rate"] <= 1:
                raise ValueError("invalid boosting rate")
            for stage in trees:
                if len(stage) != 4:
                    raise ValueError("invalid gradient boosting stage")
                for t in stage:
                    _validate_tree(t, 1)
        else:
            if kind == "ada":
                w = _array(p["weights"], (len(trees),))
                if np.any(w < 0) or w.sum() <= 0:
                    raise ValueError("invalid boosting weights")
            for t in trees:
                _validate_tree(t, 4)
    elif kind == "vote" and not nested:
        if type(p["hard"]) is not bool or len(p["models"]) != 5:
            raise ValueError("invalid voting configuration")
        for model in p["models"]:
            validate_parameters(model, nested=True)
    else:
        raise ValueError("unsupported experimental model")
