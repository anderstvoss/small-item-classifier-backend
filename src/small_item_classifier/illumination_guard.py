"""Opt-in camera-based illumination plausibility check on a fixed reference ROI."""
import math
import numpy as np


class IlluminationFault(RuntimeError):
    """The capture cannot be trusted under the calibrated illumination limits."""


def validate_illumination_guard(settings, width, height):
    if settings is None:
        return
    if not isinstance(settings, dict):
        raise ValueError("camera.illumination_guard must be null or a mapping")
    roi = settings.get("roi")
    if (not isinstance(roi, list) or len(roi) != 4 or
            any(type(v) is not int for v in roi)):
        raise ValueError("illumination_guard.roi must be [x,y,width,height]")
    x, y, w, h = roi
    if min(x, y) < 0 or min(w, h) <= 0 or x+w > width or y+h > height:
        raise ValueError("illumination_guard.roi must fit the configured camera")
    low, high = settings.get("min_luma"), settings.get("max_luma")
    if (any(type(v) not in (float, int) or not math.isfinite(v) for v in (low, high))
            or not 0 <= low < high <= 255):
        raise ValueError("illumination_guard requires 0 <= min_luma < max_luma <= 255")
    rgb = settings.get("calibrated_rgb")
    if (not isinstance(rgb, list) or len(rgb) != 3 or
            any(type(v) is not int or not 0 <= v <= 255 for v in rgb) or not any(rgb)):
        raise ValueError("illumination_guard.calibrated_rgb must be nonzero RGB")


def reference_luma(frame, settings):
    if (not isinstance(frame, np.ndarray) or frame.ndim != 3 or
            frame.shape[2] != 3 or frame.dtype != np.uint8):
        raise IlluminationFault("invalid reference frame")
    x, y, w, h = settings["roi"]
    if x+w > frame.shape[1] or y+h > frame.shape[0]:
        raise IlluminationFault("illumination reference ROI outside actual frame")
    r, g, b = frame[y:y+h, x:x+w].mean(axis=(0, 1))
    return float(0.2126*r + 0.7152*g + 0.0722*b)


def guarded_capture(camera, lights, settings, *, sleeper):
    """Check the actual sorting frame; retry once, then refuse to sort.

    This is a luma plausibility check, not a measurement of LED output.
    Replay/nonphysical runs are unaffected. The ROI must view a stationary
    target outside the object path, with fixed camera exposure/gain.
    """
    if settings is None or not lights.physical:
        return camera.capture()
    if (not lights.settings or not lights.settings["enabled"] or
            list(lights.settings["rgb"]) != settings["calibrated_rgb"]):
        raise IlluminationFault("lighting differs from calibrated RGB")
    frame = camera.capture()
    measured = reference_luma(frame, settings)
    if settings["min_luma"] <= measured <= settings["max_luma"]:
        return frame
    if not lights.refresh(force=True):
        raise IlluminationFault("SPI retransmission failed during illumination check")
    # Unlike healthy periodic refresh, this follows an optical anomaly.
    sleeper(lights.settings["settle_ms"] / 1000.0)
    frame = camera.capture()
    measured = reference_luma(frame, settings)
    if not settings["min_luma"] <= measured <= settings["max_luma"]:
        raise IlluminationFault(f"reference luma {measured:.1f} outside calibrated interval")
    return frame
