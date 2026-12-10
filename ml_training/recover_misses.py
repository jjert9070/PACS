"""Validation-only rescue experiment using saved predictions; never changes labels or weights."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from ml_training.evaluate_ensemble import checked, overlaps, score, dataset_fingerprint


def rescue(primary, backup, primary_threshold=0.4, backup_threshold=0.5, iou=0.3):
    if (
        not all(0 <= x <= 1 for x in (primary_threshold, backup_threshold))
        or not 0 < iou <= 1
    ):
        raise ValueError("invalid rescue thresholds")
    rows = [box.tolist() for box in checked(primary) if box[4] >= primary_threshold]
    candidates = checked(backup)
    for box in candidates[np.argsort(-candidates[:, 4], kind="stable")]:
        if box[4] < backup_threshold:
            continue
        if rows and overlaps([box[:4]], np.asarray(rows)[:, :4]).max() >= iou:
            continue
        rows.append(box.tolist())
    return rows


def matched_targets(predictions, targets):
    """Use the evaluator's confidence-ordered, one-target-per-detection matching."""
    boxes = checked(predictions)
    boxes = boxes[np.argsort(-boxes[:, 4], kind="stable")]
    matrix = overlaps(targets, boxes[:, :4])
    used = set()
    for column in range(len(boxes)):
        available = [
            (matrix[i, column], i) for i in range(len(targets)) if i not in used
        ]
        if available:
            value, index = max(available, key=lambda pair: (pair[0], -pair[1]))
            if value >= 0.5:
                used.add(index)
    return used


