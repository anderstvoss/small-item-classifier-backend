"""Interactive camera data collection for hue calibration and model training."""
import argparse
import json
import time
from pathlib import Path

import cv2

from small_item_classifier.camera import PiCamera
from small_item_classifier.config import load_config


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default="configs/sprinkles.yaml")
    p.add_argument("--dataset", default="datasets")
    p.add_argument("--labels", nargs="+", required=True,
                   help="known colors to capture in sequence")
    p.add_argument("--per-class", type=int, default=40)
    p.add_argument("--interval", type=float, default=0.20)
    p.add_argument("--auto", action="store_true",
                   help="skip prompts; stage items externally at your own risk")
    args = p.parse_args()
    if args.per_class < 1 or args.interval < 0:
        p.error("per-class must be >=1, interval >=0")
    if any(not label.isalnum() for label in args.labels):
        p.error("labels must be alphanumeric to avoid unsafe paths")
    config = load_config(args.config)
    dataset = Path(args.dataset)
    camera = PiCamera(**config["camera"])
    try:
        for label in args.labels:
            directory = dataset / label
            directory.mkdir(parents=True, exist_ok=True)
            if not args.auto:
                input(f"Place one {label!r} item under stable lighting, then press Enter. ")
            for i in range(args.per_class):
                rgb = camera.capture()
                file = directory / f"{time.time_ns()}-{i:04d}.png"
                if not cv2.imwrite(str(file), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)):
                    raise OSError(f"Cannot write {file}")
                time.sleep(args.interval)
            print(f"Captured {args.per_class} {label} frames")
    finally:
        camera.close()
    (dataset / "capture-metadata.json").write_text(json.dumps({
        "camera": config["camera"], "roi": config["roi"],
        "labels": args.labels, "count_per_label": args.per_class,
        "note": "Keep object identities/batches distinct across train/test splits",
    }, indent=2), encoding="utf-8")
    print("Next: small-item-calibrate DATASET; python tools/benchmark_dataset.py DATASET")


if __name__ == "__main__":
    main()
