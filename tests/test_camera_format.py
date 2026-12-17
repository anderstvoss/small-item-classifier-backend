"""Picamera2 stream format naming is counterintuitive: BGR888 yields RGB pixels."""
import sys
import types
import numpy as np
from small_item_classifier.camera import PiCamera


class FakePicamera2:
    def __init__(self):
        self.settings = None
        self.started = False

    def create_video_configuration(self, **kwargs):
        self.settings = kwargs
        return kwargs

    def configure(self, configuration):
        self.settings = configuration

    def start(self):
        self.started = True

    def capture_array(self, name):
        assert name == "main"
        # The actual libcamera BGR888 capture would be in RGB numpy order.
        return np.array([[[255, 0, 0]]], dtype=np.uint8)

    def stop(self):
        self.started = False

    def close(self):
        pass


def test_picamera2_uses_rgb_numpy_pixel_format(monkeypatch):
    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=FakePicamera2))
    camera = PiCamera(width=640, height=480, fps=30, exposure_us=2000,
                      analogue_gain=1.0, colour_gains=(1.5, 1.4))
    try:
        assert camera.camera.settings["main"]["format"] == "BGR888"
        assert camera.camera.settings["controls"]["AeEnable"] is False
        assert camera.camera.settings["controls"]["AwbEnable"] is False
        assert camera.capture().tolist() == [[[255, 0, 0]]]
    finally:
        camera.close()
