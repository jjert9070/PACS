"""Train the 2D axial baseline and write slice detections (#81). Runs only in the separate training environment.

python ml_training/train.py PREPARED OUT --minutes 60 [--epochs 40] [--seed 0]
No pretrained weights are downloaded: ResNet-18 + FPN Faster R-CNN from random weights (torchvision, BSD-3).
Validation slices are only used to write detections after training; the checkpoint is the last one, not the best one.
"""

import argparse
import hashlib
import json
from pathlib import Path
import platform
import random
import time

import numpy as np
import torch
import torchvision
from torch import nn
from torchvision.models.detection import FasterRCNN
from torchvision.models.detection.anchor_utils import AnchorGenerator
from torchvision.models.detection.backbone_utils import BackboneWithFPN
from torchvision.models.detection.faster_rcnn import FastRCNNPredictor, TwoMLPHead

CROP, EDGE_FRACTION, KEEP_SCORE = 192, 0.08, 0.05


def norm(channels):
    return nn.GroupNorm(16, channels)


def build_model():
    """Small enough for a laptop CPU: strides 4, 8 and 16 only, 64-channel FPN."""
    body = torchvision.models.resnet18(weights=None, norm_layer=norm)
    backbone = BackboneWithFPN(body, {"layer1": "0", "layer2": "1", "layer3": "2"}, [64, 128, 256], 64)
    anchors = AnchorGenerator(((12,), (20,), (32,), (56,)), ((0.6, 1.0, 1.6),) * 4)     # three levels plus a pooled one
    return FasterRCNN(backbone, rpn_anchor_generator=anchors, _skip_resize=True, min_size=CROP, max_size=1024,
                      box_head=TwoMLPHead(64 * 7 * 7, 256), box_predictor=FastRCNNPredictor(256, 2),
                      image_mean=[0.2] * 3, image_std=[0.25] * 3, rpn_pre_nms_top_n_train=400, rpn_post_nms_top_n_train=200,
                      rpn_pre_nms_top_n_test=200, rpn_post_nms_top_n_test=60, box_batch_size_per_image=64,
                      rpn_batch_size_per_image=64, box_score_thresh=KEEP_SCORE, box_detections_per_img=10)


def load(folder):
    cases = {}
    for path in sorted(folder.glob("*.npz")):
        with np.load(path, allow_pickle=False) as data:
            cases[path.stem] = {"voxels": data["voxels"], "rects": data["rects"], "split": str(data["split"]),
                                "snapshot": str(data["snapshot"]), "preprocessing": str(data["preprocessing"])}
    return cases


def image(voxels, k):
    return np.stack([voxels[min(max(n, 0), len(voxels) - 1)] for n in (k - 1, k, k + 1)])


def samples(cases):
    """Every labelled slice, plus as many slices from the two ends of the scan, where no teeth are expected."""
    found, ends = [], []
    for name, case in cases.items():
        depth = len(case["voxels"])
        labelled = {int(k) for k in case["rects"][:, 0]}
        found += [(name, k) for k in sorted(labelled)]
        edge = int(depth * EDGE_FRACTION)
        ends += [(name, k) for k in (*range(edge), *range(depth - edge, depth)) if k not in labelled]
    return found, ends


def make(case, k, rng):
    picture = image(case["voxels"], k)
    boxes = [[c0 + 0.5, r0 + 0.5, c1 + 0.5, r1 + 0.5] for n, _, r0, c0, r1, c1 in case["rects"] if int(n) == k]
    _, h, w = picture.shape
    if boxes and rng.random() < 0.8:
        x, y = (np.mean(boxes[rng.randrange(len(boxes))][a::2]) for a in (0, 1))
        top, left = int(y - rng.uniform(0.15, 0.85) * CROP), int(x - rng.uniform(0.15, 0.85) * CROP)
    else:
        top, left = rng.randint(0, max(0, h - CROP)), rng.randint(0, max(0, w - CROP))
    top, left = min(max(top, 0), max(0, h - CROP)), min(max(left, 0), max(0, w - CROP))
    picture = picture[:, top:top + CROP, left:left + CROP]
    keep = []
    for x0, y0, x1, y1 in boxes:
        a = (max(x0 - left, 0), max(y0 - top, 0), min(x1 - left, CROP), min(y1 - top, CROP))
        if a[2] - a[0] > 3 and a[3] - a[1] > 3 and (a[2] - a[0]) * (a[3] - a[1]) > 0.5 * (x1 - x0) * (y1 - y0):
            keep.append(a)
    tensor = torch.from_numpy(picture.astype(np.float32) / 255)
    tensor = (tensor * rng.uniform(0.8, 1.2) + rng.uniform(-0.05, 0.05)).clamp(0, 1)
    boxes_t = torch.tensor(keep, dtype=torch.float32).reshape(-1, 4)
    if rng.random() < 0.5:      # left-right mirror: the jaw is close to symmetric and no side is predicted
        tensor = tensor.flip(2)
        boxes_t[:, [0, 2]] = CROP - boxes_t[:, [2, 0]]
    return tensor, {"boxes": boxes_t, "labels": torch.ones(len(boxes_t), dtype=torch.int64)}


