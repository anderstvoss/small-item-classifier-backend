"""Reproduce the experimental capture-replay models from labeled local images.

Training dependencies only: PyTorch and scikit-learn. Never write captured images
to the repository. Outputs use the same profile and digest format as replay.
"""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import sklearn
import torch
from torch import nn
from sklearn.ensemble import GradientBoostingClassifier, AdaBoostClassifier, RandomForestClassifier
from sklearn.tree import DecisionTreeClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold

from small_item_classifier.experimental_models import foreground_features, probabilities, validate_parameters
from small_item_classifier.foreground_guard import inspect_foreground

LABELS = dict(blue=0, purple=0, pink=1, orange=1, yellow=2, green=3, empty=-1, multiple=-1)
ARCHS = {"mlp_tiny": [4], "mlp_small": [8], "mlp_medium": [8, 4], "mlp_large": [16, 8]}
THRESH = {**dict.fromkeys(ARCHS, .7), "gradient_boosting": .7,
          "adaboost": .6, "voting_hard": .8, "voting_soft": .7}
NAMES = {"mlp_tiny": "Experimental MLP tiny", "mlp_small": "Experimental MLP small",
         "mlp_medium": "Experimental MLP medium", "mlp_large": "Experimental MLP large",
         "gradient_boosting": "Experimental gradient boosting", "adaboost": "Experimental AdaBoost",
         "voting_hard": "Experimental hard voting", "voting_soft": "Experimental soft voting"}
SEEDS = (17, 23, 42)
ROI = (280, 100, 230, 250)


def mlp(x, y, h, seed):
    torch.manual_seed(seed)
    layers = []
    for i, j in zip([8] + h, h + [4]):
        layers.extend([nn.Linear(i, j), nn.LeakyReLU(0.05)])
    model = nn.Sequential(*layers[:-1])
    opt = torch.optim.AdamW(model.parameters(), lr=.025, weight_decay=.02)
    xx = torch.tensor(x, dtype=torch.float32)
    yy = torch.tensor(y, dtype=torch.long)
    loss = nn.CrossEntropyLoss(
        weight=torch.tensor(len(y) / (4 * np.bincount(y, minlength=4)), dtype=torch.float32))
    for _ in range(300):
        opt.zero_grad()
        loss(model(xx), yy).backward()
        opt.step()
    return dict(kind="mlp", layers=[
        [a.weight.detach().tolist(), a.bias.detach().tolist()]
        for a in model if isinstance(a, nn.Linear)])


def export_tree(estimator, mode, i=0):
    t = estimator.tree_
    left, right = t.children_left[i], t.children_right[i]
    if left < 0:
        v = t.value[i].ravel()
        if mode == "ada":
            v = np.eye(4)[estimator.classes_[v.argmax()]]
        elif mode == "forest":
            a = np.zeros(4)
            a[estimator.classes_.astype(int)] = v / v.sum()
            v = a
        return v.tolist()
    return [int(t.feature[i]), float(t.threshold[i]),
            export_tree(estimator, mode, left), export_tree(estimator, mode, right)]


def fit(x, y, seed):
    models = {n: mlp(x, y, h, seed) for n, h in ARCHS.items()}
    g = GradientBoostingClassifier(n_estimators=12, max_depth=1, learning_rate=.25,
                                   random_state=seed).fit(x, y)
    models["gradient_boosting"] = dict(kind="boost", prior=np.log(g.init_.class_prior_).tolist(),
                                       rate=g.learning_rate,
                                       trees=[[export_tree(t, "boost") for t in stage]
                                              for stage in g.estimators_])
    a = AdaBoostClassifier(estimator=DecisionTreeClassifier(max_depth=2), n_estimators=15,
                           learning_rate=.5, random_state=seed).fit(x, y)
    models["adaboost"] = dict(kind="ada", weights=a.estimator_weights_[:len(a.estimators_)].tolist(),
                             trees=[export_tree(t, "ada") for t in a.estimators_])
    l = LogisticRegression(C=10, max_iter=500).fit(x, y)
    lp = dict(kind="mlp", layers=[[l.coef_.tolist(), l.intercept_.tolist()]])
    f = RandomForestClassifier(n_estimators=9, max_depth=3, random_state=seed).fit(x, y)
    fp = dict(kind="forest", trees=[export_tree(t, "forest") for t in f.estimators_])
    members = [lp, fp, models["gradient_boosting"], models["adaboost"], models["mlp_small"]]
    for name, hard in (("voting_hard", True), ("voting_soft", False)):
        models[name] = dict(kind="vote", hard=hard, models=members)
    return models


