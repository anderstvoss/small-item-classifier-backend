"""Camera interfaces. PiCamera2 is loaded only on the Raspberry Pi."""
from pathlib import Path
import re
import sys
import cv2


class PiCamera:
    def __init__(self, width=640, height=480, fps=30, exposure_us=None, analogue_gain=None, colour_gains=None):
        from picamera2 import Picamera2
        self.camera = Picamera2()
        try:
            self._start(width, height, fps, exposure_us, analogue_gain, colour_gains)
        except BaseException:
            self.camera.close()
            raise

    def _start(self, width, height, fps, exposure_us, analogue_gain, colour_gains):
        controls = {"FrameRate": fps}
        if exposure_us is not None:
            controls.update({"AeEnable": False, "ExposureTime": int(exposure_us)})
        if analogue_gain is not None:
            controls.update({"AeEnable": False, "AnalogueGain": float(analogue_gain)})
        if colour_gains is not None:
            if len(colour_gains) != 2:
                raise ValueError("colour_gains must be [red_gain, blue_gain]")
            controls.update({"AwbEnable": False, "ColourGains": tuple(map(float, colour_gains))})
        cfg = self.camera.create_video_configuration(
            main={"size": (width, height), "format": "BGR888"},
            controls=controls,
            buffer_count=3,
            queue=False,
        )
        self.camera.configure(cfg)
        self.camera.start()

    def capture(self):
        # Picamera2 libcamera BGR888 produces [R,G,B] numpy arrays.\n        # Its RGB888 format counterintuitively produces [B,G,R].
        return self.camera.capture_array("main")

    def close(self):
        try:
            self.camera.stop()
        finally:
            self.camera.close()


def usb_device(value):
    """Only local device indexes and Linux V4L2 device paths are allowed."""
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str):
        if value.isdecimal():
            return int(value)
        if re.fullmatch(r"/dev/video[0-9]+|/dev/v4l/by-(?:id|path)/[^/]+", value):
            if Path(value).name not in (".", ".."):
                return value
    raise ValueError("USB camera device must be a nonnegative numeric index or V4L2 path")


def csi_options(settings):
    return {k: v for k, v in settings.items() if k not in ("backend", "device", "pixel_format")}


def usb_options(settings):
    return {k: settings[k] for k in ("device", "width", "height", "fps", "pixel_format") if k in settings}


class USBCamera:
    """Capture local UVC frames, normalize BGR to RGB, fail closed on lost frames."""
    def __init__(self, device=0, width=640, height=480, fps=30, pixel_format=None):
        self.device = usb_device(device)
        self.width, self.height = width, height
        api = cv2.CAP_V4L2 if sys.platform.startswith("linux") else cv2.CAP_ANY
        self.video = cv2.VideoCapture(self.device, api)
        try:
            if not self.video.isOpened():
                raise OSError(f"Could not open USB camera {self.device}")
            if pixel_format is not None:
                self.video.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*pixel_format))
            self.video.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.video.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            self.video.set(cv2.CAP_PROP_FPS, fps)
            self.video.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # advisory only
        except BaseException:
            self.video.release()
            raise

    def capture(self):
        ok, bgr = self.video.read()
        if not ok or bgr is None:
            raise OSError(f"USB camera {self.device} returned no frame")
        if bgr.shape != (self.height, self.width, 3):
            raise OSError(f"USB frame shape {bgr.shape} differs from requested {self.width}x{self.height} BGR")
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    def close(self):
        self.video.release()


def configured_camera(settings):
    if settings.get("backend", "picamera2") == "usb":
        return USBCamera(**usb_options(settings))
    return PiCamera(**csi_options(settings))


class ReplayCamera:
    """Single-image source for development and protocol integration tests."""
    def __init__(self, filename: str):
        bgr = cv2.imread(str(Path(filename)))
        if bgr is None:
            raise FileNotFoundError(filename)
        self.rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    def capture(self):
        return self.rgb.copy()

    def close(self):
        pass


class FollowImageCamera:
    """Reload a simulated frame only after atomic replacement."""
    def __init__(self, filename):
        self.path = Path(filename)
        self.revision = None
        self.rgb = None

    def capture(self):
        import os
        import numpy as np
        with self.path.open("rb") as handle:
            stat = os.fstat(handle.fileno())
            revision = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if revision != self.revision:
                bgr = cv2.imdecode(np.frombuffer(handle.read(), np.uint8), cv2.IMREAD_COLOR)
                if bgr is None:
                    raise OSError("simulated camera image could not be decoded")
                self.rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                self.revision = revision
        return self.rgb.copy()

    def close(self):
        pass
