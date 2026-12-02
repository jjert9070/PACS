"""Optional YOLO research experiment. Its weights do not implement the frozen PACS model contract."""

import argparse
import csv
import json
import time
import webbrowser
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from ultralytics import YOLO

from ml_training.live_progress import write_progress
from ml_training.evaluate_ensemble import dataset_fingerprint
from ml_training.train import image, load, samples


def export_yolo(prepared, destination):
    cases = load(prepared)
    expected = {"train", "validation"}
    if set(c["split"] for c in cases.values()) != expected:
        raise ValueError("candidate input must contain train and validation only")
    mapping = {}
    for split, target in (("train", "train"), ("validation", "val")):
        images = destination / "images" / target
        labels = destination / "labels" / target
        images.mkdir(parents=True, exist_ok=True)
        labels.mkdir(parents=True, exist_ok=True)
        selected = {n: c for n, c in cases.items() if c["split"] == split}
        if split == "train":
            positive, negative = samples(selected)
            # Same labelled slices and scan-end negatives as the baseline, fixed once for this experiment.
            import random

            selected_slices = positive + random.Random(0).sample(
                negative, min(len(negative), len(positive) // 4)
            )
        else:
            selected_slices = [
                (name, k)
                for name, case in selected.items()
                for k in range(len(case["voxels"]))
            ]
        for index, (name, k) in enumerate(selected_slices):
            case = selected[name]
            pixels = image(case["voxels"], k).transpose(1, 2, 0)
            height, width = pixels.shape[:2]
            # Export uses anonymous sequence numbers, and the mapping stays outside Git.
            stem = f"sample_{index:06d}"
            mapping[f"{target}/{stem}"] = {
                "case": name,
                "slice": int(k),
                "snapshot": case["snapshot"],
            }
            Image.fromarray(pixels).save(images / f"{stem}.png")
            rows = []
            for n, _, r0, c0, r1, c1 in case["rects"]:
                if int(n) != k:
                    continue
                x0, x1 = np.clip([c0 + 0.5, c1 + 0.5], 0, width)
                y0, y1 = np.clip([r0 + 0.5, r1 + 0.5], 0, height)
                if x1 <= x0 or y1 <= y0:
                    raise ValueError("empty label after clipping")
                rows.append(
                    f"0 {(x0+x1)/(2*width):.8f} {(y0+y1)/(2*height):.8f} {(x1-x0)/width:.8f} {(y1-y0)/height:.8f}"
                )
            (labels / f"{stem}.txt").write_text("\n".join(rows), encoding="utf-8")
            if index % 250 == 0:
                print(
                    f"YOLO export {target}: {index}/{len(selected_slices)}", flush=True
                )
    config = destination / "dataset.yaml"
    (destination / "mapping.json").write_text(json.dumps(mapping), encoding="utf-8")
    config.write_text(
        f"path: {destination.resolve().as_posix()}\ntrain: images/train\nval: images/val\nnames:\n  0: edentulous_region\n",
        encoding="utf-8",
    )
    return config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prepared", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--batch", type=float, default=0.65)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--model", default="yolo12m.pt")
    sampling = parser.add_mutually_exclusive_group()
    sampling.add_argument("--fine-tune", action="store_true")
    sampling.add_argument("--positive-only", action="store_true")
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA required for this local candidate experiment")
    args.out.mkdir(parents=True, exist_ok=True)
    data_folder = args.prepared.parent / "yolo-data"
    dataset = data_folder / "dataset.yaml"
    if not dataset.exists():
        dataset = export_yolo(args.prepared, data_folder)
    if (args.out / "run").exists() and not args.resume:
        raise ValueError(
            "output run already exists; use another folder or a resumable checkpoint"
        )
    fingerprint = dataset_fingerprint(data_folder)
    adapting = args.fine_tune or args.positive_only
    if adapting:
        from ml_training.finetune_data import prepare

        dataset = prepare(
            data_folder, args.out / "training-inputs", positive_only=args.positive_only
        )
    model_name = (
        "yolov8m-worldv2-positive-only"
        if args.positive_only
        else "yolov8m-worldv2-finetune"
        if args.fine_tune
        else Path(args.model).stem
    )
    model = YOLO(str(args.resume or args.model))
    state = {
        "history": [],
        "validation": [],
        "batch": 0,
        "description": f"{model_name}: native validation precision, recall, F1 and mAP. Incomplete labels: precision is a lower bound. Not clinical accuracy.",
    }
    start = time.time()
    write_progress(
        args.out, f"Starting {model_name} CUDA batch calibration", 0, 1, state, 0
    )
    webbrowser.open((args.out / "progress.html").resolve().as_uri())

    def epoch_start(trainer):
        state["batch"] = 0
        base = trainer.epoch * len(trainer.train_loader)
        trainer.plot_idx.extend(range(base, base + len(trainer.train_loader), 50))

    def train_start(trainer):
        (args.out / "experiment.json").write_text(
            json.dumps(
                {
                    "architecture": model_name,
                    "epochs_planned": trainer.epochs,
                    "batch_size": trainer.batch_size,
                    "batches_per_epoch": len(trainer.train_loader),
                    "seed": 0,
                    "dataset_sha256": fingerprint,
                    "fine_tune": args.fine_tune,
                    "positive_only": args.positive_only,
                }
            ),
            encoding="utf-8",
        )

    def update(trainer):
        total = trainer.epochs * len(trainer.train_loader)
        state["batch"] += 1
        step = trainer.epoch * len(trainer.train_loader) + state["batch"]
        if step % 10 == 0:
            write_progress(
                args.out,
                f"{model_name} training",
                step,
                total,
                state,
                time.time() - start,
            )

    def epoch_end(trainer):
        metrics = trainer.metrics
        precision = float(metrics.get("metrics/precision(B)", 0))
        recall = float(metrics.get("metrics/recall(B)", 0))
        loss_values = (
            trainer.tloss.values() if isinstance(trainer.tloss, dict) else trainer.tloss
        )
        state["history"].append(
            sum(float(value.detach().cpu()) for value in loss_values)
        )
        state["validation"].append(
            {
                "precision_lower_bound": precision,
                "recall": recall,
                "f1": 2 * precision * recall / (precision + recall)
                if precision + recall
                else 0,
                "map50": float(metrics.get("metrics/mAP50(B)", 0)),
                "map50_95": float(metrics.get("metrics/mAP50-95(B)", 0)),
            }
        )
        step = (trainer.epoch + 1) * len(trainer.train_loader)
        write_progress(
            args.out,
            f"{model_name} epoch complete",
            step,
            trainer.epochs * len(trainer.train_loader),
            state,
            time.time() - start,
        )

    model.add_callback("on_train_epoch_start", epoch_start)
    model.add_callback("on_train_start", train_start)
    model.add_callback("on_train_batch_end", update)
    model.add_callback("on_fit_epoch_end", epoch_end)
    batch = int(args.batch) if args.batch >= 1 else args.batch
    result = model.train(
        data=str(dataset),
        epochs=args.epochs,
        imgsz=640,
        batch=batch,
        device=0,
        workers=4,
        cache=False,
        amp=True,
        seed=0,
        deterministic=True,
        project=str(args.out),
        name="run",
        exist_ok=False,
        patience=10 if adapting else 25,
        save=True,
        save_period=5,
        plots=True,
        resume=bool(args.resume),
        fliplr=0.5,
        flipud=0,
        degrees=0,
        mosaic=0,
        mixup=0,
        hsv_h=0,
        hsv_s=0,
        hsv_v=0.15,
        **(
            {
                "optimizer": "AdamW",
                "lr0": 0.0002,
                "lrf": 0.1,
                "warmup_epochs": 1.0,
                "scale": 0.2 if args.fine_tune else 0.5,
                "translate": 0.05 if args.fine_tune else 0.1,
            }
            if adapting
            else {}
        ),
    )
    with (model.trainer.save_dir / "results.csv").open(encoding="utf-8") as stream:
        completed_rows = list(csv.DictReader(stream))
    epochs_done = int(completed_rows[-1]["epoch"])
    best_epoch = int(
        max(completed_rows, key=lambda row: float(row["metrics/mAP50-95(B)"]))["epoch"]
    )
    (args.out / "candidate.json").write_text(
        json.dumps(
            {
                "architecture": model_name,
                "dataset_sha256": fingerprint,
                "fine_tune": args.fine_tune,
                "positive_only": args.positive_only,
                "status": "research candidate, not PACS service weights",
                "training_completed": True,
                "epochs_completed": epochs_done,
                "epochs_planned": args.epochs,
                "stop_reason": "early_stopping"
                if epochs_done < args.epochs
                else "epochs",
                "best_epoch": best_epoch,
                "torch": torch.__version__,
                "cuda": torch.version.cuda,
                "device": torch.cuda.get_device_name(),
                "metrics": result.results_dict,
                "paper": "https://www.nature.com/articles/s41597-026-07156-9/tables/3",
                "limitations": "incomplete labels; 2D validation only; 3D and B contract integration pending",
            },
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
