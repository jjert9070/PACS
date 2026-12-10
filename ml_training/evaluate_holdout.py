"""Evaluate a frozen YOLO selection on the fixed test split, without selecting thresholds."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from ml_training.evaluate_ensemble import (
    dataset_fingerprint,
    file_sha,
    predict_cache,
    score,
)
from ml_training.train import image


def export_test(prepared, destination, manifest, seen):
    expected = {
        name
        for name, row in manifest["cases"].items()
        if row["used"] and row["split"] == "test"
    }
    paths = sorted(prepared.glob("*.npz"))
    if not expected or {path.stem for path in paths} != expected:
        raise ValueError("prepared test cases differ from fixed split")
    if expected & {row["case"] for row in seen.values()}:
        raise ValueError("test case present in train/validation manifest")
    snapshots = {row["snapshot"] for row in seen.values()}
    persons = {
        row["person"]
        for row in manifest["cases"].values()
        if row["split"] in ("train", "validation")
    }
    if any(manifest["cases"][name]["person"] in persons for name in expected):
        raise ValueError("patient leakage across splits")
    for folder in ("images/test", "labels/test"):
        (destination / folder).mkdir(parents=True, exist_ok=True)
    mapping, targets = {}, []
    index = 0
    for path in paths:
        with np.load(path, allow_pickle=False) as data:
            if str(data["split"]) != "test" or str(data["snapshot"]) in snapshots:
                raise ValueError("split or snapshot leakage")
            if str(data["preprocessing"]) != "axial_mean2_p1_p99.9_u8_v1":
                raise ValueError("preprocessing mismatch")
            voxels, rects = data["voxels"], data["rects"]
            if (
                voxels.dtype != np.uint8
                or voxels.ndim != 3
                or not np.isfinite(rects).all()
            ):
                raise ValueError("invalid prepared input")
            for k in range(len(voxels)):
                pixels = image(voxels, k).transpose(1, 2, 0)
                height, width = pixels.shape[:2]
                boxes, labels = [], []
                for n, _, r0, c0, r1, c1 in rects:
                    if int(n) != k:
                        continue
                    x0, x1 = np.clip([c0 + 0.5, c1 + 0.5], 0, width)
                    y0, y1 = np.clip([r0 + 0.5, r1 + 0.5], 0, height)
                    if x1 <= x0 or y1 <= y0:
                        raise ValueError("empty test label")
                    # Use identical 8-decimal label serialization as training/validation export.
                    x, y, w, h = [
                        float(f"{v:.8f}")
                        for v in (
                            (x0 + x1) / (2 * width),
                            (y0 + y1) / (2 * height),
                            (x1 - x0) / width,
                            (y1 - y0) / height,
                        )
                    ]
                    boxes.append(
                        [
                            (x - w / 2) * width,
                            (y - h / 2) * height,
                            (x + w / 2) * width,
                            (y + h / 2) * height,
                        ]
                    )
                    labels.append(f"0 {x:.8f} {y:.8f} {w:.8f} {h:.8f}")
                name = f"sample_{index:06d}.png"
                Image.fromarray(pixels).save(destination / "images/test" / name)
                (destination / "labels/test" / f"{Path(name).stem}.txt").write_text(
                    "\n".join(labels), encoding="utf-8"
                )
                mapping[name] = {
                    "case": path.stem,
                    "person": manifest["cases"][path.stem]["person"],
                    "vendor": str(data["vendor"]),
                    "slice": k,
                    "snapshot": str(data["snapshot"]),
                }
                targets.append(boxes)
                index += 1
        print(
            f"Exported test case {len({m['case'] for m in mapping.values()})}/{len(paths)}",
            flush=True,
        )
    if {p.name for p in (destination / "images/test").glob("*.png")} != set(mapping):
        raise ValueError("unexpected test images in output")
    (destination / "mapping.json").write_text(json.dumps(mapping), encoding="utf-8")
    return mapping, targets


def fixed_metrics(predictions, targets, threshold):
    metrics = score(predictions, targets)
    point = next(p for p in metrics["operating_points"] if p["threshold"] == threshold)
    return {
        "map50": metrics["map50"],
        "map50_95": metrics["map50_95"],
        "expert_slice_boxes": metrics["expert_slice_boxes"],
        **point,
    }


def main():
    parser = argparse.ArgumentParser()
    for name in ("selection", "protocol", "split", "seen", "prepared", "data", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    selection = json.loads(args.selection.read_text(encoding="utf-8-sig"))
    protocol = json.loads(args.protocol.read_text(encoding="utf-8-sig"))
    weights = Path(selection["weights"])
    if (
        file_sha(weights) != protocol["model_sha256"]
        or selection["sha256"] != protocol["model_sha256"]
        or file_sha(args.split) != protocol["split_sha256"]
    ):
        raise ValueError("frozen model or split mismatch")
    if (
        selection["confidence_threshold"] != 0.4
        or protocol["threshold"] != 0.4
        or selection["ensemble_enabled"]
        or selection["context_rescue_enabled"]
        or protocol["imgsz"] != 640
    ):
        raise ValueError("frozen inference settings mismatch")
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / "metrics.json").exists():
        raise ValueError("test already evaluated; do not rerun or tune on test")
    manifest = json.loads(args.split.read_text())
    mapping, targets = export_test(
        args.prepared, args.data, manifest, json.loads(args.seen.read_text())
    )
    fingerprint = dataset_fingerprint(args.data)
    cache = predict_cache(
        weights, args.data, args.out / "predictions.json", fingerprint, split="test"
    )
    if set(cache) != set(mapping):
        raise ValueError("test prediction manifest incomplete")
    names = list(mapping)
    predictions = [cache[name] for name in names]
    metrics = fixed_metrics(predictions, targets, 0.4)
    per_case = {}
    for case in sorted({row["case"] for row in mapping.values()}):
        indices = [i for i, name in enumerate(names) if mapping[name]["case"] == case]
        per_case[case] = {
            "images": len(indices),
            "vendor": mapping[names[indices[0]]]["vendor"],
            **fixed_metrics(
                [predictions[i] for i in indices], [targets[i] for i in indices], 0.4
            ),
        }
    result = {
        "schema": "dental_yolo_fixed_holdout_v1",
        "model_sha256": file_sha(weights),
        "split_sha256": file_sha(args.split),
        "dataset_sha256": fingerprint,
        "images": len(names),
        "patients": len(per_case),
        "split": "test",
        "threshold_selected_on_test": False,
        "pristine_independent_test": False,
        "test_previously_used_by_other_baseline": True,
        "metrics": metrics,
        "per_case": per_case,
        "limitations": "Slice-level projected ROI box matching, incomplete labels; unmatched predictions are not confirmed clinical false positives. Fixed test was historically evaluated by another baseline, not a pristine external test. No 3D or clinical evaluation.",
    }
    if file_sha(weights) != protocol["model_sha256"]:
        raise ValueError("model changed during test")
    (args.out / "metrics.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    selected = []
    for vendor in sorted({row["vendor"] for row in mapping.values()}):
        indices = [
            i
            for i, name in enumerate(names)
            if targets[i] and mapping[name]["vendor"] == vendor
        ]
        case = mapping[names[indices[0]]]["case"]
        indices = [i for i in indices if mapping[names[i]]["case"] == case]
        selected.append(indices[len(indices) // 2])
    fig, axes = plt.subplots(
        len(selected),
        2,
        figsize=(9, 4.5 * len(selected)),
        squeeze=False,
        layout="constrained",
    )
    for row, i in enumerate(selected):
        with Image.open(args.data / "images/test" / names[i]) as image_file:
            pixels = np.array(image_file)
        for column, boxes in enumerate(
            (targets[i], [p[:4] for p in predictions[i] if p[4] >= 0.4])
        ):
            axis = axes[row, column]
            axis.imshow(pixels)
            axis.axis("off")
            axis.set_title(
                ("Expert labels" if column == 0 else "Fixed YOLO-World, score >= 0.4")
                + f"\n{mapping[names[i]]['vendor']}, slice {mapping[names[i]]['slice']}"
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
        "Fixed test: first case per vendor, middle labelled slice\nIncomplete labels; historically reused test; not clinical accuracy"
    )
    fig.savefig(args.out / "examples.png", dpi=130)
    plt.close(fig)
    print(
        json.dumps(
            {"patients": len(per_case), "images": len(names), "metrics": metrics}
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
