# Offline capture replay

No camera, Pi, serial device or lighting is opened. Use the profile import and
the same runtime classification function as the appliance. From the repository:

```bash
python -m pip install -e '.[dev,desktop]'
python -m tools.replay_dataset /path/to/extracted-captures --profile configs/capture-replay/localized_hsv.json --labels configs/capture-replay/labels.json --output replay/localized_hsv
xdg-open replay/localized_hsv/index.html
```

Substitute hsv or auto_object_hsv for the profile name. The gallery includes every
capture, predicted and expected class, score, timing, detection diagnostics,
original image, yellow ROI, green/red foreground guard boxes, cyan backend
object box when present. JSON and CSV retain per-frame details. Folder aliases
allow blue and purple to share ID 1, pink and orange ID 2, yellow ID 3, green ID
4, empty and multiple ID 0.

Profiles were calibrated on 67 640x480 captures (33 single objects, 29 empty,
5 multiple). No independent holdout was used for the geometry/hue thresholds.
The optional foreground_guard rejects absent, competing, oversize, undersize
or edge-clipped components before any backend returns a class. Its diagnostic
boxes are not instance segmentation; touching objects can have one merged box.
Without foreground_guard existing profiles retain prior behavior.
These presets specify the captured production illumination (RGB [2, 2, 2]);
USB device 0 is an offline placeholder. Replay does not open the lighting hardware.
Verify physical class routing, camera and lighting before deployment. No MCU
protocol change. Neural/remote models were not calibrated. Classical model
profiles and weights can be supplied externally; resolve model paths relative
to the profile. Never commit captured images by default.

## Built-in selectable profiles

The operator GUI has a **Built-in sorting profiles** selector. Choose a method
and strict or generous, then click **Stage preset**. This preserves active
camera and UART settings, stages the calibrated LED settings, and refuses a
different configured resolution.
Nothing is activated until **Apply Profile** is explicitly pressed and any
physical class-map change is acknowledged. Use developer mode first.

All ten presets and both model weights live in `configs/capture-replay/`;
the image build copies configs, offline updates archive them, and the wheel
also installs them under its prefix's share directory. No scikit-learn or
network access is required for classical inference. Model digests are checked
at construction; relative model paths resolve against the preset location.
Use Save As to export a staged preset, and keep the corresponding model
artifact available if moving/exporting a classical profile. On future
releases select the bundled preset again rather than relying on a saved
absolute path to a pruned release. Presets do not replace the machine's
startup profile.

Generous geometry: S>=50, V>=190, component area>=750, accepted area
2500–5900, side 45–100. Localized/auto HSV use concentration 0.90 and hue
tolerances 22/18/7/6. Global HSV retains S>=60 and V>=195 for mean hue,
but uses the generous geometry gate and concentration 0.90. Logistic
regression retains threshold 0.70; forest uses 0.60. The same learned
weights are reused, not retrained.

Reproduced backend logic and the model exports on the calibration data:
all ten gave 67/67 correct original-image outcomes. With a synthetic
5% reduction in all RGB channels, strict/generous correct counts were
67/67 for each HSV backend, 63/63 for logistic, 54/64 for forest. Errors
were rejections. Lowering logistic threshold to 0.60 caused a wrong
nonzero classification and was rejected. These are calibration/synthetic
sensitivity results, not independent validation or Pi timing. The actual
runtime gallery can be run with the following command for every preset.

```bash
for preset in hsv localized_hsv auto_object_hsv logistic forest; do
  for suffix in "" -generous; do
    python -m tools.replay_dataset /path/to/extracted-captures \
      --profile "configs/capture-replay/${preset}${suffix}.json" \
      --labels configs/capture-replay/labels.json \
      --output "replay/${preset}${suffix}"
  done
done
```

## Experimental model presets

Eight additional experimental models (16 strict/generous profiles) are available; see [training, validation and replay](experimental-classifiers.md). All 26 profiles specify the same calibrated production lighting.
