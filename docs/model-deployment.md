# Offline model training and deployment

The operator GUI, `small-item-train` CLI, and `training/train_and_compare.ipynb` all use the same trainer. The Pi can collect data and train trees/logistic regression directly; for neural training use a workstation with the optional dependencies. The production Pi only needs NumPy/OpenCV and, for neural models, a compatible ARM64 ONNX Runtime wheel. Install that wheel via the existing offline software deployment process before importing a neural model.

## Collect and train

Keep motors disabled while capturing/validating. Use the production camera, illumination, resolution and crop. Assign physical object IDs, not photo IDs. Transfer the entire dataset to the workstation (including profile.json, samples.jsonl, annotations and images):

```sh
scp -r pi@10.77.0.2:/var/lib/small-item-classifier/datasets/injection ./dataset
python -m pip install -e '.[train-classical]'
small-item-train ./dataset --engine forest --features rgb-hsv-geometry-v2 --output ./out/forest
small-item-train ./dataset --engine tree --features rgb-hsv-geometry-v2 --output ./out/tree
# For neural training:
python -m pip install -e '.[train-neural]'
small-item-train ./dataset --engine cnn --epochs 12 --output ./out/cnn
small-item-train ./dataset --engine mobilenet --pretrained --freeze-features --output ./out/mobile
```

Use the same seed/folds and crop when comparing CV scores. Geometry features assume a uniform visible border/background and single item; compare against the legacy color histogram baseline. Rotation augmentation is opt-in for orientation-invariant classes. A single tree is stored using the existing one-tree forest JSON representation. Existing 58-feature models remain supported. The actual exported runtime is evaluated on held-out objects; metrics include accepted correct, wrong-route and reject counts and host inference latency. Confidence is not calibrated. Do not select a threshold or engine repeatedly on the holdout; reserve fresh objects for final bench acceptance.

## Transfer (no automatic activation)

Use a new, unique versioned folder; never overwrite an active model. The minimal deployment files are profile.json and model.json or model.onnx. Include metrics.json for provenance. Include the full export only when benchmarking held-out images.

```sh
cd out/forest
sha256sum profile.json model.json metrics.json > SHA256SUMS
ssh pi@10.77.0.2 'mkdir -p "$HOME/classifier-models/forest-v1"'
scp profile.json model.json metrics.json SHA256SUMS pi@10.77.0.2:classifier-models/forest-v1/
ssh pi@10.77.0.2 'cd "$HOME/classifier-models/forest-v1" && sha256sum -c SHA256SUMS'
```

Substitute model.onnx for model.json for neural engines. Make sure the classifier service user has read/traverse permissions on the model directory; if not, copy the verified version into a service-readable model directory using the appropriate ownership and permissions. Do not make the home directory world-readable just for deployment. The profile's model reference is relative; keep it adjacent to the model. Keep the previous version and saved production profile for rollback.

For a full on-Pi holdout benchmark, transfer the export directory (including images and evaluation_holdout.jsonl) and run with the active release's Python environment:

```sh
/opt/small-item-classifier/current/.venv/bin/python -m small_item_classifier.model_evaluation /path/to/full/export
```

Timing excludes capture, LED settle, UART and mechanics; measure complete UART transactions separately on hardware. This benchmark never opens camera, UART or motors. Confirm class IDs, routing, crop, camera settings and lighting against the live recipe. In the streaming operator GUI enter the verified absolute model path, use **Use model in staged profile**, review the class mapping and confidence, then **Apply profile** explicitly with motors disabled. Save the operational profile separately if desired. Apply is not persistence across reboot; use the existing service configuration/profile startup procedure. Roll back by staging and applying the previous known-good profile. Enable motors only after acceptance on fresh pieces and confirmation that reject code 0 is handled safely.

## Remaining engineering work

Evaluate calibrated rejection with empty/foreign objects, threshold sweeps on CV rather than holdout, early stopping with fold-local validation, configurable input resolution, INT8 calibration/export, streaming dataset loading, and automated versioned SSH deployment/rollback. None is required for basic CPU inference.