def context_rescue(predictions, metadata, threshold=0.25, support=2, iou=0.3):
    """Restore low-score boxes only when nearby slices of the same case support them."""
    if not 0 <= threshold < 0.4 or support < 1 or not 0 < iou <= 1:
        raise ValueError("invalid context thresholds")
    lookup = {(row["case"], row["slice"]): i for i, row in enumerate(metadata)}
    if len(lookup) != len(metadata) or len(predictions) != len(metadata):
        raise ValueError("duplicate or incomplete slice manifest")
    result = []
    anchors = [checked([b for b in rows if b[4] >= 0.4]) for rows in predictions]
    for index, rows in enumerate(predictions):
        kept = anchors[index].tolist()
        row = metadata[index]
        neighbors = [
            lookup[(row["case"], row["slice"] + offset)]
            for offset in (-2, -1, 1, 2)
            if (row["case"], row["slice"] + offset) in lookup
        ]
        for box in checked(rows):
            if not threshold <= box[4] < 0.4:
                continue
            if kept and overlaps([box[:4]], np.asarray(kept)[:, :4]).max() >= 0.5:
                continue
            votes = sum(
                bool(len(anchors[n]))
                and overlaps([box[:4]], anchors[n][:, :4]).max() >= iou
                for n in neighbors
            )
            if votes >= support:
                kept.append(box.tolist())
        result.append(kept)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--primary-cache", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    fingerprint = dataset_fingerprint(args.data)
    caches = [
        json.loads((args.cache / f"{name}-predictions.json").read_text())
        for name in ("first", "second")
    ]
    if any(cache["identity"]["dataset_sha256"] != fingerprint for cache in caches):
        raise ValueError("dataset differs from prediction cache")
    paths = sorted((args.data / "images/val").glob("*.png"))
    if any(set(cache["predictions"]) != {p.name for p in paths} for cache in caches):
        raise ValueError("prediction cache manifest mismatch")
    backup, primary = [
        [cache["predictions"][p.name] for p in paths] for cache in caches
    ]
    original_primary = primary
    primary_size = 640
    if args.primary_cache:
        alternative = json.loads(args.primary_cache.read_text())
        expected = caches[1]["identity"]
        if any(
            alternative["identity"][key] != expected[key]
            for key in ("weights_sha256", "dataset_sha256", "confidence", "nms_iou")
        ) or set(alternative["predictions"]) != {p.name for p in paths}:
            raise ValueError("alternative prediction cache identity mismatch")
        primary = [alternative["predictions"][p.name] for p in paths]
        primary_size = alternative["identity"]["imgsz"]
    mapping = json.loads((args.data / "mapping.json").read_text())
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
                raise ValueError("invalid label")
            boxes.append(
                [
                    (x - w / 2) * width,
                    (y - h / 2) * height,
                    (x + w / 2) * width,
                    (y + h / 2) * height,
                ]
            )
        targets.append(boxes)
    baseline_predictions = [rescue(p, [], 0.4) for p in original_primary]
    baseline = score(baseline_predictions, targets)["operating_points"][0]
    baseline.pop("threshold")
    experiments = []
    for pt in (0.3, 0.35, 0.4):
        for bt in (0.4, 0.5, 0.6, 0.7, 1.0):
            for iou in (0.3, 0.5):
                predictions = [
                    rescue(p, b, pt, bt, iou)
                    for p, b in zip(primary, backup, strict=True)
                ]
                point = score(predictions, targets)["operating_points"][0]
                point.pop("threshold")
                experiments.append(
                    {
                        "primary_threshold": pt,
                        "backup_threshold": bt,
                        "suppression_iou": iou,
                        **point,
                    }
                )
    metadata = [mapping[f"val/{path.stem}"] for path in paths]
    if primary_size == 640:
        for threshold in (0.15, 0.2, 0.25, 0.3, 0.35):
            for support in (1, 2, 3, 4):
                for support_iou in (0.3, 0.5):
                    predictions = context_rescue(
                        primary, metadata, threshold, support, support_iou
                    )
                    point = score(predictions, targets)["operating_points"][0]
                    point.pop("threshold")
                    experiments.append(
                        {
                            "mode": "context",
                            "candidate_threshold": threshold,
                            "support_slices": support,
                            "support_iou": support_iou,
                            **point,
                        }
                    )
    eligible = [
        p
        for p in experiments
        if p["precision_lower_bound"] >= baseline["precision_lower_bound"]
        and p["recall"] > baseline["recall"]
    ]
    selected = max(eligible, key=lambda p: p["f1"]) if eligible else None
    settings = selected or {
        "primary_threshold": 0.4,
        "backup_threshold": 1.0,
        "suppression_iou": 0.3,
    }
    final = (
        context_rescue(
            primary,
            metadata,
            selected["candidate_threshold"],
            selected["support_slices"],
            selected["support_iou"],
        )
        if selected and selected.get("mode") == "context"
        else (
            [
                rescue(
                    p,
                    b,
                    settings["primary_threshold"],
                    settings["backup_threshold"],
                    settings["suppression_iou"],
                )
                for p, b in zip(primary, backup, strict=True)
            ]
            if selected
            else baseline_predictions
        )
    )
    misses = []
    for i, target in enumerate(targets):
        old, new = matched_targets(baseline_predictions[i], target), matched_targets(
            final[i], target
        )
        all_candidates = checked(primary[i] + backup[i])
        for j, box in enumerate(target):
            if j in old:
                continue
            best_iou = (
                float(overlaps([box], all_candidates[:, :4]).max())
                if len(all_candidates)
                else 0
            )
            kind = (
                "recovered"
                if j in new
                else "low_confidence_or_competing_match"
                if best_iou >= 0.5
                else "localization"
                if best_iou >= 0.1
                else "no_overlapping_proposal"
            )
            misses.append(
                {
                    "image": paths[i].name,
                    **mapping[f"val/{paths[i].stem}"],
                    "target_index": j,
                    "target_xyxy": box,
                    "category": kind,
                    "best_candidate_iou": best_iou,
                    "width_px": box[2] - box[0],
                    "height_px": box[3] - box[1],
                }
            )
    categories = {
        name: sum(m["category"] == name for m in misses)
        for name in sorted({m["category"] for m in misses})
    }
    record = {
        "primary_input_size": primary_size,
        "dataset_sha256": fingerprint,
        "weights": [c["identity"]["weights_sha256"] for c in caches],
        "images": len(paths),
        "baseline_world_threshold_0.4": baseline,
        "selected": selected,
        "precision_preserved_and_recall_improved": bool(selected),
        "categories": categories,
        "experiments": experiments,
        "misses": misses,
        "independent_test_run": False,
        "limitations": "Incomplete labels; FP means unmatched to provided labels, not confirmed false disease. Repeated selection on validation is exploratory. Categories describe box geometry, not clinical causes. No weights or labels changed.",
    }
    (args.out / "recovery.json").write_text(
        json.dumps(record, indent=2, allow_nan=False), encoding="utf-8"
    )
    (args.out / "predictions.json").write_text(
        json.dumps(
            {p.name: rows for p, rows in zip(paths, final, strict=True)},
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    examples = []
    for category in (
        "recovered",
        "low_confidence_or_competing_match",
        "localization",
        "no_overlapping_proposal",
    ):
        example = next((m for m in misses if m["category"] == category), None)
        if example:
            examples.append(example)
    if examples:
        fig, axes = plt.subplots(
            len(examples),
            3,
            figsize=(12, 4 * len(examples)),
            squeeze=False,
            layout="constrained",
        )
        index_by_name = {p.name: i for i, p in enumerate(paths)}
        for row, example in enumerate(examples):
            i = index_by_name[example["image"]]
            with Image.open(paths[i]) as image:
                pixels = np.array(image)
            for column, (title, boxes) in enumerate(
                (
                    ("Expert labels", targets[i]),
                    ("World baseline", [b[:4] for b in baseline_predictions[i]]),
                    ("Rescue candidate", [b[:4] for b in final[i]]),
                )
            ):
                axis = axes[row, column]
                axis.imshow(pixels)
                axis.axis("off")
                axis.set_title(
                    f"{title}\n{example['case']} slice {example['slice']} / {example['category']}",
                    fontsize=9,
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
            "Validation miss audit | first example per category | incomplete labels, not independent test"
        )
        fig.savefig(args.out / "misses.png", dpi=120)
        plt.close(fig)
    print(
        json.dumps(
            {"baseline": baseline, "selected": selected, "categories": categories}
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
