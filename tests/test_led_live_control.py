"""Driver and service lighting regressions based on November 23 Pi LED triage."""
from copy import deepcopy

import pytest

from small_item_classifier.config import load_config
from small_item_classifier.lighting import WS2812Ring
from small_item_classifier.lighting_control import (LightingController,
                                                    conservative_current_ma)


class FakeRing:
    def __init__(self, failures=None):
        self.writes = []
        self.closed = False
        self.failures = failures if failures is not None else []
    def set_rgb(self, rgb, *, force=False):
        if self.failures:
            raise self.failures.pop(0)
        self.writes.append((list(rgb), force))
    def close(self):
        self.closed = True


def test_service_lighting_only_commits_after_success_and_releases_on_off():
    created = []
    def factory(_):
        ring = FakeRing()
        created.append(ring)
        return ring
    clock = [100.0]
    lights = LightingController(factory, clock=lambda: clock[0])
    base = load_config()["lighting"]
    wanted = deepcopy(base)
    wanted.update({"enabled": True, "rgb": [16, 0, 4], "settle_ms": 250})
    state = lights.apply(wanted)
    assert state["spi_acknowledged"]
    assert state["settling_ms"] == 250
    assert state["estimated_max_current_ma"] == pytest.approx(12*20*20/255, abs=0.1)
    assert created[0].writes == [([16, 0, 4], False)]
    clock[0] = 100.4
    assert lights.status()["settling_ms"] == 0
    lights.apply(wanted, force=True)
    assert created[0].writes[-1] == ([16, 0, 4], True)
    lights.apply({**wanted, "enabled": False})
    assert created[0].closed
    assert not lights.status()["driver_open"]
    assert lights.status()["enabled"] is False


def test_first_ring_open_failure_does_not_leave_spi_owned():
    created = []
    def factory(_):
        r = FakeRing([OSError("test SPI xfer failure")] if not created else [])
        created.append(r)
        return r
    lights = LightingController(factory)
    setting = {**load_config()["lighting"], "enabled": True}
    with pytest.raises(OSError, match="SPI xfer"):
        lights.apply(setting)
    assert created[0].closed
    assert lights.settings is None
    assert not lights.status()["driver_open"]
    assert "SPI xfer" in lights.status()["error"]
    lights.apply(setting)
    assert len(created) == 2
    assert lights.status()["spi_acknowledged"]


def test_existing_ring_failure_attempts_restore_previous_setting():
    ring = FakeRing()
    lights = LightingController(lambda _: ring)
    base = {**load_config()["lighting"], "enabled": True, "rgb": [16, 0, 0]}
    lights.apply(base)
    ring.failures.append(OSError("LED transfer failed"))
    with pytest.raises(OSError):
        lights.apply({**base, "rgb": [0, 16, 0]})
    assert lights.settings == base
    assert ring.writes[-1] == ([16, 0, 0], True)
    assert "LED transfer failed" in lights.status()["error"]
    lights.apply({**base, "rgb": [0, 16, 0]})
    assert lights.status()["error"] == ""


def test_current_estimate_and_nonphysical_preview_cannot_claim_spi_ack():
    assert conservative_current_ma([255, 255, 255]) == pytest.approx(720)
    assert conservative_current_ma([16, 16, 16]) == pytest.approx(45.2, abs=0.1)
    lights = LightingController(lambda _: (_ for _ in ()).throw(RuntimeError("SPI should not open")),
                                physical=False)
    lights.apply({**load_config()["lighting"], "enabled": True})
    assert lights.status()["enabled"]
    assert not lights.status()["spi_acknowledged"]
    assert not lights.status()["driver_open"]


def test_driver_supports_force_write_and_closed_guard():
    class SPI:
        def __init__(self):
            self.writes = []
        def xfer2(self, packet):
            self.writes.append(packet)
        def close(self):
            pass
    spi = SPI()
    ring = WS2812Ring(spi=spi)
    ring.set_rgb([16, 0, 0])
    ring.set_rgb([16, 0, 0])
    assert len(spi.writes) == 1
    ring.set_rgb([16, 0, 0], force=True)
    assert len(spi.writes) == 2
    ring.close()
    with pytest.raises(RuntimeError, match="closed"):
        ring.set_rgb([16, 0, 0])


