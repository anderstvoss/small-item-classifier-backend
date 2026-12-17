"""Optional, color-independent single-object geometry guard for rectangular ROIs."""
import cv2
import numpy as np
from .vision import crop


def validate_guard(settings, roi):
    if not isinstance(settings, dict) or roi is None:
        raise ValueError('foreground_guard requires settings and a rectangular ROI')
    limits = {'min_saturation': (0, 255), 'min_value': (0, 255),
              'component_min_area': (1, roi[2]*roi[3]),
              'min_area': (1, roi[2]*roi[3]), 'max_area': (1, roi[2]*roi[3]),
              'min_side': (1, max(roi[2:])), 'max_side': (1, max(roi[2:])),
              'open_kernel': (1, 51), 'close_kernel': (1, 51)}
    for key, (lo, hi) in limits.items():
        v = settings.get(key)
        if type(v) is not int or not lo <= v <= hi:
            raise ValueError(f'invalid foreground_guard.{key}')
    if not settings['component_min_area'] <= settings['min_area'] <= settings['max_area']:
        raise ValueError('foreground_guard area bounds must be ordered')
    if settings['min_side'] > settings['max_side']:
        raise ValueError('foreground_guard side bounds must be ordered')
    if any(settings[k] % 2 == 0 for k in ('open_kernel', 'close_kernel')):
        raise ValueError('foreground_guard kernels must be odd')


def inspect_foreground(rgb, roi, settings):
    """Return (reason or None, diagnostic metadata); boxes use full-frame coordinates."""
    hsv = cv2.cvtColor(crop(rgb, roi), cv2.COLOR_RGB2HSV)
    mask = ((hsv[:, :, 1] >= settings['min_saturation']) &
            (hsv[:, :, 2] >= settings['min_value'])).astype(np.uint8)
    for key, operation in (('open_kernel', cv2.MORPH_OPEN), ('close_kernel', cv2.MORPH_CLOSE)):
        k = settings[key]
        if k > 1:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            mask = cv2.morphologyEx(mask, operation, kernel)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    components = [tuple(map(int, row)) for row in stats[1:]
                  if row[4] >= settings['component_min_area']]
    boxes = [[x+roi[0], y+roi[1], w, h] for x, y, w, h, _ in components]
    details = {'foreground_bboxes': boxes, 'foreground_areas': [c[4] for c in components],
               'foreground_candidate_count': len(components), 'search_roi': list(roi)}
    if not components:
        return 'no_valid_object', details
    if len(components) != 1:
        return 'multiple_objects', details
    x, y, w, h, area = components[0]
    if (not settings['min_area'] <= area <= settings['max_area'] or
            not all(settings['min_side'] <= side <= settings['max_side'] for side in (w, h)) or
            x == 0 or y == 0 or x+w == roi[2] or y+h == roi[3]):
        return 'invalid_object_geometry', details
    return None, details
