# Guided training: collect → annotate → validate → deploy

This workflow builds **production profile-bound** training datasets for the
Raspberry Pi 4 small-item sorter. It extends the Profiles and Lighting tabs;
it does not replace the diagnostic test bench or the existing hue classifier.

## 1. Configure the session

1. Launch `small-item-desktop --configured-camera` (or `--camera 0`).
   Shut down `small-item-classifier.service` first; camera, UART and SPI are
   single-owner hardware resources. Use the same exposure, geometry, and light
   as the production machine. For physical RGB lighting, launch with
   `--physical-lighting`, apply the intended profile and explicitly enable
   its LEDs before collecting.
2. In **Profiles**, import or create the recipe with the final class labels
   (IDs are the ESP32 output codes), ROI, bin mappings and thresholds. In
   **Lighting**, stage the RGB and settle delay; Apply in Profiles.
3. Open **Training data**. Choose a dataset folder, Start collection mode,
   and select the actual class. This disables the desktop continuous inference
   loop. Captured frames are always from an active *real* source.
4. Position the item and click **Capture / annotate current frame**. The
   captured image is frozen. An HSV-derived box may be suggested, but it is
   **not** trusted as ground truth until the operator reviews it. Drag a box
   around the physical object if the suggestion is missing or inaccurate.
   Verify class and **Save sample**. The untouched RGB PNG and separate
   rendered-annotation preview are written.
5. Take multiple images per orientation/position/light condition while
   retaining the same **Physical object ID**. Click **Next physical object**
   when a physically different piece of the same category is introduced.
   This is essential: images of the *same item* must not be placed in both
   training and evaluation sets.

The dataset directory is permanently associated with one profile fingerprint.
Changing classes, ROI, thresholds or RGB lighting requires a new directory.
Metadata stores the intended lighting settings, but does **not** attest that
the hardware LEDs were physically on or stable.

### ESP32-triggered capture in the desktop GUI

The **Pi UART test** tab supports the optional single-byte protocol. Stop the
headless Pi service; connect the UART in the GUI, then arm collection. The
ESP32 may send `P` to query readiness and `C` for each image. A `C` is
answered immediately with **ASCII '0' (UNKNOWN/reject)** and the GUI prompts the operator to select the real class, then press
**Capture after selecting class / annotate** while the object remains stationary.
The camera frame is captured after class selection and frozen for box markup. The GUI does not automatically
send the human-entered nonzero class to the MCU in this mode.

**Safety constraint:** An existing ESP32 state machine may physically move
the sorter on code 0. Train **only** with the motor outputs disabled in the
controller firmware (or physically disconnected) and with the operator manually
placing objects. This is **not** a motor-safe live sorting override. This
mode is supported for the *byte* GUI test peer; it is not a headless JSON
protocol annotation service. A human cannot satisfy a 1-second classification
timeout; returning 0 immediately deliberately separates MCU timing from
human annotation. Repeated C messages while a label is pending do not create duplicate images.

## 2. Train a classifier

Stop collection before training. The Training data tab offers **forest**,
**logistic**, **cnn** and **mobilenet**; configure at least three CV folds and
an export directory. Training runs in a subprocess; look for `training.log`
and `metrics.json` on completion.

To run from any installed classifier environment:

```bash
# Lightest option on Pi; only sklearn needed to TRAIN.
python -m pip install -e '.[train-classical]'
small-item-train /path/to/dataset --engine forest --cv-folds 3 --output out/forest
small-item-train /path/to/dataset --engine logistic --cv-folds 5 --output out/logistic

# Optional neural training; best done on another machine with GPU.
python -m pip install -e '.[train-neural]'
small-item-train /path/to/dataset --engine cnn --output out/cnn --epochs 12
small-item-train /path/to/dataset --engine mobilenet --pretrained \
  --output out/mobilenet --epochs 8
```

`mobilenet --pretrained` downloads torchvision weights; omit for offline
operation, but training randomly initialized MobileNet on a small dataset
usually underperforms transfer learning. The GUI can explicitly download pretrained MobileNet weights when the operator selects that option. `cnn` is a lightweight from-scratch 96×96 CNN and may train on Pi
if PyTorch is installed, although wall-clock time and memory use are hardware
dependent. Forest/logistic are recommended for lightweight on-device training
and inference; color/texture histogram features may not distinguish
shape-only categories.

### Evaluation and leakage prevention

- The split unit is `object_id` (a *physical item*, not a photograph). Every
  class requires at least **K+1 distinct objects** for K CV folds.
- A seeded stratified holdout of physical objects (20% default) is excluded
  from training and from every CV fold.