def test_ui_hsv_metadata_is_legal_profile_lighting():
    from small_item_classifier.operational_profile import export_profile, import_profile
    config = load_config()
    config["lighting"]["editor"] = {
        "hue_deg": 0, "saturation_pct": 100, "value_pct": 100,
        "brightness_pct": 20,
    }
    config["lighting"]["rgb"] = [51, 0, 0]
    doc = export_profile(config)
    parsed, _, _ = import_profile(doc, config)
    assert parsed["lighting"]["editor"]["brightness_pct"] == 20


def test_periodic_refresh_recovers_silent_power_loss_without_revision_or_settle_change():
    class PowerLossRing(FakeRing):
        output = None

        def set_rgb(self, rgb, *, force=False):
            super().set_rgb(rgb, force=force)
            self.output = list(rgb)

    ring = PowerLossRing()
    clock = [100.0]
    lights = LightingController(lambda _: ring, clock=lambda: clock[0])
    settings = {**load_config()["lighting"], "enabled": True,
                "rgb": [16, 4, 0], "settle_ms": 250}
    lights.apply(settings)
    stable_at, revision = lights.stable_at, lights.revision
    ring.output = None  # Ring power was lost; no SPI error is observable.
    clock[0] = 100.25
    assert not lights.refresh()
    assert ring.output is None
    clock[0] = 100.5
    assert lights.refresh()
    assert ring.output == settings["rgb"]
    assert ring.writes[-1] == (settings["rgb"], True)
    assert lights.revision == revision
    assert lights.stable_at == stable_at
    assert lights.status()["refresh_count"] == 1
    assert lights.status()["recovery_count"] == 0  # No detectable SPI error.
    lights.apply({**settings, "enabled": False})
    clock[0] += 1
    assert not lights.refresh(force=True)
    assert ring.closed


def test_refresh_retries_and_reopens_driver_then_waits_for_settle():
    created = []
    def factory(_):
        ring = FakeRing()
        created.append(ring)
        return ring

    clock = [100.0]
    lights = LightingController(factory, clock=lambda: clock[0])
    settings = {**load_config()["lighting"], "enabled": True,
                "rgb": [16, 4, 0], "settle_ms": 250}
    lights.apply(settings)
    revision = lights.revision
    created[0].failures.extend([OSError("first"), OSError("second")])
    clock[0] += 0.5
    assert not lights.refresh()
    assert not lights.status()["spi_acknowledged"]
    assert not created[0].closed
    clock[0] += 0.5
    assert not lights.refresh()
    assert created[0].closed
    assert not lights.status()["driver_open"]
    clock[0] += 0.5
    assert lights.refresh()
    assert len(created) == 2
    assert created[1].writes == [(settings["rgb"], True)]
    assert lights.status()["spi_acknowledged"]
    assert lights.status()["refresh_failures"] == 2
    assert lights.status()["recovery_count"] == 1
    assert lights.status()["settling_ms"] == 250
    assert lights.revision == revision
    assert lights.settings == settings


def test_nonphysical_refresh_never_opens_spi():
    def forbidden(_):
        pytest.fail("replay must not open SPI")

    lights = LightingController(forbidden, physical=False)
    lights.apply({**load_config()["lighting"], "enabled": True})
    assert not lights.refresh(force=True)
    assert lights.status()["refresh_count"] == 0


def test_forced_capture_refresh_bypasses_interval():
    ring = FakeRing()
    lights = LightingController(lambda _: ring, clock=lambda: 100.0)
    lights.apply({**load_config()["lighting"], "enabled": True})
    assert not lights.refresh()
    assert lights.refresh(force=True)
    assert ring.writes[-1][1] is True
