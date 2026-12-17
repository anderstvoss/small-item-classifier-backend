"""WS2812B ring driven by Pi 4 SPI0 MOSI (GPIO10, physical pin 19).

SPI encodes each LED bit as three MOSI bits at 2.4 MHz:
0 -> 100 (0.417 us high); 1 -> 110 (0.833 us high).
All 12 pixels are sent in one transfer, with >300 us low latch periods.
Requires a suitably powered ring; a 3.3-to-5 V data level shifter is recommended.
No Raspberry Pi GPIO library or root privileges are required.
"""
from __future__ import annotations

SPI_DEVICE = '/dev/spidev0.0'
SPI_HZ = 2_400_000
RESET_BYTES = 96  # 320 us low, exceeding the WS2812B latch requirement


def _channel_bytes(value: int) -> bytes:
    encoded = 0
    for shift in range(7, -1, -1):
        encoded = (encoded << 3) | (0b110 if value & (1 << shift) else 0b100)
    return encoded.to_bytes(3, "big")


def encode_frame(rgb: list[int] | tuple[int, int, int], pixel_count: int = 12) -> bytes:
    """Create one SPI payload; WS2812B wire order is GRB (API order is RGB)."""
    from .config import validate_lighting
    validate_lighting({"enabled": True, "rgb": list(rgb),
                       "pixel_count": pixel_count, "settle_ms": 0})
    r, g, b = rgb
    pixel = _channel_bytes(g) + _channel_bytes(r) + _channel_bytes(b)
    reset = bytes(RESET_BYTES)
    return reset + pixel * pixel_count + reset


class WS2812Ring:
    """Owns SPI0 MOSI; cooperating processes use an exclusive Linux device lock."""

    def __init__(self, pixel_count: int = 12, spi=None):
        if type(pixel_count) is not int or pixel_count != 12:
            raise ValueError("this appliance expects a 12-pixel WS2812B ring")
        self._lock_fd = None
        self._closed = False
        try:
            if spi is None:
                import os
                import fcntl
                try:
                    import spidev
                except ImportError as exc:
                    raise RuntimeError("SPI lighting requires python3-spidev on the Pi") from exc
                # Lock the same device inode across the runtime, CLI and GUI.
                self._lock_fd = os.open(SPI_DEVICE, os.O_RDWR | os.O_CLOEXEC)
                try:
                    fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise RuntimeError("LED SPI is already owned; stop the classifier or other LED tool") from exc
                spi = spidev.SpiDev()
                spi.open(0, 0)
            self.spi = spi
            self.pixel_count = pixel_count
            self.current_rgb = None
            self.spi.mode = 0
            self.spi.max_speed_hz = SPI_HZ
        except BaseException:
            try:
                if spi is not None:
                    spi.close()
            finally:
                self._release_lock()
            raise

    def _release_lock(self):
        if self._lock_fd is not None:
            import os
            os.close(self._lock_fd)
            self._lock_fd = None

    def set_rgb(self, rgb: list[int] | tuple[int, int, int], *, force: bool = False):
        """Write on change, or retransmit an unchanged color after LED power recovery.

        Success acknowledges a completed SPI transfer, not optical readback.
        """
        if self._closed:
            raise RuntimeError("LED SPI ring is closed")
        payload = encode_frame(rgb, self.pixel_count)
        if force or tuple(rgb) != self.current_rgb:
            # A single write avoids inter-chunk pauses that would latch early.
            try:
                self.spi.xfer2(list(payload))
            except Exception:
                # Another request should be allowed to retry the same color.
                self.current_rgb = None
                raise
            self.current_rgb = tuple(rgb)

    def close(self):
        if self._closed:
            return
        try:
            self.set_rgb((0, 0, 0))
        finally:
            try:
                self.spi.close()
            finally:
                self._closed = True
                self._release_lock()
