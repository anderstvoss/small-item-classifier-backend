"""Evaluate the actual exported classifier, including production rejection."""
import json
from pathlib import Path
import time

import cv2
import numpy as np

from .classical_model import ClassicalClassifier
from .color_profile import config_from_profile, load_profile
from .onnx_backend import ONNXClassifier


def evaluate_export(profile_path, root, records, indices):
    profile = load_profile(profile_path)
    settings = config_from_profile(profile)["classifier"]
    classifier = (ONNXClassifier if settings["backend"] == "onnx"
                  else ClassicalClassifier)(settings)
    x, y, w, h = profile["region"]["bounds"]
    correct = wrong = rejected = 0
    timings, rows = [], []
    for index in indices:
        record = records[index]
        raw = cv2.imread(str(Path(root) / record["image"]), cv2.IMREAD_COLOR)
        if raw is None or x + w > raw.shape[1] or y + h > raw.shape[0]:
            raise ValueError("invalid holdout image or crop")
        rgb = cv2.cvtColor(raw[y:y+h, x:x+w], cv2.COLOR_BGR2RGB)
        start = time.perf_counter()
        result = classifier.classify(rgb)
        timings.append((time.perf_counter() - start) * 1000)
        actual = int(record["class_id"])
        predicted = result.class_id
        correct += predicted == actual
        rejected += predicted == 0
        wrong += predicted != actual and predicted != 0
        rows.append({"actual": actual, "predicted": predicted})
    if not rows:
        raise ValueError("empty holdout")
    return {"count": len(rows), "correct": correct, "wrong": wrong,
            "rejected": rejected, "accuracy_with_rejection": correct / len(rows),
            "wrong_route_rate": wrong / len(rows), "reject_rate": rejected / len(rows),
            "latency_ms": {"p50": float(np.percentile(timings, 50)),
                           "p95": float(np.percentile(timings, 95)),
                           "max": max(timings)},
            "timing_scope": "exported classifier only; includes first inference; excludes camera and UART",
            "predictions": rows}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="full training export including holdout images")
    args = parser.parse_args(argv)
    records = [json.loads(line) for line in
               (args.export / "evaluation_holdout.jsonl").read_text().splitlines()]
    print(json.dumps(evaluate_export(args.export / "profile.json", args.export,
                                    records, range(len(records))), indent=2))


if __name__ == "__main__":
    main()
