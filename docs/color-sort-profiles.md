# Color sorting profiles (desktop GUI and Pi runtime)

The color sorting editor is for **one small, saturated, isolated object on a
contrasting background**. It is not an ONNX/VLM segmentation editor. It uses
the same `localized_hsv` implementation on the desktop and Pi.

## Draw over a real camera image

1. Launch `small-item-desktop --camera 0`, `--image photo.png`, or
   `--video video.mp4`. Wait until an actual frame appears.
2. Click **Color crop / bins / lighting…** under the preview. The editor takes a copy
   of the latest RGB frame. Click **Capture current frame** to refresh it.
   Without a current camera/image/video frame the editor can set a profile,
   but **Validate / Test** refuses to run. No synthetic image is substituted.
3. In **Crop & thresholds**, select rectangle, ellipse, or polygon.
   Drag on the reference image to draw a rectangle/ellipse. For polygons,
   choose **New polygon**, click vertices, double-click to finish, and
   right-click (or use **Undo polygon point**) to undo.
4. Adjust **Crop fuzz / expansion margin (px)**. This *dilates the drawn
   shape*, so a near-miss outside the original polygon or ellipse can still
   count. The dashed cyan outline shows the expanded effective mask; the
   yellow outline shows the original crop. Crop size and shape are in **image
   pixel coordinates**, not screen/window coordinates.
5. Tune minimum saturation/brightness, minimum/maximum object area, opening
   and closing kernels, hue concentration, center preference, dominance
   threshold, and global maximum hue distance. Click **Pick expected center**
   on the reference image to define the intended object placement (red crosshair).
   All fields validate before saving/applying.
6. In **Colors & bins**, add/edit colors, including OpenCV hue centers
   (0–179) and an optional class-specific hue tolerance. To sample hue from
   a visible object, select a color, click **Pick hue**, then click a pixel
   on the reference frame. A circular mean handles the red 0/179 wraparound.
7. Add/rename/remove logical bins, then select a color and choose its
   destination. **Bin 0 is the reserved reject bin**, and new/unmapped
   colors default to reject. Multiple colors may target the same bin.
8. In **Lighting**, set a uniform RGB color (R,G,B; each 0–255)
   for the Pi-controlled 12-pixel WS2812B camera ring. Enable lighting
   and choose a settling delay. The color swatch is a desktop preview;
   it does not illuminate the ring or change already captured images.
9. Click **Validate / Test current image**. This obtains the *latest*
   frame from the active source, applies the edited crop + HSV settings with
   `DesktopProcessor`, and reports class, score, inference time, bin and
   rejection reason. The green box marks the detected object; the yellow
   shape and cyan outline show the crop. If no current frame exists or if
   its resolution differs from the reference, the test fails explicitly.
10. **Apply to desktop** to make the editor's settings the active running
   classifier and enable bin routing previews and bin columns in CSV logs.
   **Save JSON…** saves the full color sorting profile independently of
   the Pi-specific YAML. **Load JSON…** restores one.

Profile loading/applying validates the whole profile. A failed edit does not
replace the working desktop classifier. Existing YAML settings remain
available; the JSON profile overrides HSV classes, thresholds and crop
geometry and, if specified, ring lighting. Serial port, camera exposure,
and other machine settings remain in YAML.

## Launch a saved profile

```bash
small-item-desktop --camera 0 --profile configs/color-sort.example.json
small-item-desktop --image sample.png --profile my-colors.json
small-item-classifier --config configs/sprinkles.yaml --profile my-colors.json
```

For Pi usage, **reference frame size must equal the actual captured frame**.
Profiles deliberately do not silently rescale crop shapes across camera
resolutions. If the source size changes, capture a new reference, redraw and
save the profile. Using a new reference does not create a new color
calibration automatically: check white balance/exposure separately.

