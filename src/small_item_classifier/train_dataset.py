"""Train a profile-bound classifier from GUI-annotated images.

Usage:
 python -m training.train_dataset DATASET --engine forest --output out/forest
 python -m training.train_dataset DATASET --engine logistic --output out/logistic
 python -m training.train_dataset DATASET --engine cnn --output out/cnn
 python -m training.train_dataset DATASET --engine mobilenet --output out/mobile

Split is stratified by PHYSICAL OBJECT, not photograph. Held-out objects never
participate in CV or final fitting. Three or more non-overlapping CV folds are
run on the training objects. No scikit-learn/PyTorch dependency at Pi inference.
"""
import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
import random
import shutil

import cv2
import numpy as np

from small_item_classifier.classical_model import (
    FEATURES, GEOMETRY_FEATURES, FORMAT, _probabilities, image_features)
from small_item_classifier.color_profile import save_profile, validate_profile
from small_item_classifier.training_data import read_samples
from small_item_classifier.model_integrity import model_digest


def partition(records, folds=3, holdout=0.2, seed=42):
    """Return immutable group-disjoint train, test and CV index sets.

    Every physical object ID must refer to exactly one class. A minimum of
    folds+1 independently captured objects per class is required.
    """
    if type(folds) is not int or folds < 3:
        raise ValueError("cross-validation requires at least three folds")
    if not 0 < holdout < 0.5:
        raise ValueError("holdout fraction must be between zero and 0.5")
    objects = defaultdict(list)
    labels = {}
    for i, r in enumerate(records):
        oid = r["object_id"]
        if oid in labels and labels[oid] != r["class_id"]:
            raise ValueError(f"physical object ID {oid} assigned multiple classes")
        labels[oid] = r["class_id"]
        objects[oid].append(i)
    by_class = defaultdict(list)
    for oid, label in labels.items():
        by_class[label].append(oid)
    if len(by_class) < 2:
        raise ValueError("training needs at least two distinct classes")
    rng = random.Random(seed)
    test_groups, cv_groups = set(), [set() for _ in range(folds)]
    for label, group_ids in sorted(by_class.items()):
        if len(group_ids) < folds + 1:
            raise ValueError(
                f"class {label} needs at least {folds+1} distinct physical objects")
        group_ids.sort()
        rng.shuffle(group_ids)
        number = max(1, min(len(group_ids) - folds, round(len(group_ids) * holdout)))
        test_groups.update(group_ids[:number])
        for i, oid in enumerate(group_ids[number:]):
            cv_groups[i % folds].add(oid)
    training = set(objects) - test_groups
    train_idx = [i for oid in sorted(training) for i in objects[oid]]
    test_idx = [i for oid in sorted(test_groups) for i in objects[oid]]
    cv = []
    for group in cv_groups:
        val = [i for oid in sorted(group) for i in objects[oid]]
        train = [i for oid in sorted(training - group) for i in objects[oid]]
        if not train or not val:
            raise ValueError("empty CV fold")
        cv.append((train, val))
    return train_idx, test_idx, cv


def _load_image(root, row, region):
    file = root / row["image"]
    raw = cv2.imread(str(file), cv2.IMREAD_COLOR)
    if raw is None or raw.shape[1] != row["width"] or raw.shape[0] != row["height"]:
        raise ValueError(f"missing or dimension-changed image: {file}")
    x, y, w, h = region["bounds"]
    if x + w > raw.shape[1] or y + h > raw.shape[0]:
        raise ValueError("profile crop exceeds stored image")
    return cv2.cvtColor(raw[y:y+h, x:x+w], cv2.COLOR_BGR2RGB)


def evaluate(expected, predicted, class_ids):
    cm = [[0 for _ in class_ids] for _ in class_ids]
    index = {cid: i for i, cid in enumerate(class_ids)}
    for a, b in zip(expected, predicted):
        cm[index[int(a)]][index[int(b)]] += 1
    return {"accuracy": float(np.mean(np.asarray(expected) == np.asarray(predicted))),
            "count": len(expected), "confusion_matrix": cm}


def make_classical(engine, seed, trees):
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if engine == "logistic":
        return make_pipeline(StandardScaler(),
                             LogisticRegression(max_iter=2000, class_weight="balanced",
                                                random_state=seed))
    if engine == "tree":
        return DecisionTreeClassifier(max_depth=12, min_samples_leaf=2,
                                      class_weight="balanced", random_state=seed)
    return RandomForestClassifier(
        n_estimators=trees, max_depth=12, min_samples_leaf=2,
        class_weight="balanced_subsample", n_jobs=-1, random_state=seed)


