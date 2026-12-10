"""Validation-only comparison of two dental detectors and confidence-weighted paired box fusion."""

import argparse
import gc
import hashlib
import json
import logging
from pathlib import Path

import numpy as np


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dataset_fingerprint(folder):
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.suffix in (".png", ".txt", ".json", ".yaml"):
            digest.update(path.relative_to(folder).as_posix().encode())
            digest.update(file_sha(path).encode())
    return digest.hexdigest()


def checked(rows):
    boxes = np.asarray(rows, dtype=float)
    if boxes.size == 0:
        return np.empty((0, 5))
    if boxes.ndim != 2 or boxes.shape[1] != 5:
        raise ValueError("prediction rows must have five columns")
    if (
        not np.isfinite(boxes).all()
        or np.any(boxes[:, 2:4] <= boxes[:, :2])
        or np.any((boxes[:, 4] < 0) | (boxes[:, 4] > 1))
    ):
        raise ValueError("invalid prediction boxes or scores")
    return boxes


def overlaps(first, second):
    first, second = np.asarray(first).reshape(-1, 4), np.asarray(second).reshape(-1, 4)
    size = np.maximum(
        0,
        np.minimum(first[:, None, 2:], second[None, :, 2:])
        - np.maximum(first[:, None, :2], second[None, :, :2]),
    )
    intersection = size.prod(axis=2)
    union = (
        (first[:, 2:] - first[:, :2]).prod(axis=1)[:, None]
        + (second[:, 2:] - second[:, :2]).prod(axis=1)[None, :]
        - intersection
    )
    return np.divide(
        intersection,
        union,
        out=np.zeros_like(intersection, dtype=float),
        where=union > 0,
    )


def fuse_two(first, second, iou_threshold=0.5):
    """Match boxes across two models once. Single-model detections remain with half their score."""
    if not 0 < iou_threshold <= 1:
        raise ValueError("fusion IoU must be in (0, 1]")
    first, second = checked(first), checked(second)
    iou = overlaps(first[:, :4], second[:, :4])
    pairs = np.argwhere(iou >= iou_threshold)
    pairs = sorted(
        pairs.tolist(), key=lambda pair: (-iou[tuple(pair)], pair[0], pair[1])
    )
    used_first, used_second, rows = set(), set(), []
    for i, j in pairs:
        if i in used_first or j in used_second:
            continue
        a, b = first[i], second[j]
        total_score = a[4] + b[4]
        coordinates = (
            (a[:4] * a[4] + b[:4] * b[4]) / total_score
            if total_score
            else (a[:4] + b[:4]) / 2
        )
        rows.append([*coordinates, total_score / 2])
        used_first.add(i)
        used_second.add(j)
    for boxes, used in ((first, used_first), (second, used_second)):
        rows.extend(
            [*box[:4], box[4] / 2] for i, box in enumerate(boxes) if i not in used
        )
    return sorted(rows, key=lambda row: -row[4])[:300]


def score(predictions, targets):
    from ultralytics.utils.metrics import _match_iou, ap_per_class

    matches, confidences = [], []
    target_count = sum(len(row) for row in targets)
    for prediction, target in zip(predictions, targets, strict=True):
        boxes = checked(prediction)
        boxes = boxes[np.argsort(-boxes[:, 4], kind="stable")]
        matches.append(
            _match_iou(overlaps(target, boxes[:, :4]), np.linspace(0.5, 0.95, 10))
        )
        confidences.append(boxes[:, 4])
    tp, confidence = np.concatenate(matches), np.concatenate(confidences)
    operating_points = []
    for threshold in (0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5):
        selected = confidence >= threshold
        true = int(tp[selected, 0].sum())
        false = int(selected.sum()) - true
        missed = target_count - true
        operating_points.append(
            {
                "threshold": threshold,
                "tp": true,
                "fp": false,
                "fn": missed,
                "precision_lower_bound": true / (true + false) if true + false else 0,
                "recall": true / target_count if target_count else None,
                "f1": 2 * true / (2 * true + false + missed)
                if 2 * true + false + missed
                else 0,
            }
        )
    if target_count and len(confidence):
        ap = ap_per_class(
            tp,
            confidence,
            np.zeros(len(confidence)),
            np.zeros(target_count),
            plot=False,
        )[5]
        map50, map5095 = float(ap[:, 0].mean()), float(ap.mean())
    else:
        map50 = map5095 = 0.0 if target_count else None
    return {
        "map50": map50,
        "map50_95": map5095,
        "expert_slice_boxes": target_count,
        "operating_points": operating_points,
        "best_f1_point": max(operating_points, key=lambda point: point["f1"]),
    }


