"""Train MobileNetV3-Small off-device; export compatible ONNX classifier.

Install: pip install '.[train]'  (from repository root).
Input: image folder per class (ImageFolder layout).
"""
import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
import torch
from torch import nn
from torch.utils.data import DataLoader, Subset
from torchvision import datasets, models, transforms
import yaml

SIZE = 224


class ModelWithNormalization(nn.Module):
    """Include ImageNet normalization in ONNX so Pi accepts RGB float [0,1]."""
    def __init__(self, network):
        super().__init__()
        self.network = network
        self.register_buffer("mean", torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1))
        self.register_buffer("std", torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1))

    def forward(self, x):
        return self.network((x - self.mean) / self.std)


def split_by_class(dataset, seed=42, val_fraction=0.2):
    rng = random.Random(seed)
    groups = defaultdict(list)
    for index, (_, label) in enumerate(dataset.samples):
        groups[label].append(index)
    train, val = [], []
    for label, group in groups.items():
        if len(group) < 5:
            raise ValueError(f"class {label} needs at least 5 images")
        rng.shuffle(group)
        nval = max(1, round(len(group) * val_fraction))
        val.extend(group[:nval])
        train.extend(group[nval:])
    return train, val


def train(args):
    torch.manual_seed(args.seed)
    transform = transforms.Compose([
        transforms.Resize((SIZE, SIZE)),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])
    dataset = datasets.ImageFolder(args.dataset, transform=transform)
    train_idx, val_idx = split_by_class(dataset, args.seed)
    train_data = DataLoader(Subset(dataset, train_idx), batch_size=args.batch_size,
                            shuffle=True, num_workers=0)
    val_data = DataLoader(Subset(dataset, val_idx), batch_size=args.batch_size,
                          num_workers=0)
    weights = None if args.random_init else models.MobileNet_V3_Small_Weights.DEFAULT
    network = models.mobilenet_v3_small(weights=weights)
    network.classifier[3] = nn.Linear(network.classifier[3].in_features, len(dataset.classes))
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    network.to(device)
    optimizer = torch.optim.AdamW(network.parameters(), lr=args.lr)
    loss_fn = nn.CrossEntropyLoss()
    history = []
    for epoch in range(args.epochs):
        network.train()
        total_loss = 0.0
        for batch, labels in train_data:
            batch, labels = batch.to(device), labels.to(device)
            optimizer.zero_grad()
            logits = network(batch)
            loss = loss_fn(logits, labels)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * len(labels)
        network.eval()
        correct, count, matrix = 0, 0, [[0] * len(dataset.classes) for _ in dataset.classes]
        with torch.no_grad():
            for batch, labels in val_data:
                prediction = network(batch.to(device)).argmax(dim=1).cpu()
                correct += (prediction == labels).sum().item()
                count += len(labels)
                for gt, pred in zip(labels.tolist(), prediction.tolist()):
                    matrix[gt][pred] += 1
        metrics = {"epoch": epoch + 1,
                   "train_loss": total_loss / len(train_idx),
                   "val_accuracy": correct / count, "confusion_matrix": matrix}
        print(json.dumps(metrics))
        history.append(metrics)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    torch.save(network.cpu().state_dict(), output / "weights.pt")
    wrapped = ModelWithNormalization(network.cpu()).eval()
    torch.onnx.export(wrapped, (torch.rand(1, 3, SIZE, SIZE),), str(output / "model.onnx"),
                      input_names=["rgb"], output_names=["logits"], opset_version=17)
    mapping = [{"id": index + 1, "label": label}
               for index, label in enumerate(dataset.classes)]
    (output / "model-config.yaml").write_text(yaml.safe_dump({
        "roi": None,
        "classifier": {"backend": "onnx", "model": str((output / "model.onnx").resolve()),
                       "threshold": args.threshold, "classes": mapping},
    }, sort_keys=False))
    (output / "metrics.json").write_text(json.dumps({
        "class_names": dataset.classes, "train_count": len(train_idx),
        "validation_count": len(val_idx), "epochs": history,
        "note": "Validation images may share a physical object/session; evaluate on independent captures.",
    }, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dataset")
    p.add_argument("--output", default="model-output")
    p.add_argument("--epochs", type=int, default=8)
    p.add_argument("--batch-size", type=int, default=32)
    p.add_argument("--lr", type=float, default=0.0003)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--threshold", type=float, default=0.7)
    p.add_argument("--random-init", action="store_true",
                   help="skip download of pretrained weights; requires much more data")
    train(p.parse_args())


if __name__ == "__main__":
    main()
