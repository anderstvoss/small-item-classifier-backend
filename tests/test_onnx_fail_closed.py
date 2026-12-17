"""Fail-closed neural outputs without requiring ONNX Runtime in the test environment."""
from types import SimpleNamespace

import numpy as np
import pytest

from small_item_classifier.onnx_backend import ONNXClassifier


@pytest.mark.parametrize("output", [[float("nan"), 1.0], [float("inf"), 1.0],
                                    [1.0, -float("inf")]])
def test_nonfinite_onnx_output_rejects(output):
    classifier = ONNXClassifier.__new__(ONNXClassifier)
    classifier.width = classifier.height = 8
    classifier.input_name = "image"
    classifier.classes = [{"id": 1, "label": "A"}, {"id": 2, "label": "B"}]
    classifier.threshold = 0.7
    classifier.session = SimpleNamespace(run=lambda *args: [np.asarray(output)])
    result = classifier.classify(np.zeros((8, 8, 3), dtype=np.uint8))
    assert result.class_id == 0
    assert result.score == 0
    assert result.details["reason"] == "nonfinite_model_output"


@pytest.mark.parametrize("shape,kind,output_shape", [
    ([1, 1, 8, 8], "tensor(float)", [1, 2]),
    ([1, 3, "height", 8], "tensor(float)", [1, 2]),
    ([1, 3, 8, 8], "tensor(uint8)", [1, 2]),
    ([1, 3, 8, 8], "tensor(float)", [1, 3]),
])
def test_onnx_invalid_io_metadata_refuses_activation(monkeypatch, tmp_path, shape, kind, output_shape):
    import sys
    model = tmp_path / "model.onnx"
    model.write_bytes(b"mock")
    session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="rgb", shape=shape, type=kind)],
        get_outputs=lambda: [SimpleNamespace(shape=output_shape)],
    )
    monkeypatch.setitem(sys.modules, "onnxruntime",
                        SimpleNamespace(InferenceSession=lambda *a, **k: session))
    with pytest.raises(ValueError):
        ONNXClassifier({"model": str(model), "classes": [{"id": 1}, {"id": 2}]})