def rounded(p):
    if isinstance(p, float):
        return round(p, 7)
    if isinstance(p, list):
        return [rounded(v) for v in p]
    if isinstance(p, dict):
        return {k: rounded(v) for k, v in p.items()}
    return p


def metrics(y, p):
    return dict(correct=int(np.sum(y == p)), rejected=int(np.sum((p == -1) & (y != -1))),
                wrong=int(np.sum((p != -1) & (y != p))),
                per_class=[int(np.sum((y == c) & (p == c))) for c in (-1, 0, 1, 2, 3)])


def classify(models, x):
    out = {}
    for name, p in models.items():
        ps = np.array([probabilities(p, a) for a in x])
        out[name] = np.where(ps.max(axis=1) >= THRESH[name], ps.argmax(axis=1), -1)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--templates", type=Path, default=Path("configs/capture-replay"))
    args = parser.parse_args()
    torch.set_num_threads(1)
    rows = []
    seen = {}
    counts = Counter()
    for path in sorted(args.dataset.glob("*/*")):
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".bmp", ".webp"}:
            continue
        if path.parent.name not in LABELS:
            raise ValueError(f"unknown folder: {path.parent.name}")
        label = LABELS[path.parent.name]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in seen:
            if seen[digest] != label:
                raise ValueError("duplicate image with contradictory routing labels")
            continue
        seen[digest] = label
        bgr = cv2.imread(str(path))
        if bgr is None or bgr.shape != (480, 640, 3):
            raise ValueError(f"invalid image or geometry: {path}")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        rows.append((rgb, foreground_features(rgb[100:350, 280:510]), label))
        counts[path.parent.name] += 1
    valid = [(features, label) for _, features, label in rows if label >= 0]
    if not valid:
        raise ValueError("no valid training samples")
    x, y = map(np.array, zip(*valid))
    if np.bincount(y, minlength=4).min() < 3:
        raise ValueError("each valid route requires at least three unique samples for three-fold CV")
    report = dict(counts=dict(counts), seeds=SEEDS, cv=[], versions=dict(
        torch=str(torch.__version__), sklearn=sklearn.__version__, opencv=cv2.__version__,
        numpy=np.__version__), note="Image-level splits; no independent capture groups supplied.")
    for seed in SEEDS:
        pred = {n: np.full(len(y), -1) for n in THRESH}
        for tr, te in StratifiedKFold(3, shuffle=True, random_state=seed).split(x, y):
            for n, v in classify(rounded(fit(x[tr], y[tr], seed)), x[te]).items():
                pred[n][te] = v
        report["cv"].append(dict(seed=seed, models={n: metrics(y, p) for n, p in pred.items()}))
    models = rounded(fit(x, y, 42))
    report["fit"] = {n: metrics(y, p) for n, p in classify(models, x).items()}
    args.output.mkdir(parents=True, exist_ok=True)
    templates = {suffix: json.loads((args.templates / ("logistic" + suffix + ".json")).read_text())
                 for suffix in ("", "-generous")}
    classes = templates[""]["config"]["classifier"]["classes"]
    for name, parameters in models.items():
        validate_parameters(parameters)
        artifact = args.output / (name + "-model.json")
        model = dict(format="sic-classical-v1", feature_spec="foreground-hsv-v1",
                     algorithm="experimental", classes=classes, parameters=parameters)
        artifact.write_text(json.dumps(model, separators=(",", ":")) + "\n", encoding="utf-8")
        for suffix, template in templates.items():
            profile = deepcopy(template)
            profile["name"] = NAMES[name] + (" — generous" if suffix else " — strict")
            cfg = profile["config"]["classifier"]
            cfg.update(model=artifact.name, model_sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),
                       threshold=THRESH[name])
            (args.output / (name + suffix + ".json")).write_text(
                json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    report["replay"] = {}
    all_x = np.array([f for _, f, _ in rows])
    all_y = np.array([label for _, _, label in rows])
    predictions = classify(models, all_x)
    for suffix, template in templates.items():
        guard = template["config"]["foreground_guard"]
        mask = np.array([inspect_foreground(rgb, ROI, guard)[0] is None for rgb, _, _ in rows])
        report["replay"][suffix or "strict"] = {
            n: metrics(all_y, np.where(mask, p, -1)) for n, p in predictions.items()}
    (args.output / "experimental-training-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
