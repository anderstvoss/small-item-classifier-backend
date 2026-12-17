"""Atomic service-owned lighting transitions and optical settling.

No GUI SPI access. The success state means the SPI call was acknowledged;
it does not claim to measure LED light output or supply voltage.
"""
from copy import deepcopy
import time
import logging

from .config import validate_lighting


def conservative_current_ma(rgb, pixels=12):
    """Upper-bound LED-channel estimate (20 mA at 255 per color channel)."""
    return round(pixels * 20.0 * sum(rgb) / 255.0, 1)


LOG = logging.getLogger(__name__)
REFRESH_INTERVAL_S = 0.5
REOPEN_AFTER_FAILURES = 2


class LightingController:
    def __init__(self, factory, *, physical=True, clock=None):
        self.factory = factory
        self.physical = physical
        self.clock = clock if clock is not None else time.monotonic
        self.ring = None
        self.settings = None
        self.stable_at = 0.0
        self.last_error = ""
        self.last_sent_at = None
        self.revision = 0
        self.next_refresh_at = 0.0
        self.refresh_count = 0
        self.refresh_failures = 0
        self.consecutive_failures = 0
        self.recovery_count = 0

    def apply(self, settings, *, force=False):
        """Commit settings only after an attempted SPI update succeeds.

        A failed first-open closes/releases the new ring, enabling a fresh
        retry. An existing-ring write failure retains the old configuration
        and attempts best-effort restoration. Never lose the original error.
        """
        validate_lighting(settings)
        desired = deepcopy(settings)
        previous = self.settings
        needs_write = previous is None or desired["enabled"] != previous["enabled"] or (
            desired["enabled"] and desired["rgb"] != previous["rgb"])
        created = None
        try:
            if self.physical:
                if desired["enabled"]:
                    target = self.ring
                    if target is None:
                        created = self.factory(desired["pixel_count"])
                        target = created
                    if created is not None:
                        needs_write = True
                    if force:
                        target.set_rgb(desired["rgb"], force=True)
                    else:
                        target.set_rgb(desired["rgb"])
                    if created is not None:
                        self.ring = created
                elif self.ring is not None:
                    target = self.ring
                    try:
                        target.close()
                    finally:
                        self.ring = None
            self.settings = desired
            if (needs_write or force) and desired["enabled"]:
                self.stable_at = self.clock() + desired["settle_ms"] / 1000.0
            elif not desired["enabled"]:
                self.stable_at = self.clock()
            self.revision += 1
            self.last_error = ""
            self.consecutive_failures = 0
            if self.physical and desired["enabled"] and (needs_write or force):
                self.last_sent_at = time.time()
                self.next_refresh_at = self.clock() + REFRESH_INTERVAL_S
            elif not desired["enabled"]:
                self.last_sent_at = None
            return self.status()
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:240]
            if created is not None:
                try:
                    created.close()
                except Exception:
                    pass
            elif self.ring is not None and previous and previous["enabled"]:
                try:
                    self.ring.set_rgb(previous["rgb"], force=True)
                except Exception:
                    # The logical configuration remains old; hardware state is
                    # now uncertain and the error is exposed to the operator.
                    pass
            raise

    def refresh(self, *, force=False):
        """Reassert the committed RGB without a GUI/configuration transition.

        Returns True on transmission, False when skipped or unsuccessful.
        SPI is write-only: success does not confirm physical illumination.
        All calls must run on the service owner thread.
        """
        if not self.physical or not self.settings or not self.settings["enabled"]:
            return False
        now = self.clock()
        if not force and now < self.next_refresh_at:
            return False
        self.next_refresh_at = now + REFRESH_INTERVAL_S
        recovering = bool(self.last_error or self.consecutive_failures or self.ring is None)
        try:
            if self.ring is None:
                self.ring = self.factory(self.settings["pixel_count"])
            self.ring.set_rgb(self.settings["rgb"], force=True)
        except Exception as exc:
            self.refresh_failures += 1
            self.consecutive_failures += 1
            self.last_error = f"{type(exc).__name__}: {exc}"[:240]
            if self.consecutive_failures <= REOPEN_AFTER_FAILURES:
                LOG.warning("LED refresh failed: %s", self.last_error)
            if self.ring is not None and self.consecutive_failures >= REOPEN_AFTER_FAILURES:
                target, self.ring = self.ring, None
                try:
                    target.close()
                except Exception:
                    LOG.warning("LED driver release failed", exc_info=True)
                LOG.warning("LED SPI driver released for retry")
            return False
        self.refresh_count += 1
        self.last_sent_at = time.time()
        self.next_refresh_at = self.clock() + REFRESH_INTERVAL_S
        self.last_error = ""
        self.consecutive_failures = 0
        if recovering:
            self.recovery_count += 1
            self.stable_at = self.clock() + self.settings["settle_ms"] / 1000.0
            LOG.info("LED SPI communication recovered")
        return True

    def wait_settled(self, *, sleeper=time.sleep):
        remaining = self.stable_at - self.clock()
        if remaining > 0:
            sleeper(remaining)

    def status(self):
        enabled = bool(self.settings and self.settings["enabled"])
        return {
            "configured": deepcopy(self.settings),
            "enabled": enabled,
            "driver_open": self.ring is not None,
            "spi_acknowledged": (enabled and self.ring is not None and not self.last_error),
            "rgb": deepcopy(self.settings["rgb"]) if self.settings else None,
            "estimated_max_current_ma": (
                conservative_current_ma(self.settings["rgb"],
                                        self.settings["pixel_count"])
                if enabled else 0.0),
            "settling_ms": max(0, round((self.stable_at-self.clock())*1000)),
            "last_spi_at": self.last_sent_at,
            "revision": self.revision,
            "refresh_count": self.refresh_count,
            "refresh_failures": self.refresh_failures,
            "consecutive_refresh_failures": self.consecutive_failures,
            "recovery_count": self.recovery_count,
            "error": self.last_error,
            "physical": self.physical,
        }

    def shutdown(self):
        target, self.ring = self.ring, None
        try:
            if target is not None:
                target.close()
        finally:
            self.settings = None
            self.stable_at = self.clock()
