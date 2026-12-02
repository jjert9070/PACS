"""Trace training labels to source ROIs and prepare a human review queue. Never invent clinical labels."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np


def encoded_boxes(rects, k, width, height):
    rows = []
    for n, _, r0, c0, r1, c1 in rects:
        if int(n) != k:
            continue
        x0, x1 = np.clip([c0 + 0.5, c1 + 0.5], 0, width)
        y0, y1 = np.clip([r0 + 0.5, r1 + 0.5], 0, height)
        if x1 <= x0 or y1 <= y0:
            raise ValueError("empty label")
        rows.append(
            f"0 {(x0+x1)/(2*width):.8f} {(y0+y1)/(2*height):.8f} {(x1-x0)/width:.8f} {(y1-y0)/height:.8f}"
        )
    return rows


def make_preview(out):
    from PIL import Image
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    with (out / "review-queue.csv").open(encoding="utf-8-sig", newline="") as stream:
        queue = list(csv.DictReader(stream))
    fig, axes = plt.subplots(3, 4, figsize=(16, 12), layout="constrained")
    selected = []
    for row, vendor in enumerate(("Kavo", "Meyer", "Newtom")):
        rows = [r for r in queue if r["vendor"] == vendor]
        small = sorted(
            [r for r in rows if r["reason"] == "small_box"],
            key=lambda r: (float(r["short_side_px"]), r["image"]),
        )
        ordinary = sorted(
            [r for r in rows if r["reason"] == "provided_positive"],
            key=lambda r: (float(r["short_side_px"]), r["image"]),
        )
        empty = [r for r in rows if r["reason"] == "unverified_background"]
        positive = small or ordinary
        if not positive:
            raise ValueError("vendor has no provided positive labels")
        first = positive[len(positive) // 2]
        examples = [
            first,
            first,
            ordinary[len(ordinary) // 2] if ordinary else first,
            empty[0] if empty else first,
        ]
        for column, entry in enumerate(examples):
            path = Path(entry["image"])
            with Image.open(path) as picture:
                pixels = np.array(picture)
            height, width = pixels.shape[:2]
            boxes = []
            for line in (
                (path.parents[2] / "labels/train" / f"{path.stem}.txt")
                .read_text()
                .splitlines()
            ):
                _, x, y, w, h = map(float, line.split())
                boxes.append(
                    [
                        (x - w / 2) * width,
                        (y - h / 2) * height,
                        (x + w / 2) * width,
                        (y + h / 2) * height,
                    ]
                )
            axis = axes[row, column]
            axis.imshow(pixels)
            for x0, y0, x1, y1 in boxes:
                axis.add_patch(
                    Rectangle(
                        (x0, y0),
                        x1 - x0,
                        y1 - y0,
                        fill=False,
                        edgecolor="deepskyblue",
                        linewidth=1.5,
                    )
                )
            if column == 1:
                box = min(boxes, key=lambda b: min(b[2] - b[0], b[3] - b[1]))
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                axis.set_xlim(max(0, cx - 32), min(width, cx + 32))
                axis.set_ylim(min(height, cy + 32), max(0, cy - 32))
            review_id = f"R{row*4+column+1:02}"
            kind = (
                "Small label, full image" if small else "Provided label, full image",
                "Same area, zoom",
                "Larger label" if ordinary else "Provided label",
                "Unverified background"
                if empty
                else "Provided label (no empty sample)",
            )[column]
            axis.set_title(
                f"{review_id} {vendor}: {kind}\n{entry['case']}, slice {entry['slice']}",
                fontsize=10,
            )
            axis.axis("off")
            selected.append({"review_id": review_id, "category": kind, **entry})
    fig.suptitle(
        "Training labels only | cyan = provided source label, not AI prediction\nClinical correctness and completeness are pending; empty label does not mean healthy"
    )
    fig.savefig(out / "review-preview.png", dpi=125)
    plt.close(fig)
    with (out / "preview-index.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(selected[0]))
        writer.writeheader()
        writer.writerows(selected)


def main():
    from PIL import Image
    from ml_training.archive import Archive, label_files
    from ml_training.prepare import load_case
    from ml_training.dental_data import slice_labels
    from ml_training.predictions import to_u8
    from plugins.contracts import volume_snapshot_id
    from plugins.dental_measurement.roi_json import read_slicer_rois
    from ml_training.evaluate_ensemble import file_sha

    parser = argparse.ArgumentParser()
    for name in ("root", "local", "split", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(args.split.read_text())
    mapping = json.loads((args.local / "yolo-data/mapping.json").read_text())
    mapping = {key: row for key, row in mapping.items() if key.startswith("train/")}
    cases = sorted({row["case"] for row in mapping.values()})
    if set(cases) != {
        name
        for name, row in manifest["cases"].items()
        if row["used"] and row["split"] == "train"
    }:
        raise ValueError("not exactly the fixed training cases")
    files = label_files(args.local / "labels")
    archive = Archive(args.root, args.local / "listing.json")
    queue, case_results = [], {}
    for number, name in enumerate(cases, 1):
        item = load_case(archive, name, 2)
        source_rects = []
        source_records = []
        vendor = manifest["cases"][name]["vendor"]
        for region, (_, path) in enumerate(files[name]):
            original_name = path.name.split("__", 1)[1]
            originals = list(
                (args.root / "Dataset/annotated/mask" / vendor).rglob(original_name)
            )
            if len(originals) != 1 or file_sha(originals[0]) != file_sha(path):
                raise ValueError("source ROI copy differs or is ambiguous")
            rois = read_slicer_rois(path.read_text(encoding="utf-8"))
            if len(rois) != 1:
                raise ValueError("multiple ROIs were not handled by original export")
            source_rects.extend(
                (k, region, *box)
                for k, box in slice_labels(rois[0], item.volume).items()
            )
            source_records.append({"file": original_name, "sha256": file_sha(path)})
        expected = np.asarray(source_rects, dtype=float).reshape(-1, 6)
        with np.load(
            args.local / "prepared" / f"{name}.npz", allow_pickle=False
        ) as prepared:
            if str(prepared["split"]) != "train" or str(
                prepared["snapshot"]
            ) != volume_snapshot_id(item.volume):
                raise ValueError("prepared source identity mismatch")
            if prepared["rects"].shape != expected.shape or not np.allclose(
                prepared["rects"], expected, rtol=0, atol=1e-8
            ):
                raise ValueError("source ROI projection differs from prepared labels")
            pixels = to_u8(item.volume.voxels)
            if not np.array_equal(pixels, prepared["voxels"]):
                raise ValueError("prepared image intensity differs from source")
        depth, height, width = pixels.shape
        checked_images = 0
        for key, row in mapping.items():
            if row["case"] != name:
                continue
            k = row["slice"]
            path = args.local / "yolo-data/images" / f"{key}.png"
            label = args.local / "yolo-data/labels" / f"{key}.txt"
            expected_rows = encoded_boxes(expected, k, width, height)
            if label.read_text().splitlines() != expected_rows:
                raise ValueError(
                    "YOLO label serialization differs from source projection"
                )
            with Image.open(path) as picture:
                image = np.array(picture)
            expected_image = np.stack(
                [pixels[min(max(j, 0), depth - 1)] for j in (k - 1, k, k + 1)], axis=2
            )
            if not np.array_equal(image, expected_image):
                raise ValueError("exported PNG differs from source")
            dimensions = [
                (float(line.split()[3]) * width, float(line.split()[4]) * height)
                for line in expected_rows
            ]
            queue.append(
                {
                    "image": str(path.resolve()),
                    "case": name,
                    "vendor": vendor,
                    "slice": k,
                    "depth": depth,
                    "box_count": len(expected_rows),
                    "short_side_px": min(min(v) for v in dimensions)
                    if dimensions
                    else "",
                    "source_geometry_check": "passed",
                    "review_status": "pending",
                    "review_decision": "",
                    "review_notes": "",
                    "reason": "unverified_background"
                    if not dimensions
                    else "small_box"
                    if min(min(v) for v in dimensions) < 16
                    else "provided_positive",
                }
            )
            checked_images += 1
        case_results[name] = {
            "images_checked": checked_images,
            "source_rois": source_records,
            "prepared_rectangles": len(expected),
            "snapshot": volume_snapshot_id(item.volume),
            "source_and_export_equal": True,
        }
        del pixels, item
        print(f"Source label audit {number}/{len(cases)} cases", flush=True)
    with (args.out / "review-queue.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(queue[0]))
        writer.writeheader()
        writer.writerows(queue)
    report = {
        "train_cases": len(cases),
        "images_checked": len(queue),
        "provided_positive_images": sum(row["box_count"] > 0 for row in queue),
        "unverified_background_images": sum(row["box_count"] == 0 for row in queue),
        "source_roi_files": sum(
            len(row["source_rois"]) for row in case_results.values()
        ),
        "all_geometry_and_pixels_match": True,
        "clinical_review_completed": False,
        "test_read": False,
        "labels_changed": False,
        "cases": case_results,
        "limitations": "Reproducing source labels does not prove clinical correctness or completeness. Parent transforms absent from Slicer ROI files cannot be verified here. All clinical review decisions remain pending.",
    }
    (args.out / "source-audit.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print(
        json.dumps({key: value for key, value in report.items() if key != "cases"}),
        flush=True,
    )


if __name__ == "__main__":
    main()