def detect(model, case):
    model.eval()
    rows = []
    with torch.inference_mode():
        for k in range(len(case["voxels"])):
            result = model([torch.from_numpy(image(case["voxels"], k).astype(np.float32) / 255)])[0]
            for (x0, y0, x1, y1), score in zip(result["boxes"].tolist(), result["scores"].tolist()):
                rows.append([k, y0 - 0.5, x0 - 0.5, y1 - 0.5, x1 - 0.5, score])
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prepared", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--detect", nargs="*", default=["validation"])
    args = parser.parse_args()
    rng = random.Random(args.seed)
    torch.manual_seed(args.seed)
    cases = load(args.prepared)
    train = {n: c for n, c in cases.items() if c["split"] == "train"}
    positive, negative = samples(train)
    model = build_model()
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=1e-4)
    batch, per_epoch = 4, (len(positive) + len(positive) // 4) // 4
    total = per_epoch * args.epochs
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, 6e-4, total_steps=total, pct_start=0.1)
    print(len(train), "train patients", len(positive), "labelled slices", len(negative), "end slices", total, "steps", flush=True)
    start, step, history = time.time(), 0, []
    stopped = "epochs"
    for epoch in range(args.epochs):
        model.train()
        queue = positive + rng.sample(negative, min(len(negative), len(positive) // 4))
        rng.shuffle(queue)
        losses = []
        for n in range(per_epoch):
            pairs = [make(train[name], k, rng) for name, k in queue[n * batch:(n + 1) * batch]]
            parts = model([p[0] for p in pairs], [p[1] for p in pairs])
            loss = sum(parts.values())
            if not torch.isfinite(loss):
                raise RuntimeError("loss is not finite")
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            schedule.step()
            step += 1
            losses.append(float(loss.detach()))
        history.append(round(float(np.mean(losses)), 4))
        print(f"epoch {epoch + 1} loss {history[-1]} {(time.time() - start) / 60:.1f} min", flush=True)
        if (time.time() - start) / 60 > args.minutes:
            stopped = "time limit"
            break
    args.out.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), args.out / "model.pt")
    digest = hashlib.sha256((args.out / "model.pt").read_bytes()).hexdigest()
    version = f"frcnn-r18fpn-scratch-{digest[:12]}"
    detections = {name: {"snapshot": case["snapshot"], "rows": detect(model, case)}
                  for name, case in cases.items() if case["split"] in args.detect}
    (args.out / "detections.json").write_text(json.dumps({"model_version": version, "cases": detections}), encoding="utf-8")
    record = {"model_version": version, "weights_sha256": digest, "architecture": "torchvision FasterRCNN, resnet18 to layer3, FPN 64, GroupNorm",
              "pretrained": False, "torch": torch.__version__, "torchvision": torchvision.__version__,
              "python": platform.python_version(), "device": "cpu", "threads": torch.get_num_threads(), "seed": args.seed,
              "crop": CROP, "batch": batch, "optimizer": "AdamW 3e-4 one-cycle max 6e-4",
              "epochs_done": len(history), "epochs_planned": args.epochs, "stopped_by": stopped, "steps": step,
              "minutes": round((time.time() - start) / 60, 1), "loss_per_epoch": history,
              "train_patients": sorted(train), "labelled_slices": len(positive), "negatives": "scan ends only",
              "preprocessing": next(iter(train.values()))["preprocessing"], "detected_splits": args.detect}
    (args.out / "run.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    print("done", version, flush=True)


if __name__ == "__main__":
    main()
