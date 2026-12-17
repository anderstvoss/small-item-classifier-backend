# Offline calibration, dataset quality, and latency benchmarks

A controlled optical setup is essential for a hue-based sorter. Lock camera
exposure/gain/white balance after physically calibrating the light ring; do not
alter auto white balance between training data and sorting.

## Dataset capture (Pi only)

Stop the classifier service before opening the camera in another process:

```bash
sudo systemctl stop small-item-classifier
/opt/classifier-venv/bin/python tools/guided_capture.py --labels red blue green yellow --per-class 40
sudo systemctl start small-item-classifier
```

The script asks for each color, captures fixed-exposure RGB images into
`datasets/<label>/`, and saves camera/ROI metadata. It deliberately does
not run motors or depend on their timing. A configuration file may set
manual Picamera2 `exposure_us`, `analogue_gain`, and `colour_gains`.

## Calibrate color centers and evaluate held-out captures

```bash
small-item-calibrate datasets --config configs/sprinkles.yaml --output colors.yaml
python tools/benchmark_dataset.py holdout-dataset --config configs/sprinkles.yaml \
  --report benchmark-report.json --previews misclassified
```

The benchmark outputs a JSON confusion matrix, per-class counts, strict
accuracy, UNKNOWN/reject rate, and p50/p95/p99 classification-only latency.
Failure preview images include bounding boxes when available. Use a
separate held-out set of object identities and capture sessions to avoid
optimistically biased results.

The runner `--min-accuracy 0.95` option exits nonzero for a dataset that
fails the chosen quality gate. It is a user-supplied target, not an
engineering requirement established by synthetic tests.

Latency excludes camera exposure/sampling, CSI transport, UART, MCU
scheduling, and mechanical actuation. Run on the real Pi to determine
actual throughput. Remote VLM backends are explicitly blocked by the
offline benchmark to prevent accidental bulk image uploads.

## Remaining physical unknowns

Specular highlights, paper color, exposure time, optical focus, lighting
geometry, camera angle, overlapping sprinkles, and feeder tolerance require
measurement. No off-device benchmark can validate those conditions.