class FailOnNmsTimeout(logging.Handler):
    def emit(self, record):
        if "NMS time limit" in record.getMessage():
            raise RuntimeError("NMS timed out; partial predictions must not be scored")


def select_ensemble(comparison):
    best_single = max(
        ("first", "second"), key=lambda name: comparison[name]["best_f1_point"]["f1"]
    )
    reference = comparison[best_single]["best_f1_point"]
    options = [
        (name, point)
        for name, metrics in comparison.items()
        if name.startswith("fusion")
        for point in metrics["operating_points"]
    ]
    improved = [
        (name, point)
        for name, point in options
        if point["precision_lower_bound"] >= reference["precision_lower_bound"]
        and point["recall"] >= reference["recall"]
        and (
            point["precision_lower_bound"] > reference["precision_lower_bound"]
            or point["recall"] > reference["recall"]
        )
    ]
    name, point = max(improved or options, key=lambda item: item[1]["f1"])
    return best_single, name, point, bool(improved)


def save_examples(data, paths, targets, first, second, fused, metrics, out):
    from PIL import Image
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    mapping = json.loads((data / "mapping.json").read_text())
    selected = []
    for prefix in ("K", "M", "N"):
        indices = [
            i
            for i, path in enumerate(paths)
            if targets[i] and mapping[f"val/{path.stem}"]["case"].startswith(prefix)
        ]
        if indices:
            case = mapping[f"val/{paths[indices[0]].stem}"]["case"]
            indices = [
                i for i in indices if mapping[f"val/{paths[i].stem}"]["case"] == case
            ]
            selected.append(indices[len(indices) // 2])
    negative = next((i for i, target in enumerate(targets) if not target), None)
    if negative is not None:
        selected.append(negative)
    if not selected:
        return
    fig, axes = plt.subplots(
        len(selected),
        4,
        figsize=(16, 4 * len(selected)),
        squeeze=False,
        layout="constrained",
    )
    for row, index in enumerate(selected):
        with Image.open(paths[index]) as image:
            pixels = np.array(image)
        columns = [("Expert labels", targets[index], None)]
        for name, predictions, metric in zip(
            ("YOLO12m", "YOLO-World", "Ensemble"),
            (first, second, fused),
            metrics,
            strict=True,
        ):
            threshold = metric["best_f1_point"]["threshold"]
            columns.append(
                (
                    f"{name}, score >= {threshold}",
                    [box[:4] for box in predictions[index] if box[4] >= threshold],
                    threshold,
                )
            )
        for column, (title, boxes, _) in enumerate(columns):
            axis = axes[row, column]
            axis.imshow(pixels)
            axis.axis("off")
            axis.set_title(title)
            for x0, y0, x1, y1 in boxes:
                axis.add_patch(
                    Rectangle(
                        (x0, y0),
                        x1 - x0,
                        y1 - y0,
                        fill=False,
                        edgecolor="deepskyblue"
                        if column == 0
                        else "lime"
                        if column == 3
                        else "red",
                        linewidth=2,
                    )
                )
    fig.suptitle(
        "Actual validation predictions | examples selected without prediction scores\nThresholds selected on validation; incomplete labels; not independent test performance"
    )
    fig.savefig(out / "examples.png", dpi=140)
    plt.close(fig)


def predict_cache(weights, data, destination, fingerprint, imgsz=640, split="val"):
    import torch
    from ultralytics import YOLO
    from ultralytics.utils import LOGGER

    if imgsz < 32 or imgsz % 32:
        raise ValueError("image size must be a positive multiple of 32")
    if split not in ("val", "test"):
        raise ValueError("prediction split must be val or test")
    identity = {
        "weights_sha256": file_sha(weights),
        "dataset_sha256": fingerprint,
        "imgsz": imgsz,
        "confidence": 0.001,
        "nms_iou": 0.7,
    }
    if split != "val":
        identity["split"] = split
    if destination.exists():
        cached = json.loads(destination.read_text(encoding="utf-8"))
        if cached["identity"] != identity:
            raise ValueError("prediction cache identity mismatch")
        return cached["predictions"]
    model = YOLO(str(weights))
    if len(model.names) != 1:
        raise ValueError("dental model must have exactly one class")
    paths = sorted((data / "images" / split).glob("*.png"))
    if not paths:
        raise ValueError("no evaluation images")
    model.predict(str(paths[0]), device=0, imgsz=imgsz, conf=0.25, verbose=False)
    guard = FailOnNmsTimeout()
    LOGGER.addHandler(guard)
    predictions = {}
    try:
        for index, result in enumerate(
            model.predict(
                str(data / "images" / split),
                stream=True,
                batch=4 if imgsz <= 640 else 1,
                device=0,
                imgsz=imgsz,
                rect=False,
                conf=0.001,
                iou=0.7,
                max_det=300,
                verbose=False,
            ),
            1,
        ):
            if len(result.boxes) and np.any(result.boxes.cls.cpu().numpy() != 0):
                raise ValueError("unexpected predicted class")
            rows = np.column_stack(
                (result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy())
            )
            predictions[Path(result.path).name] = checked(rows).tolist()
            if index % 100 == 0:
                print(f"Validation predictions {index}/{len(paths)}", flush=True)
    finally:
        LOGGER.removeHandler(guard)
        del model
        gc.collect()
        torch.cuda.empty_cache()
    if set(predictions) != {path.name for path in paths}:
        raise ValueError("missing or extra validation predictions")
    destination.write_text(
        json.dumps({"identity": identity, "predictions": predictions}, allow_nan=False),
        encoding="utf-8",
    )
    return predictions


def main():
    from PIL import Image

    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    fingerprint = dataset_fingerprint(args.data)
    training_record = args.second.parents[2] / "candidate.json"
    if (
        training_record.exists()
        and json.loads(training_record.read_text(encoding="utf-8")).get(
            "dataset_sha256"
        )
        != fingerprint
    ):
        raise ValueError(
            "second model training data and ensemble validation data differ"
        )
    mapping = json.loads((args.data / "mapping.json").read_text())
    paths = sorted((args.data / "images/val").glob("*.png"))
    if not paths or any(f"val/{path.stem}" not in mapping for path in paths):
        raise ValueError("validation manifest incomplete")
    targets = []
    for path in paths:
        with Image.open(path) as image:
            width, height = image.size
        boxes = []
        for line in (
            (args.data / "labels/val" / f"{path.stem}.txt").read_text().splitlines()
        ):
            cls, x, y, w, h = map(float, line.split())
            if cls != 0 or not 0 < w <= 1 or not 0 < h <= 1:
                raise ValueError("invalid validation label")
            boxes.append(
                [
                    (x - w / 2) * width,
                    (y - h / 2) * height,
                    (x + w / 2) * width,
                    (y + h / 2) * height,
                ]
            )
        targets.append(boxes)
    first = predict_cache(
        args.first, args.data, args.out / "first-predictions.json", fingerprint
    )
    second = predict_cache(
        args.second, args.data, args.out / "second-predictions.json", fingerprint
    )
    a, b = ([cache[path.name] for path in paths] for cache in (first, second))
    comparison = {"first": score(a, targets), "second": score(b, targets)}
    for threshold in (0.3, 0.5, 0.7):
        comparison[f"fusion_iou_{threshold}"] = score(
            [fuse_two(x, y, threshold) for x, y in zip(a, b, strict=True)], targets
        )
    best_single, best_fusion, fused, improved = select_ensemble(comparison)
    single = comparison[best_single]["best_f1_point"]
    record = {
        "schema": "dental_ensemble_validation_v1",
        "dataset_sha256": fingerprint,
        "first_sha256": file_sha(args.first),
        "second_sha256": file_sha(args.second),
        "images": len(paths),
        "selection_split": "validation",
        "independent_test_run": False,
        "fusion": "two-model one-to-one confidence-weighted pairing; unmatched score divided by two",
        "limitations": "incomplete labels; slice-level metrics; selection and evaluation use the same validation set; 3D and independent test pending",
        "comparison": comparison,
        "best_single": best_single,
        "best_fusion": best_fusion,
        "selected_ensemble_point": fused,
        "precision_and_recall_improved_together": improved,
        "precision_and_recall_not_worse": fused["precision_lower_bound"]
        >= single["precision_lower_bound"]
        and fused["recall"] >= single["recall"],
    }
    (args.out / "comparison.json").write_text(
        json.dumps(record, indent=2, allow_nan=False), encoding="utf-8"
    )
    selected_iou = float(best_fusion.rsplit("_", 1)[1])
    fused_predictions = [
        fuse_two(x, y, selected_iou) for x, y in zip(a, b, strict=True)
    ]
    save_examples(
        args.data,
        paths,
        targets,
        a,
        b,
        fused_predictions,
        [
            comparison["first"],
            comparison["second"],
            {**comparison[best_fusion], "best_f1_point": fused},
        ],
        args.out,
    )
    print(
        json.dumps(
            {
                "best_single": best_single,
                "best_fusion": best_fusion,
                "precision_and_recall_not_worse": record[
                    "precision_and_recall_not_worse"
                ],
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
