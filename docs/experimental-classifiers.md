# Experimental sprinkle classifiers

Eight offline model families have been added as opt-in built-in profiles, each
with strict and generous foreground guards. Existing profile selection, camera/UART preservation, routing acknowledgement,
digest checks and replay gallery are unchanged. Trained presets stage the actual
capture lighting (RGB 2/2/2, 12 LEDs, 250 ms settling) when selected; HSV presets
preserve active lighting. No default or MCU protocol changes.

## Reproduce

From an editable checkout with training dependencies installed (PyTorch and
scikit-learn; the Pi does not need either for inference):

```bash
python -m pip install -e '.[dev,desktop,train-classical]'
# Install a CPU-compatible PyTorch wheel for the training host.
python -m tools.train_experimental /path/to/extracted-captures --output replay/trained
```

The training tool exports model JSON and strict/generous profiles, per-seed
cross-validation metrics, full-data fit metrics and geometry-gated replay metrics.
The training run used Python 3.13, PyTorch 2.10.0+cpu and scikit-learn 1.8.0.
Model JSON may differ in byte serialization when regenerated; each generated
profile contains the SHA-256 digest of its matching artifact.

To compare bundled models through the existing actual runtime gallery:

```bash
for method in mlp_tiny mlp_small mlp_medium mlp_large gradient_boosting adaboost voting_hard voting_soft; do
  for suffix in "" -generous; do
    preset="${method}${suffix}"
    python -m tools.replay_dataset /path/to/extracted-captures \
      --profile "configs/capture-replay/${preset}.json" \
      --labels configs/capture-replay/labels.json --output "replay/${preset}"
  done
done
```

## Feature and model choices

The new versioned foreground-hsv-v1 feature signature is eight values from the
same 230x250 ROI at (280,100) in the 640x480 frame. A fixed S>=50 and V>=190
pixel mask excludes the dark background. Features are mean cosine and sine
of circular hue, mean and standard deviation of S and V (normalized to 0–1),
hue concentration and mask area fraction. The separate foreground geometry
guard is unchanged and rejects class zero cases before color inference.
Both variants share identical weights and feature masks; only geometry guard
thresholds differ. The previous histogram and geometry feature versions remain
unchanged.

| Model | Architecture | Acceptance score |
|---|---|---:|
| MLP tiny | 8-4-4 (56 params) | .70 |
| MLP small | 8-8-4 (108 params) | .70 |
| MLP medium | 8-8-4-4 (128 params) | .70 |
| MLP large | 8-16-8-4 (316 params) | .70 |
| Gradient boosting | 12 stages, depth-1 trees, lr .25 | .70 |
| AdaBoost | 15 depth-2 weak learners, lr .5 | .60 |
| Hard voting | at least 4 of 5 members | .80 |
| Soft voting | mean of 5 score vectors | .70 |

MLPs use Leaky ReLU with slope .05 (ordinary ReLU was unstable on this small
dataset), weighted cross-entropy, full-batch AdamW, lr .025, weight decay .02,
300 epochs. All models are fixed training experiments, not hyperparameter
search winners. Voting members are independently fitted on the eight-feature
signature: logistic regression, 9-tree random forest, gradient boosting,
AdaBoost and the small MLP. They are not the older histogram-based artifacts.
AdaBoost scores are normalized weighted weak-learner votes, not sklearn's
probability transform. Soft voting scores are not calibrated probabilities.
Runtime uses NumPy/OpenCV only; no pickle, PyTorch, or sklearn.

## Observed results

Source: user-supplied 67-image archive (SHA-256
92a37d9a866df2ff6aaac2635208f98456d9099c3dd1ea8ac587b4ce5cf4c21d).
33 unique valid captures: 9 blue/purple, 12 pink/orange, 8 yellow, 4 green;
29 empty and 5 multiple. The training tool checks exact duplicates; none of
the 33 valid images were exact duplicates. Capture-sequence/specimen IDs were
not provided, so group leakage cannot be excluded.

Repeated stratified three-fold CV with seeds 17, 23, 42 (33 distinct valid
images, 99 predictions). Fixed thresholds; class 0 excluded from color training.

| Model | Correct (17/23/42) | Correct total | Rejects | Wrong route | Correct class 1/2/3/4, pooled |
|---|---|---:|---:|---:|---|
| MLP tiny | 33/33/33 | 99 | 0 | 0 | 27/36/24/12 |
| MLP small | 33/33/33 | 99 | 0 | 0 | 27/36/24/12 |
| MLP medium | 33/33/33 | 99 | 0 | 0 | 27/36/24/12 |
| MLP large | 33/33/33 | 99 | 0 | 0 | 27/36/24/12 |
| Gradient boosting | 33/30/33 | 96 | 3 | 0 | 26/36/22/12 |
| AdaBoost | 32/30/32 | 94 | 5 | 0 | 27/33/22/12 |
| Hard voting | 33/31/33 | 97 | 2 | 0 | 27/36/22/12 |
| Soft voting | 33/29/33 | 95 | 4 | 0 | 27/36/21/11 |

Final fitting seed 42 on all 33 valid images: each model accepted 33/33
correctly. Local replay of exported parameters with the existing foreground
guard logic: 67/67 correct, 0 incorrect nonzero, for all 16 variants. Both
guards rejected all 34 invalid captures and passed all 33 valid captures.
These are calibration data, not independent validation. The repeated folds
also cannot establish field accuracy; feature design and activation were
informed by these images. More captures are needed, especially green, and
new physical specimens, orientations and capture sessions should be held out.
The repo integration is covered by tests; hardware timing and independent
production validation remain outstanding.

Raw captures are not committed. Start with the small MLP in developer mode;
do not make an experimental profile the default.
