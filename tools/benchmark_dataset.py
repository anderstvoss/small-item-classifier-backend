"""Reproducible labeled-image classification accuracy/reject/latency benchmark."""
import argparse
import json
import math
import statistics
import time
from collections import defaultdict
from pathlib import Path

import cv2
from small_item_classifier.config import load_config
from small_item_classifier.runtime import make_classifier, classify_frame
from small_item_classifier.operational_profile import import_profile, load_document

EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return round(float(ordered[max(0, math.ceil(len(ordered) * p) - 1)]), 4)


def evaluate(dataset_dir: Path, config: dict, preview_dir=None, max_images=None):
    backend = config["classifier"]["backend"]
    if backend == "remote_vlm":
        raise ValueError("remote VLM excluded from offline benchmarks to prevent bulk image upload")
    classifier = make_classifier(config["classifier"], search_roi=config["roi"])
    mapping = {str(c["label"]).lower(): c["id"] for c in config["classifier"]["classes"]}
    if "_reject" in mapping:
        raise ValueError("class label _reject is reserved for negative benchmark examples")
    mapping["_reject"] = 0
    confusion = defaultdict(lambda: defaultdict(int))
    per_class = defaultdict(lambda: {"n": 0, "correct": 0, "unknown": 0})
    latencies = []
    count = 0
    rejected = 0
    correct = 0
    wrong_routes = 0
    reasons = defaultdict(int)
    errors = []
    paths = sorted(p for p in dataset_dir.glob("*/*") if p.suffix.lower() in EXTENSIONS)
    if max_images is not None:
        paths = paths[:max_images]
    if not paths:
        raise ValueError(f"No labeled images found under {dataset_dir}/<class>/*")
    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
    for path in paths:
        label = path.parent.name.lower()
        if label not in mapping:
            raise ValueError(f"Unknown dataset class folder {label!r}; expected {sorted(mapping)}")
        bgr = cv2.imread(str(path))
        if bgr is None:
            raise ValueError(f"Could not decode image: {path}")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        t0 = time.perf_counter_ns()
        outcome = classify_frame(classifier, rgb, config)
        latencies.append((time.perf_counter_ns() - t0) / 1e6)
        predicted = str(outcome.label).lower() if outcome.class_id else "unknown"
        confusion[label][predicted] += 1
        row = per_class[label]
        row["n"] += 1
        row["correct"] += int(outcome.class_id == mapping[label])
        row["unknown"] += int(outcome.class_id == 0)
        rejected += int(outcome.class_id == 0)
        if outcome.class_id == 0:
            reasons[outcome.details.get("reason", "unspecified")] += 1
        wrong_routes += int(outcome.class_id != 0 and outcome.class_id != mapping[label])
        correct += int(outcome.class_id == mapping[label])
        count += 1
        if outcome.class_id != mapping[label]:
            errors.append({"source": str(path), "expected": label,
                           "predicted": predicted, "quality": outcome.score})
            if preview_dir is not None:
                marked = bgr.copy()
                x, y, w, h = outcome.details.get("bbox", [0, 0, 0, 0])
                if w > 0 and h > 0:
                    cv2.rectangle(marked, (x, y), (x+w, y+h), (0, 0, 0), 2)
                caption = f"expected={label}, predicted={predicted}"
                cv2.putText(marked, caption, (5, 22), cv2.FONT_HERSHEY_SIMPLEX,
                            0.5, (0, 0, 0), 2)
                cv2.imwrite(str(preview_dir / f"{count:05d}.jpg"), marked)
    return {
        "schema": 1, "backend": backend,
        "images": count,
        "accuracy": round(correct / count, 5),
        "reject_rate": round(rejected / count, 5),
        "wrong_route_rate": round(wrong_routes / count, 5),
        "rejection_reasons": dict(reasons),
        "p50_ms": percentile(latencies, .5),
        "p95_ms": percentile(latencies, .95),
        "p99_ms": percentile(latencies, .99),
        "per_class": dict(per_class),
        "confusion": {k: dict(v) for k, v in confusion.items()},
        "errors": errors[:100], "error_count": len(errors),
        "note": "Classification-only timing on host machine; excludes CSI capture, UART and actuation.",
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dataset", type=Path, help="dataset/<class>/*.jpg; _reject for negative samples")
    p.add_argument("--config", type=Path, default=Path("configs/sprinkles.yaml"))
    p.add_argument("--profile", type=Path, help="JSON/TOML sorting profile to replay")
    p.add_argument("--report", type=Path, default=Path("benchmark-report.json"))
    p.add_argument("--previews", type=Path, help="write annotated MISCLASSIFIED frames")
    p.add_argument("--max-images", type=int)
    p.add_argument("--min-accuracy", type=float)
    args = p.parse_args()
    config = load_config(args.config)
    if args.profile:
        config, _, _ = import_profile(load_document(args.profile), config)
    result = evaluate(args.dataset, config, args.previews, args.max_images)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Accuracy {100*result['accuracy']:.1f}%, rejected "
          f"{100*result['reject_rate']:.1f}%; p95 {result['p95_ms']} ms "
          f"({result['images']} labeled images)")
    return 1 if args.min_accuracy is not None and result["accuracy"] < args.min_accuracy else 0


if __name__ == "__main__":
    raise SystemExit(main())
