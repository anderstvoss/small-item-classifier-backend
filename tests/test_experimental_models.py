"""Exercise bundled experimental weights and actual classical inference."""
import hashlib
import json

import numpy as np
import pytest

from small_item_classifier.builtin_profiles import builtin_directory
from small_item_classifier.classical_model import ClassicalClassifier, image_features
from small_item_classifier.experimental_models import probabilities, validate_parameters

MODELS = ("mlp_tiny", "mlp_small", "mlp_medium", "mlp_large",
          "gradient_boosting", "adaboost", "voting_hard", "voting_soft")


@pytest.mark.parametrize("name", MODELS)
def test_experimental_model(name):
    root = builtin_directory()
    model = root / (name + "-model.json")
    data = json.loads(model.read_text())
    validate_parameters(data["parameters"])
    for suffix in ("", "-generous"):
        profile = json.loads((root / (name + suffix + ".json")).read_text())
        cfg = profile["config"]["classifier"]
        assert cfg["model_sha256"] == hashlib.sha256(model.read_bytes()).hexdigest()
        cfg["model"] = str(model)
        classifier = ClassicalClassifier(cfg)
        # A saturated green object on a dark background: exercise the real crop backend.
        rgb = np.full((250, 230, 3), 100, dtype=np.uint8)
        rgb[90:155, 80:145] = (160, 250, 100)
        features = image_features(rgb, data["feature_spec"])
        p = probabilities(data["parameters"], features)
        assert p.shape == (4,)
        assert np.isfinite(p).all()
        assert np.all(p >= 0)
        assert np.isclose(p.sum(), 1)
        result = classifier.classify(rgb)
        assert result.class_id in (0, 1, 2, 3, 4)


def test_hue_wrap():
    rgb = np.array([[[255, 0, 5], [255, 5, 0]],
                    [[255, 0, 5], [255, 5, 0]]], dtype=np.uint8)
    f = image_features(rgb, "foreground-hsv-v1")
    assert f[0] > 0.99
    assert abs(f[1]) < 0.1
    assert f[6] > 0.99


def test_invalid_model_rejected():
    with pytest.raises(ValueError):
        validate_parameters({"kind": "mlp", "layers": [([[1]], [0])]})
