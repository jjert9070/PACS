"""Compare fixed native-XY whole/tiled inference on validation only. Never reads test inputs."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from ml_training.evaluate_ensemble import (
    checked,
    file_sha,
    dataset_fingerprint,
    score,
    FailOnNmsTimeout,
)
from ml_training.native_tiles import windows


def merge(rows, iou=0.7):
    import torch
    from torchvision.ops import nms

    boxes = checked(rows)
    if not len(boxes):
        return []
    keep = nms(
        torch.tensor(boxes[:, :4], dtype=torch.float32),
        torch.tensor(boxes[:, 4], dtype=torch.float32),
        iou,
    )[:300]
    return boxes[keep.numpy()].tolist()


def restore(rows, x, y, scale=2):
    if scale <= 0:
        raise ValueError("invalid coordinate scale")
    boxes = checked(rows).copy()
    boxes[:, :4] += np.array([x, y, x, y])
    boxes[:, :4] /= scale
    return boxes.tolist()


def save_examples(native_data, baseline_data, baseline_cache, out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    mapping = json.loads((native_data / "mapping.json").read_text())["images"]
    original = json.loads(baseline_cache.read_text())["predictions"]
    cached = json.loads((out / "native-predictions.json").read_text())
    selected = []
    for prefix in ("K", "M", "N"):
        names = [
            name
            for name, row in sorted(mapping.items())
            if row["case"].startswith(prefix)
            and (baseline_data / "labels/val" / f"{Path(name).stem}.txt")
            .read_text()
            .strip()
        ]
        case = mapping[names[0]]["case"]
        names = [name for name in names if mapping[name]["case"] == case]
        selected.append(names[len(names) // 2])
    fig, axes = plt.subplots(3, 4, figsize=(17, 13), layout="constrained")
    for row, name in enumerate(selected):
        with Image.open(native_data / "images/val" / name) as picture:
            pixels = np.array(picture)
        height, width = pixels.shape[:2]
        targets = []
        for line in (
            (baseline_data / "labels/val" / f"{Path(name).stem}.txt")
            .read_text()
            .splitlines()
        ):
            _, x, y, w, h = map(float, line.split())
            targets.append(
                [
                    (x - w / 2) * width,
                    (y - h / 2) * height,
                    (x + w / 2) * width,
                    (y + h / 2) * height,
                ]
            )
        combined = merge(cached["whole"][name] + cached["tiled"][name])
        columns = [("Expert labels", targets)] + [
            (title, [[v * 2 for v in b[:4]] for b in boxes if b[4] >= 0.4])
            for title, boxes in (
                ("Baseline", original[name]),
                ("Native whole", cached["whole"][name]),
                ("Native whole + tiles", combined),
            )
        ]
        for column, (title, boxes) in enumerate(columns):
            axis = axes[row, column]
            axis.imshow(pixels)
            axis.axis("off")
            axis.set_title(
                f"{title}\n{mapping[name]['case']}, slice {mapping[name]['slice']}"
            )
            for x0, y0, x1, y1 in boxes:
                axis.add_patch(
                    Rectangle(
                        (x0, y0),
                        x1 - x0,
                        y1 - y0,
                        fill=False,
                        edgecolor="deepskyblue" if column == 0 else "lime",
                        linewidth=2,
                    )
                )
    fig.suptitle(
        "Validation only | fixed score >= 0.4 | first case per vendor, middle labelled slice\nIncomplete labels; identical display pixels, only predictions differ"
    )
    fig.savefig(out / "examples.png", dpi=120)
    plt.close(fig)


def main():
    import torch
    from ultralytics import YOLO
    from ultralytics.utils import LOGGER

    parser = argparse.ArgumentParser()
    for name in ("selection", "native", "baseline_data", "baseline_cache", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    selection = json.loads(args.selection.read_text(encoding="utf-8-sig"))
    weights = Path(selection["weights"])
    if (
        file_sha(weights) != selection["sha256"]
        or selection["confidence_threshold"] != 0.4
    ):
        raise ValueError("selected model changed")
    native = json.loads((args.native / "mapping.json").read_text())
    if native["test_used"] or native["inplane_scale"] != 2:
        raise ValueError("not the native XY validation experiment")
    mapping = json.loads((args.baseline_data / "mapping.json").read_text())
    baseline = json.loads(args.baseline_cache.read_text())
    if baseline["identity"]["weights_sha256"] != selection["sha256"] or baseline[
        "identity"
    ]["dataset_sha256"] != dataset_fingerprint(args.baseline_data):
        raise ValueError("baseline comparison identity mismatch")
    paths = sorted((args.native / "images/val").glob("*.png"))
    names = [p.name for p in paths]
    if (
        not names
        or set(names) != set(baseline["predictions"])
        or set(names) != set(native["images"])
    ):
        raise ValueError("native and baseline image sets differ")
    targets = []
    for path in paths:
        row = native["images"][path.name]
        if (
            row["case"] != mapping[f"val/{path.stem}"]["case"]
            or row["slice"] != mapping[f"val/{path.stem}"]["slice"]
            or file_sha(path) != row["sha256"]
        ):
            raise ValueError("native source identity mismatch")
        with Image.open(args.baseline_data / "images/val" / path.name) as image:
            width, height = image.size
        boxes = []
        for line in (
            (args.baseline_data / "labels/val" / f"{path.stem}.txt")
            .read_text()
            .splitlines()
        ):
            cls, x, y, w, h = map(float, line.split())
            if cls != 0:
                raise ValueError("unexpected label class")
            boxes.append(
                [
                    (x - w / 2) * width,
                    (y - h / 2) * height,
                    (x + w / 2) * width,
                    (y + h / 2) * height,
                ]
            )
        targets.append(boxes)
    identity = {
        "weights_sha256": selection["sha256"],
        "native_manifest_sha256": file_sha(args.native / "mapping.json"),
        "imgsz": 640,
        "tile_size": 512,
        "minimum_overlap": 0.25,
        "conf": 0.001,
        "nms_iou": 0.7,
        "max_det": 300,
    }
    (args.out / "protocol.json").write_text(
        json.dumps(
            {**identity, "threshold": 0.4, "split": "validation", "test_used": False},
            indent=2,
        ),
        encoding="utf-8",
    )
    cache = args.out / "native-predictions.json"
    if cache.exists():
        cached = json.loads(cache.read_text())
        if (
            cached["identity"] != identity
            or set(cached["whole"]) != set(names)
            or set(cached["tiled"]) != set(names)
        ):
            raise ValueError("native prediction cache mismatch")
        whole, tiled = cached["whole"], cached["tiled"]
    else:
        model = YOLO(str(weights))
        if len(model.names) != 1 or not torch.cuda.is_available():
            raise ValueError("expected single-class CUDA model")
        model.predict(str(paths[0]), imgsz=640, device=0, verbose=False)
        guard = FailOnNmsTimeout()
        LOGGER.addHandler(guard)
        whole, tiled = {}, {}
        try:
            for index, path in enumerate(paths, 1):
                with Image.open(path) as picture:
                    pixels = np.array(picture)[
                        :, :, ::-1
                    ].copy()  # NumPy sources are BGR, matching file-based prediction.
                height, width = pixels.shape[:2]
                rectangles = windows(width, height, 512, 0.25)
                sources = [pixels] + [
                    pixels[y0:y1, x0:x1] for x0, y0, x1, y1 in rectangles
                ]
                results = model.predict(
                    sources,
                    imgsz=640,
                    rect=False,
                    batch=4,
                    device=0,
                    conf=0.001,
                    iou=0.7,
                    max_det=300,
                    verbose=False,
                )
                rows = []
                for j, result in enumerate(results):
                    if len(result.boxes) and np.any(
                        result.boxes.cls.cpu().numpy() != 0
                    ):
                        raise ValueError("unexpected predicted class")
                    boxes = np.column_stack(
                        (
                            result.boxes.xyxy.cpu().numpy(),
                            result.boxes.conf.cpu().numpy(),
                        )
                    )
                    if j == 0:
                        whole[path.name] = restore(boxes, 0, 0)
                    else:
                        rows.extend(restore(boxes, *rectangles[j - 1][:2]))
                tiled[path.name] = merge(rows)
                if index % 100 == 0:
                    print(f"Native tiled validation {index}/{len(paths)}", flush=True)
        finally:
            LOGGER.removeHandler(guard)
        if set(whole) != set(names) or set(tiled) != set(names):
            raise ValueError("incomplete predictions")
        cache.write_text(
            json.dumps(
                {"identity": identity, "whole": whole, "tiled": tiled}, allow_nan=False
            ),
            encoding="utf-8",
        )
    modes = {
        "baseline": [baseline["predictions"][n] for n in names],
        "native_whole": [whole[n] for n in names],
        "native_tiles": [tiled[n] for n in names],
        "native_whole_plus_tiles": [merge(whole[n] + tiled[n]) for n in names],
    }
    comparisons = {}
    for name, rows in modes.items():
        metrics = score(rows, targets)
        point = next(p for p in metrics["operating_points"] if p["threshold"] == 0.4)
        comparisons[name] = {
            "map50": metrics["map50"],
            "map50_95": metrics["map50_95"],
            **point,
        }
    result = {
        "identity": identity,
        "images": len(paths),
        "comparison": comparisons,
        "test_used": False,
        "selected_model_changed": False,
        "limitations": "Validation-only exploratory comparison, incomplete labels, no new training. Native XY preserves Z averaging and exactly reproduces baseline intensity scaling. Not a clinical or 3D evaluation.",
    }
    if file_sha(weights) != selection["sha256"]:
        raise ValueError("selected weights changed")
    (args.out / "comparison.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
