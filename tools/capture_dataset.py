"""Collect labeled camera examples on the Pi for off-device training.

Stop the classifier service before running; CSI cameras cannot always be
opened by two processes simultaneously.
"""
import argparse
from pathlib import Path
import time
import cv2
from small_item_classifier.camera import PiCamera
from small_item_classifier.config import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--output", default="datasets")
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--interval", type=float, default=0.15)
    parser.add_argument("--config")
    args = parser.parse_args()
    if args.count <= 0 or args.interval < 0:
        parser.error("count must be positive and interval nonnegative")
    if not args.label.isalnum():
        parser.error("label may contain letters and numbers only")
    target = Path(args.output) / args.label
    target.mkdir(parents=True, exist_ok=True)
    camera = PiCamera(**load_config(args.config)["camera"])
    try:
        for i in range(args.count):
            rgb = camera.capture()
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            filename = target / f"{int(time.time_ns())}-{i:04d}.jpg"
            if not cv2.imwrite(str(filename), bgr):
                raise OSError(f"failed to write {filename}")
            time.sleep(args.interval)
    finally:
        camera.close()


if __name__ == "__main__":
    main()
