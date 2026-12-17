import sys
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from small_item_classifier import lighting
from small_item_classifier.led_test import cycle


def test_cycle_color_order_and_cleanup():
    events = []
    ring = SimpleNamespace(set_rgb=lambda rgb: events.append(rgb),
                           close=lambda: events.append("close"))
    cycle(ring, 64, 2, 1, sleep=lambda _: None)
    assert events == [(64,0,0), (0,64,0), (0,0,64), (64,64,64), (0,0,0), "close"]


def test_cycle_closes_on_interrupt():
    ring = SimpleNamespace(set_rgb=lambda rgb: None, close=lambda: closed.append(True))
    closed = []
    def interrupt(_):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        cycle(ring, 64, 2, None, sleep=interrupt)
    assert closed == [True]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux device lock")
def test_exclusive_ring_lock(tmp_path, monkeypatch):
    device = tmp_path / "spi"
    device.touch()
    class SPI:
        def open(self, *args):
            pass
        def close(self):
            pass
        def xfer2(self, payload):
            pass
    monkeypatch.setattr(lighting, "SPI_DEVICE", str(device))
    monkeypatch.setitem(sys.modules, "spidev", SimpleNamespace(SpiDev=SPI))
    first = lighting.WS2812Ring()
    try:
        with pytest.raises(RuntimeError, match="already owned"):
            lighting.WS2812Ring()
    finally:
        first.close()
    lighting.WS2812Ring().close()

@pytest.mark.parametrize("device,expected", [("ttyAMA0", 0), ("ttyS0", 1)])
def test_serial_alias_matches_device_tree(tmp_path, device, expected):
    base = tmp_path / "firmware/devicetree/base"
    aliases = base / "aliases"
    aliases.mkdir(parents=True)
    (aliases / "serial0").write_bytes(b"/soc/serial@7e201000\x00")
    for name, address in [("ttyAMA0", "7e201000"), ("ttyS0", "7e215040")]:
        node = base / "soc" / ("serial@" + address)
        node.mkdir(parents=True)
        dev = tmp_path / "class/tty" / name / "device"
        dev.mkdir(parents=True)
        (dev / "of_node").symlink_to(node)
    helper = Path(__file__).resolve().parents[1] / "image/rootfs-overlay/usr/local/libexec/sic-serial-alias"
    result = subprocess.run(["sh", str(helper), device, str(tmp_path)], capture_output=True)
    assert result.returncode == expected
    if expected == 0:
        assert result.stdout == b"serial0\n"
