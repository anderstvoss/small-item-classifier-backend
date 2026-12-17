import cv2
import numpy as np
import pytest
from pathlib import Path
from small_item_classifier import camera
from small_item_classifier.config import load_config
from small_item_classifier.desktop_core import SourceSpec, open_source


class FakeCapture:
    def __init__(self, device, api):
        self.device = device
        self.closed = False
        self.opened = True
        self.ok = True
        self.settings = []
        self.frame = np.full((4, 6, 3), (0, 0, 255), dtype=np.uint8)

    def isOpened(self):
        return self.opened

    def set(self, key, value):
        self.settings.append((key, value))
        return True

    def read(self):
        return self.ok, self.frame

    def release(self):
        self.closed = True


def test_usb_rgb_and_failure(monkeypatch):
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    path = "/dev/v4l/by-id/usb-camera-video-index0"
    cam = camera.USBCamera(device=path, width=6, height=4, fps=15, pixel_format="MJPG")
    assert cam.video.device == path
    assert (cv2.CAP_PROP_FPS, 15) in cam.video.settings
    assert cam.capture()[0, 0].tolist() == [255, 0, 0]
    cam.video.ok = False
    with pytest.raises(OSError, match="no frame"):
        cam.capture()
    cam.close()
    assert cam.video.closed


def test_failed_open_and_size(monkeypatch):
    fake = FakeCapture(0, 0)
    fake.opened = False
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: fake)
    with pytest.raises(OSError, match="Could not open"):
        camera.USBCamera()
    assert fake.closed
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    cam = camera.USBCamera()
    try:
        with pytest.raises(OSError, match="frame shape"):
            cam.capture()
    finally:
        cam.close()


def test_profile_and_legacy_default(tmp_path):
    assert load_config()["camera"]["backend"] == "picamera2"
    cfg = load_config(Path(__file__).resolve().parents[1] / "configs/sprinkles.yaml")
    assert cfg["camera"]["backend"] == "usb"
    assert cfg["camera"]["device"].endswith("video-index0")
    local = tmp_path / "config.yaml"
    for contents in ("camera: {backend: nope}", "camera: {backend: usb, device: -1}",
                     "camera: {backend: usb, device: 'http://test'}",
                     "camera: {backend: usb, exposure_us: 2000}"):
        local.write_text(contents)
        with pytest.raises(ValueError):
            load_config(local)


def test_gui_and_diagnostics(monkeypatch):
    from small_item_classifier import diagnose
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    cfg = load_config()
    cfg["camera"].update(backend="usb", device=0, width=6, height=4)
    source = open_source(SourceSpec("configured"), cfg["camera"])
    assert source.read_rgb()[0, 0].tolist() == [255, 0, 0]
    source.close()
    assert source.camera.video.closed
    # Use standard ROI for the synthetic diagnostic classifier self-test.
    cfg["camera"].update(width=6, height=4)
    report = diagnose.collect(cfg, port_override="/no-uart", probe_camera=True)
    assert report["camera"]["capture_ok"]
    assert report["camera"]["frame_shape"] == [4, 6, 3]
    assert not report["device_ready"]


def test_runtime_uses_configured_usb_camera(monkeypatch):
    import sys
    from types import SimpleNamespace
    from small_item_classifier import runtime

    events = []

    class StopTest(BaseException):
        pass

    class Camera:
        def __init__(self, **kwargs):
            events.append(kwargs)

        def capture(self):
            events.append("capture")
            return np.zeros((480, 640, 3), dtype=np.uint8)

        def close(self):
            events.append("close")

    class Serial:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def write(self, message):
            pass

        def read(self, *args, **kwargs):
            raise StopTest()

    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=Serial))
    monkeypatch.setattr(runtime, "USBCamera", Camera)
    monkeypatch.setattr(runtime, "PiCamera", lambda **kwargs: pytest.fail("CSI should not open"))
    monkeypatch.setattr(runtime, "notify_systemd", lambda message: None)
    cfg = load_config()
    cfg["camera"].update(backend="usb", device="/dev/v4l/by-id/usb-camera-video-index0")
    with pytest.raises(StopTest):
        runtime.run(cfg, image=None, once=False, port="/dev/null")
    assert events == [camera.usb_options(cfg["camera"]), "capture", "close"]