def export_classical(estimator, engine, classes, feature_spec=FEATURES):
    if engine == "logistic":
        scaler, model = estimator.steps[0][1], estimator.steps[1][1]
        params = {
            "mean": scaler.mean_.tolist(),
            "scale": scaler.scale_.tolist(),
            "coef": model.coef_.tolist(),
            "intercept": model.intercept_.tolist(),
        }
    else:
        model = estimator
        params = {"trees": []}
        for fitted in ([model] if engine == "tree" else model.estimators_):
            tree = fitted.tree_
            params["trees"].append({
                "children_left": tree.children_left.tolist(),
                "children_right": tree.children_right.tolist(),
                "feature": tree.feature.tolist(),
                "threshold": tree.threshold.tolist(),
                "values": tree.value[:, 0, :].tolist(),
            })
    if model.classes_.tolist() != [c["id"] for c in classes]:
        raise ValueError("estimator class order does not match the profile")
    return {"format": FORMAT, "feature_spec": feature_spec,
            "algorithm": "logistic_regression" if engine == "logistic" else "random_forest",
            "classes": classes, "parameters": params}


def _neural_model(engine, count, pretrained, freeze_features=False):
    import torch
    from torch import nn

    if engine == "mobilenet":
        from torchvision.models import mobilenet_v3_small, MobileNet_V3_Small_Weights
        net = mobilenet_v3_small(
            weights=MobileNet_V3_Small_Weights.DEFAULT if pretrained else None)
        net.classifier[3] = nn.Linear(net.classifier[3].in_features, count)
        if freeze_features:
            net.features.requires_grad_(False)
    else:
        net = nn.Sequential(
            nn.Conv2d(3, 16, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(16, 32, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(32, 64, 3, padding=1), nn.ReLU(),
            nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(64, count))

    class Preprocessed(nn.Module):
        def __init__(self, network):
            super().__init__()
            self.network = network
            self.register_buffer("mean", torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1))
            self.register_buffer("std", torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1))

        def forward(self, x):
            return self.network((x - self.mean) / self.std)

    return Preprocessed(net)


def fit_neural(engine, images, labels, indices, seed, epochs, batch, lr, pretrained,
               augment=False, freeze_features=False):
    import torch
    from torch import nn

    torch.manual_seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = _neural_model(engine, int(labels.max()) + 1, pretrained, freeze_features).to(device)
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=lr)
    loss = nn.CrossEntropyLoss()
    for epoch in range(epochs):
        model.train()
        if freeze_features:
            model.network.features.eval()
        rng = np.random.default_rng(seed + epoch)
        order = np.array(indices)
        rng.shuffle(order)
        for start in range(0, len(order), batch):
            chunk = order[start:start+batch]
            x = torch.from_numpy(images[chunk]).to(device)
            if augment:
                # Opt-in: only for classes invariant to 90-degree rotations.
                x = torch.rot90(x, int(rng.integers(0, 4)), dims=(2, 3))
            y = torch.from_numpy(labels[chunk]).long().to(device)
            optimizer.zero_grad()
            loss(model(x), y).backward()
            optimizer.step()
    return model.cpu().eval()


def predict_neural(model, images, indices, class_ids):
    import torch
    predicted = []
    with torch.inference_mode():
        for i in indices:
            logits = model(torch.from_numpy(images[i:i+1]))
            predicted.append(class_ids[int(logits.argmax(1).item())])
    return predicted


