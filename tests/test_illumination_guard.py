import numpy as np
import pytest

from small_item_classifier.illumination_guard import (
    IlluminationFault, guarded_capture, reference_luma, validate_illumination_guard,
)

SETTINGS = {"roi": [0, 0, 2, 2], "min_luma": 60, "max_luma": 140,
            "calibrated_rgb": [100, 100, 100]}


class Camera:
    def __init__(self, values):
        self.values = iter(values)
        self.captures = 0

    def capture(self):
        self.captures += 1
        return np.full((4, 4, 3), next(self.values), dtype=np.uint8)


class Lights:
    physical = True

    def __init__(self, *, succeeds=True):
        self.settings = {"enabled": True, "rgb": [100, 100, 100], "settle_ms": 250}
        self.refreshes = 0
        self.succeeds = succeeds

    def refresh(self, *, force=False):
        assert force
        self.refreshes += 1
        return self.succeeds


def test_reference_is_local_and_rgb_weighted():
    frame = np.full((4, 4, 3), 255, dtype=np.uint8)
    frame[:2, :2] = [100, 0, 0]
    assert reference_luma(frame, SETTINGS) == pytest.approx(21.26)


def test_healthy_capture_uses_one_frame_and_no_delay():
    cam, lights, delays = Camera([100]), Lights(), []
    assert guarded_capture(cam, lights, SETTINGS, sleeper=delays.append).mean() == 100
    assert cam.captures == 1 and lights.refreshes == 0 and delays == []


def test_low_luma_resends_waits_and_returns_recovered_frame():
    cam, lights, delays = Camera([10, 100]), Lights(), []
    assert guarded_capture(cam, lights, SETTINGS, sleeper=delays.append).mean() == 100
    assert cam.captures == 2 and lights.refreshes == 1 and delays == [0.25]


@pytest.mark.parametrize("values", [[10, 10], [250, 250]])
def test_persistent_optical_fault_blocks_sorting(values):
    with pytest.raises(IlluminationFault, match="outside calibrated"):
        guarded_capture(Camera(values), Lights(), SETTINGS, sleeper=lambda _: None)


def test_failed_spi_or_wrong_profile_blocks_sorting():
    with pytest.raises(IlluminationFault, match="SPI"):
        guarded_capture(Camera([10]), Lights(succeeds=False), SETTINGS, sleeper=lambda _: None)
    lights = Lights()
    lights.settings["rgb"] = [1, 2, 3]
    with pytest.raises(IlluminationFault, match="calibrated RGB"):
        guarded_capture(Camera([]), lights, SETTINGS, sleeper=lambda _: None)


def test_disabled_and_replay_bypass_guard():
    lights = Lights()
    assert guarded_capture(Camera([0]), lights, None, sleeper=lambda _: None).mean() == 0
    lights.physical = False
    assert guarded_capture(Camera([0]), lights, SETTINGS, sleeper=lambda _: None).mean() == 0


def test_validation():
    validate_illumination_guard(SETTINGS, 4, 4)
    for invalid in ({"roi": [0, 0, 5, 5]}, {"min_luma": 200}, {"calibrated_rgb": [0, 0, 0]}):
        with pytest.raises(ValueError):
            validate_illumination_guard({**SETTINGS, **invalid}, 4, 4)
