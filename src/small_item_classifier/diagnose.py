"""Read-only commissioning diagnostics: JSON report, no motor or GPIO writes."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
from . import __version__
from .config import load_config
from .camera import USBCamera, usb_device, usb_options
from .runtime import make_classifier, synthetic_self_test


def collect(config: dict, port_override: str | None = None, probe_camera=False) -> dict:
    port = port_override or config["serial"]["port"]
    camera_node = Path("/dev/video0")
    gpio_node = Path("/dev/gpiochip0")
    report = {
        "schema": 1, "app_version": __version__,
        "backend": config["classifier"]["backend"],
        "serial": {"path": port, "exists": os.path.exists(port),
                   "read_write_access": os.access(port, os.R_OK | os.W_OK)},
        "gpio": {"chip": str(gpio_node), "exists": gpio_node.exists()},
        "camera": {"video0_exists": camera_node.exists(),
                   "picamera2_importable": importlib.util.find_spec("picamera2") is not None},
        "self_test": {"ok": False},
    }
    try:
        classifier = make_classifier(config["classifier"], search_roi=config["roi"])
        report["self_test"] = synthetic_self_test(classifier, config)
    except Exception as exc:
        report["self_test"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    settings = config["camera"]
    cam = report["camera"]
    cam["backend"] = settings.get("backend", "picamera2")
    if cam["backend"] == "usb":
        device = usb_device(settings["device"])
        path = f"/dev/video{device}" if isinstance(device, int) else device
        cam.update({"device": path, "exists": os.path.exists(path),
                    "read_write_access": os.access(path, os.R_OK | os.W_OK)})
        camera_ok = cam["read_write_access"]
        if probe_camera:
            capture = None
            try:
                capture = USBCamera(**usb_options(settings))
                cam["frame_shape"] = list(capture.capture().shape)
                cam["capture_ok"] = camera_ok = True
            except Exception as exc:
                cam["capture_ok"] = camera_ok = False
                cam["probe_error"] = f"{type(exc).__name__}: {exc}"[:200]
            finally:
                if capture is not None:
                    capture.close()
    else:
        camera_ok = cam["picamera2_importable"]
        if probe_camera:
            try:
                from picamera2 import Picamera2
                cam["detected_cameras"] = Picamera2.global_camera_info()
                camera_ok = bool(cam["detected_cameras"])
            except Exception as exc:
                cam["probe_error"] = f"{type(exc).__name__}: {exc}"[:200]
                camera_ok = False
    report["software_ok"] = bool(report["self_test"]["ok"])
    report["device_ready"] = (report["software_ok"] and report["serial"]["read_write_access"]
                              and camera_ok)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="/etc/small-item-classifier/config.yaml")
    parser.add_argument("--port")
    parser.add_argument("--probe-camera", action="store_true", help="USB: acquire one frame exclusively; CSI: enumerate sensors")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    config_path = args.config if Path(args.config).exists() else None
    report = collect(load_config(config_path), args.port, args.probe_camera)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        for name, component in report.items():
            print(f"{name}: {component}")
    # Nonzero when software smoke-test fails. Missing hardware is reported in fields
    # rather than failing the command, so this runs on development workstations.
    return 0 if report["software_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
