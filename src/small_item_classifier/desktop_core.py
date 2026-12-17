"""Host-side capture and inference utilities shared by the desktop test UI.

All frames crossing this boundary are uint8 RGB, as required by the Pi runtime.
No GPIO, UART or Tk dependencies are imported here; Picamera2 is lazy-loaded only for a Pi CSI source.
"""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import time
from urllib.parse import urlsplit

from .wsl_support import camera_failure_hint

import cv2
import numpy as np

from .runtime import classify_frame, make_classifier


def is_network_stream(value: str) -> bool:
    """Allow explicitly selected HTTP(S)/RTSP sources for WSL/live replay."""
    parsed = urlsplit(value)
    return parsed.scheme.lower() in ("http", "https", "rtsp") and bool(parsed.hostname)


@dataclass(frozen=True)
class SourceSpec:
    kind: str                    # webcam, video, image, snapshot, picamera
    value: str = "0"
    width: int = 640
    height: int = 480

    def __post_init__(self):
        if self.kind not in ("webcam", "video", "image", "snapshot", "picamera", "configured"):
            raise ValueError(f"unsupported source kind: {self.kind}")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("capture dimensions must be positive")
        if self.kind == "webcam":
            from .camera import usb_device
            usb_device(self.value)
        if self.kind not in ("webcam", "snapshot", "picamera", "configured") and not (self.kind == "video" and
                                             is_network_stream(self.value)):
            if not Path(self.value).is_file():
                raise FileNotFoundError(self.value)


class ImageSource:
    """Repeat a still image; manual and live tests use the same inference path."""

    def __init__(self, filename: str):
        raw = cv2.imread(filename, cv2.IMREAD_COLOR)
        if raw is None:
            raise ValueError(f"could not decode image: {filename}")
        self.frame = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)

    def read_rgb(self) -> np.ndarray | None:
        return self.frame.copy()

    def close(self):
        pass


class VideoSource:
    """OpenCV capture for a webcam or video file (BGR -> canonical RGB)."""

    def __init__(self, spec: SourceSpec):
        from .camera import usb_device
        device = usb_device(spec.value) if spec.kind == "webcam" else spec.value
        self.capture = cv2.VideoCapture(device)
        if not self.capture.isOpened():
            self.capture.release()
            if spec.kind == "webcam":
                hint = camera_failure_hint()
                raise OSError(f"could not open webcam index {spec.value}. {hint}".strip())
            if is_network_stream(spec.value):
                raise OSError("could not open network video stream; verify the address, "
                              "network access and OpenCV codec support")
            raise OSError(f"could not open video: {spec.value}")
        if spec.kind == "webcam":
            self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, spec.width)
            self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, spec.height)

    def read_rgb(self) -> np.ndarray | None:
        ok, frame = self.capture.read()
        if not ok or frame is None:
            return None
        return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    def close(self):
        self.capture.release()


class SnapshotSource:
    """Poll atomic snapshots of an existing camera service; never open hardware.

    Missing/stale files are transient, allowing GUI recovery after camera restart.
    """

    def __init__(self, filename: str, max_age_s: float = 3.0):
        self.path = Path(filename)
        self.max_age_s = max_age_s
        self.frame_revision = None
        self._last_rgb = None
        self.age_ms = None

    def read_rgb(self) -> np.ndarray | None:
        try:
            # Read the same inode whose age is checked, despite atomic replacement.
            with self.path.open("rb") as handle:
                import os
                stat = os.fstat(handle.fileno())
                self.age_ms = max(0.0, (time.time_ns() - stat.st_mtime_ns) / 1e6)
                if self.age_ms > self.max_age_s * 1000:
                    self.frame_revision = None
                    self._last_rgb = None
                    return None
                if self.frame_revision == stat.st_mtime_ns and self._last_rgb is not None:
                    return self._last_rgb
                raw = handle.read()
            frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                return None
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            self.frame_revision = stat.st_mtime_ns
            self._last_rgb = rgb
            return rgb
        except (OSError, cv2.error):
            self.frame_revision = None
            self._last_rgb = None
            return None

    def close(self):
        pass


class PiCameraSource:
    """Use the runtime's RGB CSI camera adapter without UART or lighting."""
    def __init__(self, options: dict):
        from .camera import PiCamera, csi_options
        self.camera = PiCamera(**csi_options(options))

    def read_rgb(self) -> np.ndarray | None:
        return self.camera.capture()

    def close(self):
        self.camera.close()


class ConfiguredCameraSource:
    """Same camera settings as the appliance, without UART or SPI."""
    def __init__(self, options):
        from .camera import configured_camera
        self.camera = configured_camera(options)

    def read_rgb(self):
        return self.camera.capture()

    def close(self):
        self.camera.close()


def open_source(spec: SourceSpec, camera_options: dict | None = None):
    if spec.kind == "configured":
        if camera_options is None:
            raise ValueError("configured source requires camera settings")
        return ConfiguredCameraSource(camera_options)
    if spec.kind == "picamera":
        return PiCameraSource(camera_options if camera_options is not None else
                              {"width": spec.width, "height": spec.height})
    if spec.kind == "image":
        return ImageSource(spec.value)
    if spec.kind == "snapshot":
        return SnapshotSource(spec.value)
    return VideoSource(spec)


class DesktopProcessor:
    """The *same* classifier factory and ROI dispatcher as the Pi UART runtime.

    Remote VLM deliberately cannot be selected for continuous desktop testing:
    opening a camera must never silently upload frames to a third party.
    """

    def __init__(self, config: dict):
        self.reconfigure(config)

    def reconfigure(self, config: dict):
        candidate = deepcopy(config)
        if candidate["classifier"]["backend"] == "remote_vlm":
            raise ValueError("remote_vlm disabled in desktop app; use the explicit headless CLI")
        if candidate["classifier"]["backend"] not in ("localized_hsv", "auto_object_hsv", "hsv", "onnx", "classical"):
            raise ValueError("unsupported desktop classification backend")
        roi = candidate.get("roi")
        if roi is not None and (len(roi) != 4 or any(int(v) != v for v in roi) or
                                min(roi[0], roi[1]) < 0 or min(roi[2], roi[3]) <= 0):
            raise ValueError("ROI must be null or [x, y, width, height] in positive pixels")
        classifier = make_classifier(candidate["classifier"], search_roi=roi)
        # Commit configuration only after the new backend was constructed.
        self.config = candidate
        self.classifier = classifier

    def classify(self, rgb: np.ndarray):
        return classify_frame(self.classifier, rgb, self.config)
