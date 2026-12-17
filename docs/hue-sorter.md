# Localized hue sorter: first hardware setup

## Intended object geometry

One colorful, isolated sprinkle lands within a **search window** of the image.
Its center need not repeat precisely. Its saturated pixels may occupy far less
than 1% of the image. Do not assume a fixed crop identifies the object.

Algorithm used by `classifier.backend: localized_hsv`:

1. Acquire the latest camera RGB image at the MCU's request.
2. Crop only to the configurable rectangular **search region** `roi`.
3. Threshold saturation and value; optionally apply opening/closing morphology.
4. Identify 8-connected components; reject blobs smaller/larger than configured
   `min_area` / `max_area_fraction` or too far from `expected_center`.
5. Rank components by area with a mild center-distance penalty.
6. Reject zero eligible components as `no_valid_object`. With
   `ordered_priority: true`, reject two or more eligible components as
   `multiple_objects`, regardless of dominance. Legacy nearest-hue profiles
   retain the `min_dominance_ratio` ambiguity check.
7. Analyze hue only from the selected component using a circular mean; reject
   low concentration/uncalibrated hues.
8. Return the class ID, score and full-image bounding box to the MCU over UART.

No eligible object, rejected multiple objects, and unmatched hue all return
`UNKNOWN` (class ID 0), encoded as ASCII `0` in byte UART mode. The separate
reason and candidate count remain in the classifier details; JSON result
messages also include the rejection reason. Object count refers to eligible
connected components, not necessarily distinct touching physical objects.

## Hardware setup

Use the **standard Camera Module 2** (with IR-cut filter) on the Raspberry Pi
4's standard 15-pin CSI camera ribbon connector. The **NoIR version** can
respond to stray infrared lighting and complicate visible-hue measurement.
No GPIO pins are consumed by CSI. Start with a matte white or neutral backdrop,
diffuse stable LED ring light, and a fixed-height sample stage.

Camera Module 2 focus is manually adjustable, not autofocus; check sharpness
at the actual working distance. A small sprinkle photographed over a large
field of view may otherwise occupy too few pixels to measure reliably.

Aim for >= 16 good saturated, connected item pixels at the selected capture
resolution as an absolute minimum, and preferably many more (50+).
These are engineering starting points, **not experimentally verified cutoffs**.
If the item is only 2-3 pixels wide at 640x480, increase camera resolution,
reduce field of view, or adjust optical magnification. Shrinking the software
ROI alone does not add optical resolution.

Picamera2 deliberately requests libcamera `BGR888` to receive a NumPy
`[R,G,B]` image. Despite its name, `RGB888` yields a NumPy `[B,G,R]` image;
a channel-order mistake swaps blue and red.

## Configuration

`configs/sprinkles.yaml` defaults to 640x480, a 400x320 search ROI and
the `localized_hsv` backend. Adjust:

| Key | Meaning |
|---|---|
| `roi: [x,y,w,h]` | Expected placement/search window in full-image pixels |
| `classifier.min_area` | Smallest connected saturated object to consider |
| `classifier.max_area_fraction` | Maximum area as fraction of **search ROI** |
| `classifier.expected_center` | Typical landing point, normalized within ROI |
| `classifier.max_center_distance_fraction` | Allowed distance divided by ROI diagonal |
| `classifier.min_dominance_ratio` | Ambiguity reject threshold, best/second |
| `classifier.open_kernel` | Odd pixel kernel to remove isolated noise (1=off) |
| `classifier.close_kernel` | Odd pixel kernel to reconnect minor gaps |
| `classifier.min_saturation` | Pixel saturation lower threshold (OpenCV 0..255) |
| `classifier.max_hue_distance` | Allowed class hue error on OpenCV 0..179 circle |

Class hue centers in the example YAML are **uncalibrated placeholders**.
Under real lighting, capture 20-50+ examples of each item and background, from
multiple locations in the search area. Reject cases with multiple objects.

Optional fixed camera exposure and white balance can be specified with
`camera.exposure_us`, `camera.analogue_gain` and
`camera.colour_gains: [red_gain, blue_gain]`. Calibrate first with automatic
controls, then lock gains and exposure for production.

## Inspect one image (desktop, SSH, or Openbox)

```bash
pip install -e '.[dev]'
python tools/inspect_hue.py sample.jpg --config configs/sprinkles.yaml \
  --output annotated.jpg
```

The command prints JSON including the reject reason, candidate count, hue,
pixel area, and `bbox`; it writes an annotated image with search window
and detected object. It does not require a display server.

Use `small-item-calibrate dataset --config configs/sprinkles.yaml --output
calibration.yaml` on folders `dataset/red/*.jpg`, `dataset/blue/*.jpg`, etc.
The localized calibration routine uses *only selected object pixels*;
`config/roi` must match the capture image resolution.

## Physical acceptance tests

- Sample many red, green, blue etc objects, over multiple feed positions.
- Verify color naming using camera-origin images, **not only** desktop JPEGs.
- Test plain background, one item, multiple items, and dirt/background noise.
- Measure p50/p95 sensor-to-UART latency under realistic system load.
- Validate that image capture and result deadline precede the motor action.
- Record a confusion matrix, false-accept and reject rates on independent
  batches and different exposure/lighting sessions.

The current HSV method is appropriate for colorful sprinkles on neutral
background, not white/brown items or multiple overlapping sprinkles; those
cases require alternative features or trained segmentation.