The Pi emits the normal `class_id` over UART. When `--profile` is loaded, it
also includes `bin_id` on result messages and `routing_map_id` (a short
routing configuration fingerprint) on READY, HEARTBEAT, STATUS and RESULT.
This is metadata, **not motor actuation**: the MCU must explicitly support
these fields, match the expected profile fingerprint and validate bin IDs
before energizing motors. Existing MCU implementations that ignore optional
JSON fields continue using the class ID. UNKNOWN class 0 or unmapped classes
always resolve to the reject bin. Timeouts, sequence mismatches, stale boot
IDs and absent heartbeats must also fail safe.

## JSON structure

A profile stores the shape, pixel reference size, morphological crop margin,
HSV thresholds, class definitions and logical routing:

```json
{
  "schema_version": 1,
  "name": "Sprinkle prototype",
  "region": {
    "shape": "ellipse",
    "bounds": [160, 120, 300, 240],
    "margin_px": 8,
    "reference_size": [640, 480]
  },
  "thresholds": {
    "min_saturation": 55,
    "min_value": 45,
    "min_area": 16,
    "max_area_fraction": 0.1,
    "min_concentration": 0.72,
    "max_hue_distance": 14,
    "min_dominance_ratio": 1.6,
    "open_kernel": 1,
    "close_kernel": 3,
    "max_center_distance_fraction": 0.65,
    "distance_weight": 0.5,
    "expected_center": [0.5, 0.5]
  },
  "colors": [
    {"id": 1, "label": "red", "hue": 0, "hue_tolerance": 9},
    {"id": 2, "label": "green", "hue": 62, "hue_tolerance": 12}
  ],
  "bins": [
    {"id": 0, "name": "Reject"},
    {"id": 1, "name": "Bin 1"},
    {"id": 2, "name": "Bin 2"}
  ],
  "routes": {"1": 1, "2": 2},
  "reject_bin": 0,
  "lighting": {
    "enabled": true,
    "rgb": [255, 255, 255],
    "pixel_count": 12,
    "settle_ms": 250
  }
}
```

For polygon crops replace `bounds` with
`"points": [[x0,y0], [x1,y1], [x2,y2], ...]`; a polygon needs at least
three non-collinear vertices. Rectangle/ellipse bounds are
`[x, y, width, height]`. The margin is 0–128 pixels.

- `min_saturation` and `min_value` reject dim/unsaturated background.
- `min_area` is the smallest connected region in pixels.
- `max_area_fraction` is the maximum fraction of *eligible mask pixels*
  occupied by one component.
- `open_kernel`/`close_kernel` are positive odd kernel dimensions.
- `max_hue_distance` is a global default; an individual color's
  `hue_tolerance` overrides it.
- Hue tolerances and HSV quality scores are heuristic, **not calibrated
  probabilities**. Hue ranges can overlap; the closest hue center is selected
  and only then compared against its tolerance.
- Bin IDs are **logical destinations**, not motor pins or coordinates.
  Map each logical bin to your actual mechanism in the MCU firmware.

An optional `lighting` mapping stores the uniform ring RGB value.
Older version-1 sorting profiles without `lighting` remain valid, and
inherit the Pi YAML settings when loaded with `--profile`. The setup
dialog inserts the inherited lighting on load so the next **Save JSON…**
includes it. Changing illumination does not change the
`routing_map_id` fingerprint (which covers only class/bin routing).
The Pi applies lighting before camera startup, then turns it off on
software teardown. Desktop tests use the source image's existing
illumination and cannot re-light it. See [GPIO/SPI wiring](lighting.md).

## Verification

```bash
python -m pip install -e '.[dev,desktop]'
python -m pytest -q tests/test_color_profile.py tests/test_desktop_core.py tests/test_localized_hsv.py
python -m pytest -q
```

Headless tests cover region masks, margins, per-class hue tolerances, JSON
validation, unmapped/reject routes and reference-image dimension mismatch.
A GUI/window smoke test and physical calibration still require an available
display and real camera. For classification acceptance, capture held-out
images from the final optical geometry, compare predictions to hand-labeled
ground truth, and test both under- and over-detection before enabling motors.
