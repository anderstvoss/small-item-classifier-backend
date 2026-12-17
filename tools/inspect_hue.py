"""Visualize the sorter decision over a single image (no GUI required).

Run:
  python tools/inspect_hue.py photo.jpg --config configs/sprinkles.yaml \
      --output preview.jpg
All coordinates are full-frame pixel coordinates.
"""
import argparse
import json

import cv2

from small_item_classifier.config import load_config
from small_item_classifier.localized_hsv import LocalizedHSVClassifier


def inspect_file(filename, config, output=None):
    bgr = cv2.imread(str(filename))
    if bgr is None:
        raise FileNotFoundError(filename)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    c = config["classifier"]
    if c["backend"] != "localized_hsv":
        raise ValueError("inspection tool requires localized_hsv backend")
    result = LocalizedHSVClassifier(c, config["roi"]).classify(rgb)
    print(json.dumps({
        "label": result.label, "class_id": result.class_id,
        "score": result.score, "latency_ms": round(result.latency_ms, 3),
        "details": result.details,
    }))
    if output:
        annotated = bgr.copy()
        roi = config["roi"] or [0, 0, rgb.shape[1], rgb.shape[0]]
        x, y, w, h = map(int, roi)
        cv2.rectangle(annotated, (x, y), (x + w, y + h), (255, 190, 0), 1)
        box = result.details.get("bbox")
        if box:
            x, y, w, h = map(int, box)
            cv2.rectangle(annotated, (x, y), (x + w, y + h),
                          (0, 220, 0) if result.accepted else (0, 0, 220), 2)
        label = result.label if result.accepted else result.details.get("reason", "UNKNOWN")
        cv2.putText(annotated, label, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (0, 210, 0) if result.accepted else (0, 0, 220), 2)
        if not cv2.imwrite(str(output), annotated):
            raise OSError(f"could not write {output}")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("image")
    p.add_argument("--config", default="configs/sprinkles.yaml")
    p.add_argument("--output", help="save annotated image for Openbox/remote inspection")
    args = p.parse_args()
    inspect_file(args.image, load_config(args.config), args.output)


if __name__ == "__main__":
    main()
