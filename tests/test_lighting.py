"""Headless SPI LED protocol tests: no camera, serial or Pi required."""
import json
import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from small_item_classifier import runtime
from small_item_classifier.lighting import RESET_BYTES, SPI_HZ, WS2812Ring, encode_frame
from small_item_classifier.color_profile_dialog import parse_rgb


class FakeSPI:
    def __init__(self):
        self.transfers = []
        self.closed = False
        self.mode = None
        self.max_speed_hz = None

    def xfer2(self, payload):
        self.transfers.append(bytes(payload))

    def close(self):
        self.closed = True


def test_ws2812b_grb_order_and_12_pixel_chain():
    data = encode_frame([255, 0, 0])
    assert data[:RESET_BYTES] == bytes(RESET_BYTES)
    assert data[-RESET_BYTES:] == bytes(RESET_BYTES)
    assert len(data) == 2 * RESET_BYTES + 12 * 9
    # 0 -> 100 (0x924924) and 1 -> 110 (0xDB6DB6).
    assert data[RESET_BYTES:RESET_BYTES + 9] == bytes.fromhex("924924db6db6924924")
    assert data[RESET_BYTES:RESET_BYTES + 9] == data[RESET_BYTES + 9:RESET_BYTES + 18]
    assert RESET_BYTES * 8 / SPI_HZ >= 0.0003


def test_spi_ring_updates_only_on_color_change_and_clears_on_close():
    spi = FakeSPI()
    ring = WS2812Ring(spi=spi)
    ring.set_rgb([1, 2, 3])
    ring.set_rgb([1, 2, 3])
    assert len(spi.transfers) == 1
    assert spi.max_speed_hz == SPI_HZ
    assert spi.mode == 0
    ring.close()
    assert spi.closed
    assert len(spi.transfers) == 2
    assert spi.transfers[1] == encode_frame([0, 0, 0])


@pytest.mark.parametrize("text,expected", [
    ("255, 0, 128", [255, 0, 128]), ("0,0,0", [0, 0, 0]),
])
def test_rgb_text_parser(text, expected):
    assert parse_rgb(text) == expected


@pytest.mark.parametrize("text", ["", "0,0", "-1,0,0", "0,256,0", "1.5,2,3"])
def test_rgb_text_parser_rejects_invalid(text):
    with pytest.raises(ValueError):
        parse_rgb(text)


def test_runtime_lights_before_first_capture_then_switches_off(monkeypatch, tmp_path):
    events = []
    marker = tmp_path / 'classifier-ready.json'
    marker.write_text('stale')
    monkeypatch.setenv('SIC_READY_FILE', str(marker))
    monkeypatch.delenv('SIC_PREVIEW_FILE', raising=False)

    class Ring:
        def __init__(self, pixel_count):
            assert pixel_count == 12
            events.append("ring_open")

        def set_rgb(self, rgb):
            events.append(("rgb", tuple(rgb)))

        def close(self):
            events.append("ring_off")

    class Camera:
        def __init__(self, **kwargs):
            assert not marker.exists()
            events.append("camera_open")

        def capture(self):
            events.append("capture")
            return np.zeros((480, 640, 3), dtype=np.uint8)

        def close(self):
            events.append("camera_close")

    class StopTest(BaseException):
        pass

    class Serial:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def write(self, _):
            pass

        def read(self, *args, **kwargs):
            data = json.loads(marker.read_text())
            assert data["ready"] is True
            assert data["pid"] == os.getpid()
            assert data["boot_id"]
            raise StopTest()

    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=Serial))
    monkeypatch.setattr(runtime, "WS2812Ring", Ring)
    monkeypatch.setattr(runtime, "PiCamera", Camera)
    monkeypatch.setattr(runtime, "make_classifier", lambda *args, **kwargs: object())
    monkeypatch.setattr(runtime, "notify_systemd", lambda message: None)
    monkeypatch.setattr(runtime.time, "sleep", lambda seconds: events.append(("sleep", seconds)))
    from small_item_classifier.config import load_config
    config = load_config()
    config["lighting"].update({"enabled": True, "rgb": [2, 3, 4], "settle_ms": 250})
    with pytest.raises(StopTest):
        runtime.run(config, image=None, once=False, port="/dev/null")
    assert not marker.exists()
    assert events == ["ring_open", ("rgb", (2, 3, 4)), ("sleep", 0.25),
                      "camera_open", "capture", "camera_close", "ring_off"]
