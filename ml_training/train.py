"""Train the 2D axial baseline and write slice detections (#81). Runs only in the separate training environment.

python ml_training/train.py PREPARED OUT --minutes 60 [--epochs 40] [--seed 0]
No pretrained weights are downloaded: ResNet-18 + FPN Faster R-CNN from random weights (torchvision, BSD-3).
Validation slices are only used to write detections after training; the checkpoint is the last one, not the best one.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import platform
import random
import time
import sys

import numpy as np
import torch
import torchvision

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from torch import nn
from torchvision.models.detection import FasterRCNN
from torchvision.models.detection.anchor_utils import AnchorGenerator
from torchvision.models.detection.backbone_utils import BackboneWithFPN
from torchvision.models.detection.faster_rcnn import FastRCNNPredictor, TwoMLPHead

CROP, EDGE_FRACTION, KEEP_SCORE = 192, 0.08, 0.05


def select_device(name):
    if name == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA requested but unavailable")
    return torch.device(
        "cuda"
        if name == "auto" and torch.cuda.is_available()
        else "cpu"
        if name == "auto"
        else name
    )


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_save(value, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        torch.save(value, temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_checkpoint(path, model, optimizer, schedule, state, config, rng):
    atomic_save(
        {
            "schema": 1,
            "model": model.state_dict(),
            "optimizer": optimizer.state_dict(),
            "scheduler": schedule.state_dict(),
            "state": state,
            "config": config,
            "rng": rng.getstate(),
            "python_rng": random.getstate(),
            "torch_rng": torch.get_rng_state(),
            "cuda_rng": torch.cuda.get_rng_state_all()
            if torch.cuda.is_available()
            else [],
            "numpy_rng": {
                "name": np.random.get_state()[0],
                "keys": np.random.get_state()[1].tolist(),
                "position": np.random.get_state()[2],
                "gaussian": np.random.get_state()[3],
                "cached": np.random.get_state()[4],
            },
        },
        path,
    )


def resume_checkpoint(path, model, optimizer, schedule, config, rng):
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    if checkpoint.get("schema") != 1 or checkpoint["config"] != config:
        raise ValueError(
            "checkpoint schema, settings, environment or prepared data differ"
        )
    model.load_state_dict(checkpoint["model"])
    optimizer.load_state_dict(checkpoint["optimizer"])
    schedule.load_state_dict(checkpoint["scheduler"])
    rng.setstate(checkpoint["rng"])
    random.setstate(checkpoint["python_rng"])
    torch.set_rng_state(checkpoint["torch_rng"])
    if torch.cuda.is_available() and checkpoint["cuda_rng"]:
        torch.cuda.set_rng_state_all(checkpoint["cuda_rng"])
    nr = checkpoint["numpy_rng"]
    np.random.set_state(
        (
            nr["name"],
            np.array(nr["keys"], dtype=np.uint32),
            nr["position"],
            nr["gaussian"],
            nr["cached"],
        )
    )
    return checkpoint["state"]


def norm(channels):
    return nn.GroupNorm(16, channels)


def build_model():
    """Small enough for a laptop CPU: strides 4, 8 and 16 only, 64-channel FPN."""
    body = torchvision.models.resnet18(weights=None, norm_layer=norm)
    backbone = BackboneWithFPN(
        body, {"layer1": "0", "layer2": "1", "layer3": "2"}, [64, 128, 256], 64
    )
    anchors = AnchorGenerator(
        ((12,), (20,), (32,), (56,)), ((0.6, 1.0, 1.6),) * 4
    )  # three levels plus a pooled one
    return FasterRCNN(
        backbone,
        rpn_anchor_generator=anchors,
        _skip_resize=True,
        min_size=CROP,
        max_size=1024,
        box_head=TwoMLPHead(64 * 7 * 7, 256),
        box_predictor=FastRCNNPredictor(256, 2),
        image_mean=[0.2] * 3,
        image_std=[0.25] * 3,
        rpn_pre_nms_top_n_train=400,
        rpn_post_nms_top_n_train=200,
        rpn_pre_nms_top_n_test=200,
        rpn_post_nms_top_n_test=60,
        box_batch_size_per_image=64,
        rpn_batch_size_per_image=64,
        box_score_thresh=KEEP_SCORE,
        box_detections_per_img=10,
    )


def load(folder):
    cases = {}
    for path in sorted(folder.glob("*.npz")):
        with np.load(path, allow_pickle=False) as data:
            cases[path.stem] = {
                "voxels": data["voxels"],
                "rects": data["rects"],
                "split": str(data["split"]),
                "snapshot": str(data["snapshot"]),
                "preprocessing": str(data["preprocessing"]),
            }
    return cases


def image(voxels, k):
    return np.stack(
        [voxels[min(max(n, 0), len(voxels) - 1)] for n in (k - 1, k, k + 1)]
    )


def samples(cases):
    """Every labelled slice, plus as many slices from the two ends of the scan, where no teeth are expected."""
    found, ends = [], []
    for name, case in cases.items():
        depth = len(case["voxels"])
        labelled = {int(k) for k in case["rects"][:, 0]}
        found += [(name, k) for k in sorted(labelled)]
        edge = int(depth * EDGE_FRACTION)
        ends += [
            (name, k)
            for k in (*range(edge), *range(depth - edge, depth))
            if k not in labelled
        ]
    return found, ends


def make(case, k, rng):
    picture = image(case["voxels"], k)
    boxes = [
        [c0 + 0.5, r0 + 0.5, c1 + 0.5, r1 + 0.5]
        for n, _, r0, c0, r1, c1 in case["rects"]
        if int(n) == k
    ]
    _, h, w = picture.shape
    if boxes and rng.random() < 0.8:
        x, y = (np.mean(boxes[rng.randrange(len(boxes))][a::2]) for a in (0, 1))
        top, left = int(y - rng.uniform(0.15, 0.85) * CROP), int(
            x - rng.uniform(0.15, 0.85) * CROP
        )
    else:
        top, left = rng.randint(0, max(0, h - CROP)), rng.randint(0, max(0, w - CROP))
    top, left = min(max(top, 0), max(0, h - CROP)), min(max(left, 0), max(0, w - CROP))
    picture = picture[:, top : top + CROP, left : left + CROP]
    keep = []
    for x0, y0, x1, y1 in boxes:
        a = (
            max(x0 - left, 0),
            max(y0 - top, 0),
            min(x1 - left, CROP),
            min(y1 - top, CROP),
        )
        if (
            a[2] - a[0] > 3
            and a[3] - a[1] > 3
            and (a[2] - a[0]) * (a[3] - a[1]) > 0.5 * (x1 - x0) * (y1 - y0)
        ):
            keep.append(a)
    tensor = torch.from_numpy(picture.astype(np.float32) / 255)
    tensor = (tensor * rng.uniform(0.8, 1.2) + rng.uniform(-0.05, 0.05)).clamp(0, 1)
    boxes_t = torch.tensor(keep, dtype=torch.float32).reshape(-1, 4)
    if (
        rng.random() < 0.5
    ):  # left-right mirror: the jaw is close to symmetric and no side is predicted
        tensor = tensor.flip(2)
        boxes_t[:, [0, 2]] = CROP - boxes_t[:, [2, 0]]
    return tensor, {
        "boxes": boxes_t,
        "labels": torch.ones(len(boxes_t), dtype=torch.int64),
    }


def detect(model, case):
    model.eval()
    rows = []
    with torch.inference_mode():
        for k in range(len(case["voxels"])):
            device = next(model.parameters()).device
            result = model(
                [
                    torch.from_numpy(
                        image(case["voxels"], k).astype(np.float32) / 255
                    ).to(device)
                ]
            )[0]
            for (x0, y0, x1, y1), score in zip(
                result["boxes"].cpu().tolist(),
                result["scores"].cpu().tolist(),
                strict=True,
            ):
                rows.append([k, y0 - 0.5, x0 - 0.5, y1 - 0.5, x1 - 0.5, score])
    return rows


def validation_metrics(model, cases):
    """Slice-box F1 proxy, not 3D performance or classification accuracy."""
    tp = fp = fn = 0
    for case in cases.values():
        remaining = list(case["rects"])
        rows = sorted(detect(model, case), key=lambda row: -row[5])
        for k, r0, c0, r1, c1, score in rows:
            if score < 0.3:
                continue
            best, overlap = None, 0.0
            for index, (n, _, a0, b0, a1, b1) in enumerate(remaining):
                if int(n) != k:
                    continue
                intersection = max(0, min(r1, a1) - max(r0, a0)) * max(
                    0, min(c1, b1) - max(c0, b0)
                )
                union = (r1 - r0) * (c1 - c0) + (a1 - a0) * (b1 - b0) - intersection
                iou = intersection / union if union > 0 else 0
                if iou > overlap:
                    best, overlap = index, iou
            if best is not None and overlap >= 0.25:
                tp += 1
                remaining.pop(best)
            else:
                fp += 1
        fn += len(remaining)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision_lower_bound": precision,
        "recall": recall,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prepared", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--detect", nargs="*", default=["validation"])
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--checkpoint-dir", type=Path)
    parser.add_argument("--checkpoint-every", type=int, default=100)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=4)
    args = parser.parse_args()
    if (
        args.epochs < 1
        or not math.isfinite(args.minutes)
        or args.minutes <= 0
        or args.checkpoint_every < 1
        or args.threads < 1
        or args.batch_size < 1
    ):
        parser.error(
            "epochs, minutes, checkpoint interval and threads must be positive"
        )
    device = select_device(args.device)
    torch.set_num_threads(args.threads)
    print(
        "device",
        device,
        "torch",
        torch.__version__,
        "torchvision",
        torchvision.__version__,
        "CUDA",
        torch.version.cuda,
        flush=True,
    )
    rng = random.Random(args.seed)
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    cases = load(args.prepared)
    train = {n: c for n, c in cases.items() if c["split"] == "train"}
    positive, negative = samples(train)
    if not positive:
        raise ValueError("no labelled training slices")
    if len({c["preprocessing"] for c in cases.values()}) != 1:
        raise ValueError("mixed preprocessing")
    model = build_model().to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=1e-4)
    batch = args.batch_size
    per_epoch = math.ceil(
        (len(positive) + min(len(negative), len(positive) // 4)) / batch
    )
    total = per_epoch * args.epochs
    schedule = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, 6e-4, total_steps=total, pct_start=0.2 if total == 10 else 0.1
    )
    print(
        len(train),
        "train patients",
        len(positive),
        "labelled slices",
        len(negative),
        "end slices",
        total,
        "steps",
        flush=True,
    )
    config = {
        "epochs": args.epochs,
        "seed": args.seed,
        "batch": batch,
        "crop": CROP,
        "torch": str(torch.__version__),
        "torchvision": str(torchvision.__version__),
        "prepared": {p.name: file_hash(p) for p in sorted(args.prepared.glob("*.npz"))},
    }
    checkpoint_path = (args.checkpoint_dir or args.out / "checkpoints") / "latest.pt"
    state = {
        "epoch": 0,
        "step": 0,
        "next_batch": 0,
        "queue": [],
        "losses": [],
        "history": [],
        "validation": [],
        "best_f1": -1.0,
    }
    if args.resume:
        state = resume_checkpoint(args.resume, model, optimizer, schedule, config, rng)
    save_checkpoint(checkpoint_path, model, optimizer, schedule, state, config, rng)
    start = time.time()
    step, history = state["step"], state["history"]
    stopped = "epochs"
    args.out.mkdir(parents=True, exist_ok=True)
    from ml_training.live_progress import write_progress

    def progress(status):
        write_progress(args.out, status, step, total, state, time.time() - start)

    progress("training")
    for epoch in range(state["epoch"], args.epochs):
        model.train()
        if not state["queue"]:
            state["queue"] = positive + rng.sample(
                negative, min(len(negative), len(positive) // 4)
            )
            rng.shuffle(state["queue"])
        queue, losses = state["queue"], state["losses"]
        for n in range(state["next_batch"], per_epoch):
            pairs = [
                make(train[name], k, rng)
                for name, k in queue[n * batch : (n + 1) * batch]
            ]
            parts = model(
                [p[0].to(device) for p in pairs],
                [{key: value.to(device) for key, value in p[1].items()} for p in pairs],
            )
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
            state.update(step=step, next_batch=n + 1)
            if step % args.checkpoint_every == 0:
                save_checkpoint(
                    checkpoint_path, model, optimizer, schedule, state, config, rng
                )
            if step == 1 or step % 10 == 0 or n + 1 == per_epoch:
                print(
                    f"progress {step}/{total} ({100 * step / total:.1f}%) epoch {epoch + 1}/{args.epochs} loss {losses[-1]:.4f} {(time.time() - start) / 60:.1f} min",
                    flush=True,
                )
                progress("training")
            if (time.time() - start) / 60 >= args.minutes:
                stopped = "time limit"
                break
        if state["next_batch"] == per_epoch:
            history.append(round(float(np.mean(losses)), 4))
            validation = {n: c for n, c in cases.items() if c["split"] == "validation"}
            if validation:
                progress("validating")
                metrics = validation_metrics(model, validation)
                state["validation"].append(metrics)
                print("validation slice-box metrics", metrics, flush=True)
                if metrics["f1"] > state["best_f1"]:
                    state["best_f1"] = metrics["f1"]
                    atomic_save(
                        {
                            key: value.detach().cpu()
                            for key, value in model.state_dict().items()
                        },
                        args.out / "best.pt",
                    )
            state.update(epoch=epoch + 1, next_batch=0, queue=[], losses=[])
            progress("training")
        save_checkpoint(checkpoint_path, model, optimizer, schedule, state, config, rng)
        if stopped == "time limit":
            break
    args.out.mkdir(parents=True, exist_ok=True)
    atomic_save(
        {key: value.detach().cpu() for key, value in model.state_dict().items()},
        args.out / "model.pt",
    )
    digest = hashlib.sha256((args.out / "model.pt").read_bytes()).hexdigest()
    version = f"frcnn-r18fpn-scratch-{digest[:12]}"
    detections = {
        name: {"snapshot": case["snapshot"], "rows": detect(model, case)}
        for name, case in cases.items()
        if case["split"] in args.detect
    }
    (args.out / "detections.json").write_text(
        json.dumps({"model_version": version, "cases": detections}), encoding="utf-8"
    )
    record = {
        "model_version": version,
        "weights_sha256": digest,
        "architecture": "torchvision FasterRCNN, resnet18 to layer3, FPN 64, GroupNorm",
        "pretrained": False,
        "torch": torch.__version__,
        "torchvision": torchvision.__version__,
        "python": platform.python_version(),
        "device": str(device),
        "cuda": torch.version.cuda,
        "gpu": torch.cuda.get_device_name(device) if device.type == "cuda" else None,
        "gpu_peak_bytes": torch.cuda.max_memory_allocated(device)
        if device.type == "cuda"
        else 0,
        "threads": torch.get_num_threads(),
        "seed": args.seed,
        "crop": CROP,
        "batch": batch,
        "optimizer": "AdamW 3e-4 one-cycle max 6e-4",
        "epochs_done": len(history),
        "epochs_planned": args.epochs,
        "stopped_by": stopped,
        "steps": step,
        "minutes": round((time.time() - start) / 60, 1),
        "loss_per_epoch": history,
        "train_patients": sorted(train),
        "labelled_slices": len(positive),
        "negatives": "scan ends only",
        "preprocessing": next(iter(train.values()))["preprocessing"],
        "detected_splits": args.detect,
    }
    record.update(
        checkpoint_schema=1,
        prepared_sha256=config["prepared"],
        selection="last",
        resume=str(args.resume) if args.resume else None,
    )
    record.update(
        validation_slice_metrics=state["validation"],
        best_slice_f1=state["best_f1"],
        best_selection="slice-box F1 proxy, score >= 0.3, IoU >= 0.25; 3D selection pending",
    )
    (args.out / "run.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    print("done", version, flush=True)
    progress("completed" if stopped == "epochs" else "paused: time limit")


if __name__ == "__main__":
    main()