def write_external_exports(output, root, records, profile, train_idx, test_idx, cv):
    """Portable COCO detection boxes + neutral multimodal fine-tuning JSONL.

    The JSONL is intentionally provider-neutral, not a claim that a specific
    LLM API accepts these paths directly. An external adapter may transform it.
    """
    image_rows, annotations = [], []
    training_lines, heldout_lines = [], []
    heldout_indices = set(test_idx)
    (output / "images").mkdir(exist_ok=True)
    for index, r in enumerate(records):
        source_image = root / r["image"]
        portable_path = "images/" + Path(r["image"]).name
        shutil.copy2(source_image, output / portable_path)
        if r["bbox_xywh"] is not None:
            image_rows.append({
                "id": index + 1, "file_name": portable_path,
                "width": r["width"], "height": r["height"],
            })
            annotations.append({
                "id": index + 1, "image_id": index + 1,
                "category_id": r["class_id"],
                "bbox": r["bbox_xywh"],
                "area": r["bbox_xywh"][2] * r["bbox_xywh"][3],
                "iscrowd": 0,
            })
        split = "holdout" if index in heldout_indices else "train"
        (heldout_lines if split == "holdout" else training_lines).append({
            "schema_version": 1, "split": split,
            "image": portable_path,
            "label": r["label"], "class_id": r["class_id"],
            "bbox_xywh": r["bbox_xywh"], "object_id": r["object_id"],
            "session_id": r["session_id"], "lighting": r["lighting"],
            "prompt": "Identify the single object. Respond with its exact class label.",
            "answer": r["label"],
        })
    (output / "coco.json").write_text(json.dumps({
        "images": image_rows, "annotations": annotations,
        "categories": [{"id": c["id"], "name": c["label"]}
                       for c in profile["colors"]],
    }, indent=2), encoding="utf-8")
    (output / "fine_tune.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in training_lines), encoding="utf-8")
    (output / "evaluation_holdout.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in heldout_lines), encoding="utf-8")
    (output / "splits.json").write_text(json.dumps({
        "train_sample_ids": [records[i]["sample_id"] for i in train_idx],
        "holdout_sample_ids": [records[i]["sample_id"] for i in test_idx],
        "folds": [{"train": [records[i]["sample_id"] for i in a],
                   "validation": [records[i]["sample_id"] for i in b]} for a,b in cv],
    }, indent=2), encoding="utf-8")


def train(args):
    output = Path(args.output).expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("training output must be a new or empty directory; preserve prior exports")
    root, profile, records = read_samples(args.dataset)
    profile = validate_profile(profile)
    if getattr(args, "crop", None):
        from .training_data import validate_bbox
        width, height = profile["region"]["reference_size"]
        bounds = [int(x.strip()) for x in args.crop.split(",")]
        bounds = validate_bbox(bounds, width, height)
        profile["region"] = {"shape": "rectangle", "bounds": bounds, "margin_px": 0,
                             "reference_size": [width, height]}
    region = profile["region"]
    if region["shape"] != "rectangle" or region.get("margin_px", 0):
        raise ValueError("model inference requires an unexpanded rectangular profile crop")
    train_idx, test_idx, cv = partition(records, args.cv_folds, args.holdout, args.seed)
    classes = sorted(({"id": c["id"], "label": c["label"]} for c in profile["colors"]),
                     key=lambda c: c["id"])
    class_ids = [row["id"] for row in classes]
    if sorted(set(r["class_id"] for r in records)) != sorted(class_ids):
        raise ValueError("all profile classes require labeled examples")
    labels = np.asarray([row["class_id"] for row in records])
    neural = args.engine in ("cnn", "mobilenet")
    feature_spec = getattr(args, "features", FEATURES)
    augment = getattr(args, "augment", False)
    freeze_features = getattr(args, "freeze_features", False)
    if freeze_features and (args.engine != "mobilenet" or not args.pretrained):
        raise ValueError("freezing features requires pretrained MobileNet")
    if neural:
        images = np.stack([
            cv2.resize(_load_image(root, row, region), (96, 96),
                       interpolation=cv2.INTER_AREA)
              .astype(np.float32).transpose(2, 0, 1) / 255.0 for row in records])
        targets = np.asarray([class_ids.index(int(v)) for v in labels])
    else:
        images = np.stack([image_features(_load_image(root, row, region), feature_spec)
                           for row in records])
    metrics = []
    for fold_no, (a, b) in enumerate(cv, start=1):
        if neural:
            model = fit_neural(args.engine, images, targets, a, args.seed + fold_no,
                               args.epochs, args.batch_size, args.lr, args.pretrained,
                               augment, freeze_features)
            pred = predict_neural(model, images, b, class_ids)
        else:
            model = make_classical(args.engine, args.seed + fold_no, args.trees)
            model.fit(images[a], labels[a])
            pred = model.predict(images[b]).tolist()
        metrics.append({"fold": fold_no, **evaluate(labels[b], pred, class_ids)})
    if neural:
        model = fit_neural(args.engine, images, targets, train_idx, args.seed,
                           args.epochs, args.batch_size, args.lr, args.pretrained,
                           augment, freeze_features)
        predicted = predict_neural(model, images, test_idx, class_ids)
    else:
        model = make_classical(args.engine, args.seed, args.trees)
        model.fit(images[train_idx], labels[train_idx])
        predicted = model.predict(images[test_idx]).tolist()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("training output directory is no longer empty")
    artifact = "model.onnx" if neural else "model.json"
    if neural:
        import torch
        torch.onnx.export(model, (torch.rand(1, 3, 96, 96),),
                          str(output / artifact), input_names=["rgb"],
                          output_names=["logits"], opset_version=17,
                          dynamo=False)
    else:
        payload = export_classical(model, args.engine, classes, feature_spec)
        (output / artifact).write_text(json.dumps(payload, separators=(",", ":")),
                                        encoding="utf-8")
        # Check that exported interpreter reproduces sklearn predictions.
        for row in images[test_idx]:
            index = int(np.argmax(_probabilities(payload["parameters"], row, payload["algorithm"])))
            if class_ids[index] != int(model.predict(row[None, :])[0]):
                raise AssertionError("JSON export prediction does not match scikit-learn")
    trained_profile = deepcopy(profile)
    trained_profile["colors"] = sorted(trained_profile["colors"], key=lambda c: c["id"])
    trained_profile["method"] = {
        "backend": "onnx" if neural else "classical",
        "model": artifact, "confidence_threshold": args.threshold,
        "model_sha256": model_digest(output / artifact),
    }
    save_profile(output / "profile.json", trained_profile)
    write_external_exports(output, root, records, profile, train_idx, test_idx, cv)
    from .model_evaluation import evaluate_export
    deployed = evaluate_export(output / "profile.json", root, records, test_idx)
    report = {
        "engine": args.engine,
        "model_sha256": trained_profile["method"]["model_sha256"],
        "settings": {"features": feature_spec if not neural else None,
                     "epochs": args.epochs, "batch_size": args.batch_size,
                     "trees": args.trees, "augment": augment,
                     "freeze_features": freeze_features, "threshold": args.threshold},
        "deployed_holdout": deployed, "class_ids_in_output_order": class_ids,
        "train_count": len(train_idx), "holdout_count": len(test_idx),
        "cv_folds": metrics,
        "cv_mean_accuracy": float(np.mean([m["accuracy"] for m in metrics])),
        "holdout": evaluate(labels[test_idx], predicted, class_ids),
        "seed": args.seed, "pretrained": args.pretrained if neural else None,
        "warning": "Inspect per-class confusion and verify on fresh physical objects before motor enable.",
    }
    (output / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", help="directory written by GUI Training collection tab")
    parser.add_argument("--output", required=True)
    parser.add_argument("--crop", help="inference/training crop x,y,width,height on the stored full image")
    parser.add_argument("--engine", choices=["logistic", "tree", "forest", "cnn", "mobilenet"],
                        default="forest")
    parser.add_argument("--cv-folds", type=int, default=3)
    parser.add_argument("--holdout", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threshold", type=float, default=0.7)
    parser.add_argument("--trees", type=int, default=40)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--lr", type=float, default=0.0003)
    parser.add_argument("--features", choices=[FEATURES, GEOMETRY_FEATURES], default=FEATURES)
    parser.add_argument("--augment", action="store_true", help="rotate neural training batches by 90-degree increments")
    parser.add_argument("--freeze-features", action="store_true", help="train only pretrained MobileNet classifier")
    parser.add_argument("--pretrained", action="store_true",
                        help="download pretrained MobileNetV3 weights; requires network")
    args = parser.parse_args(argv)
    if args.freeze_features and (args.engine != "mobilenet" or not args.pretrained):
        parser.error("--freeze-features requires --engine mobilenet --pretrained")
    if args.augment and args.engine not in ("cnn", "mobilenet"):
        parser.error("--augment is only supported by neural engines")
    if args.engine == "mobilenet" and not args.pretrained:
        print("WARNING: MobileNet randomly initialized; consider --pretrained on workstation.")
    if not 0 < args.threshold <= 1 or args.epochs < 1 or args.batch_size < 1 or args.trees < 1:
        parser.error("invalid threshold, epochs, batch size, or number of trees")
    train(args)


if __name__ == "__main__":
    main()
