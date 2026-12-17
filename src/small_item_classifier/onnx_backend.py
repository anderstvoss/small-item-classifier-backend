"""ONNX CPU classification adapter, using the same Result as HSV."""
from pathlib import Path
import time
import cv2
import numpy as np
from .types import Result
from .model_integrity import verify_model_digest


class ONNXClassifier:
    """Expected model: NCHW float RGB [0,1] input, one logit per class output.

    The model's training/export pipeline must match this preprocessing contract.
    """

    def __init__(self, config: dict):
        import onnxruntime as ort
        model = config.get("model")
        if not model or not Path(model).is_file():
            raise ValueError("classifier.model must point to an existing ONNX file")
        verify_model_digest(model, config.get("model_sha256"))
        self.session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        if len(inputs) != 1 or len(inputs[0].shape) != 4:
            raise ValueError("ONNX backend requires one NCHW image input")
        shape = inputs[0].shape
        if (inputs[0].type != "tensor(float)" or shape[1] != 3 or
                (isinstance(shape[0], int) and shape[0] != 1) or
                any(type(v) is not int or v <= 0 for v in shape[2:])):
            raise ValueError("ONNX input must accept one float32 RGB image with fixed H/W")
        self.input_name = inputs[0].name
        self.height, self.width = shape[2:]
        self.classes = config["classes"]
        outputs = self.session.get_outputs()
        if len(outputs) != 1:
            raise ValueError("ONNX classifier must provide exactly one logits output")
        dims = outputs[0].shape
        if (len(dims) not in (1, 2) or
                (len(dims) == 2 and isinstance(dims[0], int) and dims[0] != 1) or
                (isinstance(dims[-1], int) and dims[-1] != len(self.classes))):
            raise ValueError("ONNX model output shape differs from configured classes")
        self.threshold = float(config.get("threshold", 0.7))
        if not 0 < self.threshold <= 1:
            raise ValueError("confidence threshold must lie in (0,1]")

    def classify(self, rgb: np.ndarray) -> Result:
        start = time.perf_counter()
        resized = cv2.resize(rgb, (self.width, self.height), interpolation=cv2.INTER_AREA)
        tensor = resized.astype(np.float32).transpose(2, 0, 1)[None, :] / 255.0
        output = np.asarray(self.session.run(None, {self.input_name: tensor})[0]).reshape(-1)
        if output.size != len(self.classes):
            raise ValueError("model output count differs from configured classes")
        # A NaN confidence never compares less than a threshold. Reject
        # invalid model output before argmax can produce a sorting code.
        output = output.astype(np.float64)
        if not np.all(np.isfinite(output)):
            return Result(0, "UNKNOWN", 0.0, (time.perf_counter()-start)*1000,
                          {"reason": "nonfinite_model_output"})
        logits = output - output.max()
        p = np.exp(logits)
        p = p / p.sum()
        i = int(np.argmax(p))
        threshold = self.threshold
        confidence = float(p[i])
        if confidence < threshold:
            return Result(0, "UNKNOWN", confidence, (time.perf_counter()-start)*1000)
        return Result(self.classes[i]["id"], self.classes[i]["label"], confidence,
                      (time.perf_counter()-start)*1000)
