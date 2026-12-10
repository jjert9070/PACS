"""Score slice detections against expert boxes, per patient (#81). Counts only; no coordinates are written.

uv run --locked python -m ml_training.evaluate ARCHIVE LISTING LABELS DETECTIONS.json OUT.json [--scores 0.1 0.3 0.5]
Expert labels are known to be incomplete (M38/M61), so a "false positive" may be an unlabelled gap and precision is
a lower bound at best. No error range is computed: the calibration patients are too few.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from ml_training.archive import Archive, label_files
from ml_training.dental_data import score_case, summarize
from ml_training.predictions import findings_from_rows
from ml_training.prepare import load_case
from plugins.contracts import SpatialFinding, volume_snapshot_id
from plugins.dental_measurement.roi_json import read_slicer_rois


def interval(values, seed=0):
    """Patient bootstrap 95% range of pooled recall; wide on purpose when there are few patients."""
    values = np.array(values, float)
    if len(values) < 2 or values[:, 1].sum() == 0:
        return None
    picks = np.random.default_rng(seed).integers(0, len(values), (2000, len(values)))
    hit, total = values[picks].sum(1).T
    return [
        round(float(v), 3)
        for v in np.percentile((hit / np.maximum(total, 1))[total > 0], (2.5, 97.5))
    ]


def choose(rows):
    """Highest F1; the higher threshold wins a tie. Only ever used on validation patients."""
    usable = [r for r in rows if r["f1"] is not None]
    return (
        max(usable, key=lambda r: (r["f1"], r["min_score"]))["min_score"]
        if usable
        else None
    )


def axis_mae(cases):
    """Errors follow each reference ROI's axis order, not anatomical names."""
    errors = [c.axis_errors_mm for c in cases if c.axis_errors_mm]
    if not errors:
        return None
    if any(len(row) % 3 for row in errors):
        raise ValueError("incomplete axis-error triples")
    return (
        np.concatenate([np.asarray(row).reshape(-1, 3) for row in errors])
        .mean(axis=0)
        .tolist()
    )


def main():
    parser = argparse.ArgumentParser()
    for name in ("archive", "listing", "labels", "detections", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--scores", type=float, nargs="+", default=[0.1, 0.3, 0.5])
    parser.add_argument("--min-iou", type=float, default=0.25)
    args = parser.parse_args()
    archive, files = Archive(args.archive, args.listing), label_files(args.labels)
    data = json.loads(args.detections.read_text(encoding="utf-8"))
    version = data["model_version"]
    loaded = {}
    for case, item in data["cases"].items():
        volume = load_case(archive, case, 2).volume
        if volume_snapshot_id(volume) != item["snapshot"]:
            raise ValueError("detections belong to other originals")
        expert = [
            SpatialFinding(
                f"{case}-{n}",
                volume.series_uid,
                volume.frame_of_reference_uid,
                item["snapshot"],
                box.center_mm,
                box.size_mm,
                box.axes_lps,
                "expert_label",
                region,
            )
            for n, (region, path) in enumerate(files[case])
            for box in read_slicer_rois(path.read_text(encoding="utf-8"))
        ]
        loaded[case] = (volume, expert, item["rows"])
    results = []
    for score in args.scores:
        cases = []
        for volume, expert, rows in loaded.values():
            cases.append(
                score_case(
                    findings_from_rows(rows, volume, 1, version, score),
                    expert,
                    args.min_iou,
                )
            )
        row = summarize(cases)
        row["axis_size_mae_reference_order_mm"] = axis_mae(cases)
        row["recall_95_patient_bootstrap"] = interval(
            [(c.true_positive, c.true_positive + c.false_negative) for c in cases]
        )
        row["predictions_per_patient"] = round(
            sum(c.true_positive + c.false_positive for c in cases) / len(cases), 2
        )
        results.append(
            {
                "min_score": score,
                **{
                    k: round(v, 3) if isinstance(v, float) else v
                    for k, v in row.items()
                },
            }
        )
    vendors = {}
    for case in loaded:
        vendors.setdefault(archive.vendor[case], []).append(case)
    last = dict(zip(loaded, cases, strict=True))  # at the last threshold listed
    report = {
        "model_version": version,
        "min_iou": args.min_iou,
        "patients": len(loaded),
        "expert_boxes": sum(len(v[1]) for v in loaded.values()),
        "precision_is_lower_bound": True,
        "reliability": "not_computed",
        "best_f1_score": choose(results),
        "by_score": results,
        "by_vendor_at_last_score": {
            v: {
                "patients": len(names),
                "expert_boxes": sum(
                    last[c].true_positive + last[c].false_negative for c in names
                ),
                "found": sum(last[c].true_positive for c in names),
                "false_positive": sum(last[c].false_positive for c in names),
                "axis_size_mae_reference_order_mm": axis_mae([last[c] for c in names]),
            }
            for v, names in sorted(vendors.items())
        },
        "per_case_at_last_score": {
            name: {
                "vendor": archive.vendor[name],
                "true_positive": c.true_positive,
                "false_positive": c.false_positive,
                "false_negative": c.false_negative,
                "axis_size_mae_reference_order_mm": axis_mae([c]),
            }
            for name, c in last.items()
        },
        "axis_error_definition": "Absolute size errors of matched boxes, in reference ROI axis order; not named anatomical axes. Unmatched boxes excluded.",
    }
    args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
