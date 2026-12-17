"""Estimate hue centers from labeled image folders under fixed lighting."""
import argparse
from pathlib import Path
import cv2
import numpy as np
import yaml
from .config import load_config
from .vision import circular_hue, crop
from .localized_hsv import LocalizedHSVClassifier


def calibrate(root: str, config: dict):
    root_dir = Path(root)
    classes = []
    for class_id, label_dir in enumerate(sorted(p for p in root_dir.iterdir() if p.is_dir()), 1):
        hues = []
        for image_file in sorted(label_dir.iterdir()):
            bgr = cv2.imread(str(image_file))
            if bgr is None:
                continue
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            c = config["classifier"]
            if c["backend"] == "localized_hsv":
                # Calibrate only the detected item, not the entire search area.
                # A hue outside existing classes can still contribute to calibration:
                # the object's measured hue is in details even for UNKNOWN labels.
                result = LocalizedHSVClassifier(c, config["roi"]).classify(rgb)
                if "mean_hue" in result.details and result.details["candidate_count"] == 1:
                    hues.append(result.details["mean_hue"])
            else:
                hsv = cv2.cvtColor(crop(rgb, config["roi"]), cv2.COLOR_RGB2HSV)
                mask = (hsv[:, :, 1] >= c["min_saturation"]) & (hsv[:, :, 2] >= c["min_value"])
                if mask.sum() >= c["min_pixels"]:
                    hue, _ = circular_hue(hsv[:, :, 0][mask])
                    hues.append(hue)
        if not hues:
            raise ValueError(f"no usable foreground pixels for {label_dir.name}")
        # Each capture contributes equally, regardless of the object pixel area.
        mean, concentration = circular_hue(np.asarray(hues, dtype=np.float32))
        classes.append({"id": class_id, "label": label_dir.name,
                        "hue": round(mean, 2), "concentration": round(concentration, 3),
                        "image_count": len(hues)})
    return classes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", help="directory containing one folder per class")
    parser.add_argument("--config", help="camera/ROI HSV settings YAML")
    parser.add_argument("--output", default="color-calibration.yaml")
    args = parser.parse_args()
    classes = calibrate(args.dataset, load_config(args.config))
    # Exclude diagnostics from classifier configuration.
    mapping = [{"id": c["id"], "label": c["label"], "hue": c["hue"]} for c in classes]
    Path(args.output).write_text(yaml.safe_dump({"classifier": {"classes": mapping}},
                                                 sort_keys=False), encoding="utf-8")
    print(yaml.safe_dump(classes, sort_keys=False))


if __name__ == "__main__":
    main()