- K non-overlapping object-group validation folds (default K=3) are constructed
  within the remaining training objects. CV accuracy and confusion matrices
  are saved for each fold. The final model is fitted on all training objects,
  then evaluated exactly once on untouched holdout objects.
- `splits.json` records every sample membership. Validation score is not a
  guarantee of production accuracy, particularly with lighting/camera drift,
  hand selection, class imbalance or very few independent objects. Threshold
  scores from forest/logistic/CNN are not automatically calibrated
  probabilities. Evaluate false-reject/false-route rates on fresh pieces
  before enabling actuators.

**Important domain contract:** The classical/neural models operate on an
unexpanded **rectangular profile ROI**, not on each sample's annotation box.
This matches actual deployed inference. The sample's bounding box is
preserved for external object detection/segmentation and large-model
fine-tuning, but is not used to crop the train-time classifier input.
For polygon/ellipse ROIs, create a rectangular profile before training.
Keep input resolution, ROI placement, illumination and camera properties stable.

## 3. Model artifact and Pi inference

The export directory contains:

- `profile.json`: complete original classes, bin routes, ROI, lighting,
  method, threshold and a **relative** reference to `model.json` or
  `model.onnx`. Copy the *whole directory* to the deployment device.
- `model.json` for logistic regression/random forest: `sic-classical-v1`
  fixed-length `rgb-hsv-hist-v1` features and safe, inspectable parameters
  (scaler/coefficient/intercept or forest split/leaf arrays). Runtime requires
  only OpenCV and NumPy; no sklearn, pickle, or code deserialization.
- `model.onnx` for tiny CNN/MobileNet: RGB float NCHW input
  `[1,3,96,96]` scaled to [0,1] in the shared adapter, with image
  normalization **inside** the exported graph, and one logit per class
  in the defined class order. Runtime uses `onnxruntime` CPU.
- `metrics.json`, `training.log` (GUI runs), `splits.json`,
  `images/`, `coco.json`, training-only `fine_tune.jsonl` and
  separate `evaluation_holdout.jsonl`.

Deploy and test:

```bash
# Only for ONNX inference on Pi ARM64; install ARM64-compatible wheel.
python -m pip install 'onnxruntime>=1.17'
small-item-desktop --image example.png --profile out/forest/profile.json
small-item-classifier --config image/config/classifier.yaml \
  --profile /opt/sic/models/forest/profile.json
```

Model paths are resolved relative to the profile JSON location, regardless
of the shell's working directory. Class IDs/order and labels in the portable
JSON must match the profile exactly or activation fails. The normal
runtime still sends the **nonzero defined class ID** or reserved code 0 through
its active UART protocol; no new motor commands are introduced.

Before deployment, verify Pi wheel availability for the installed Python/ARM64
version and benchmark latency on a real camera. TensorFlow Lite is not a
required runtime: ONNX Runtime is the neutral neural execution format here.

## 4. Steering / fine-tuning larger models elsewhere

Each dataset has original `images/*.png`, per-image JSON in `annotations/`,
immutable `samples.jsonl` and a `profile.json` snapshot. The training
export additionally produces portable `coco.json`, `images/` and
`fine_tune.jsonl` (training objects only) and `evaluation_holdout.jsonl`
with split, label, bbox, class ID, physical-object ID,
session and lighting metadata. The JSONL uses a **provider-neutral**
`image` + `prompt` + `answer` structure; an external HuggingFace,
LLaVA, Qwen-VL or hosted fine-tuning adapter must map it to that model's
specific image, conversation, tokenizer, and loss interface.

COCO bounding boxes can train a separate detector if the sorter later needs
multiple-object localization. Human-labeled images are valuable for
off-device vision-language fine-tuning and distillation into a small ONNX
classifier, but a general LLM/VLM cannot simply be loaded into the Pi
`classical` or `onnx` backend without compatible, evaluated export.
Keep the holdout partition separate from all large-model fine-tuning.

## Regression testing

```bash
python -m pip install -e '.[dev,train-classical]'
python -m pytest -q tests/test_training_pipeline.py tests/test_color_profile.py
python -m ruff check src tests training --select E4,E7,E9,F
```

Hardware acceptance (real USB camera, UART port and motors-disabled ESP32
capture state), physical LED stability, real object diversity and ONNX wheel
import/inference on Pi still require bench testing.

## Unified trainer and offline transfer

The streaming operator GUI also supports the tree engine, optional geometry features, neural epochs and transfer-learning controls. For a standalone notebook, portable model transfer, and deployed holdout benchmark see [model deployment](model-deployment.md).
