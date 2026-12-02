"""Research-only native in-plane validation inputs; preserve axial averaging and intensity mapping."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image


def windows(width, height, size=512, overlap=0.25):
    if min(width, height, size) <= 0 or not 0 <= overlap < 1:
        raise ValueError("invalid tile dimensions")

    def starts(length):
        edge = max(0, length - size)
        return sorted(
            set([*range(0, edge + 1, max(1, int(size * (1 - overlap)))), edge])
        )

    return [
        (x, y, min(x + size, width), min(y + size, height))
        for y in starts(height)
        for x in starts(width)
    ]


def native_axial(voxels, reference):
    """Keep native XY, average the same Z pairs, and derive brightness from baseline mean2."""
    depth, height, width = reference.shape
    if (
        voxels.shape[0] // 2 != depth
        or voxels.shape[1] // 2 != height
        or voxels.shape[2] // 2 != width
    ):
        raise ValueError("native and baseline shapes differ")
    paired = (
        voxels[: depth * 2, : height * 2, : width * 2]
        .reshape(depth, 2, height * 2, width * 2)
        .mean(axis=1)
    )
    reduced = paired.reshape(depth, height, 2, width, 2).mean(axis=(2, 4))
    low, high = np.percentile(reduced[::2, ::2, ::2], (1, 99.9))

    def convert(values):
        return np.uint8(
            np.clip((values - low) / max(high - low, 1e-6), 0, 1) * 255 + 0.5
        )

    reconstructed = convert(reduced)
    if not np.array_equal(reconstructed, reference):
        raise ValueError("original data does not reproduce baseline uint8 values")
    return convert(paired), [float(low), float(high)]


def audit(data, out):
    mapping = json.loads((data / "mapping.json").read_text())
    summary = {}
    positive = []
    for split in ("train", "val"):
        rows = []
        counts = {
            "images": 0,
            "labelled_images": 0,
            "unlabelled_images": 0,
            "boxes": 0,
            "invalid_boxes": 0,
            "short_side_below_16px": 0,
        }
        for path in sorted((data / "images" / split).glob("*.png")):
            with Image.open(path) as picture:
                w, h = picture.size
            values = []
            for line in (
                (data / "labels" / split / f"{path.stem}.txt").read_text().splitlines()
            ):
                row = np.asarray(list(map(float, line.split())))
                if (
                    len(row) != 5
                    or not np.isfinite(row).all()
                    or row[0] != 0
                    or np.any(row[3:] <= 0)
                    or np.any(row[1:] > 1)
                    or np.any(row[1:3] < 0)
                ):
                    raise ValueError("invalid labels")
                _, x, y, bw, bh = row
                if (
                    min(x - bw / 2, y - bh / 2) < -1e-7
                    or max(x + bw / 2, y + bh / 2) > 1 + 1e-7
                ):
                    counts["invalid_boxes"] += 1
                values.append(min(bw * w, bh * h))
            counts["images"] += 1
            counts["boxes"] += len(values)
            counts["short_side_below_16px"] += int(sum(v < 16 for v in values))
            counts["labelled_images" if values else "unlabelled_images"] += 1
            rows.append(
                {
                    "image": path.name,
                    **mapping[f"{split}/{path.stem}"],
                    "boxes": len(values),
                    "min_short_side_px": min(values) if values else None,
                    "label_status": "provided_positive"
                    if values
                    else "unverified_background",
                }
            )
            if split == "train" and values:
                positive.append(path.resolve().as_posix())
        summary[split] = counts
        (out / f"{split}-audit.json").write_text(
            json.dumps(rows, indent=2), encoding="utf-8"
        )
    if any(v["invalid_boxes"] for v in summary.values()):
        raise ValueError("out-of-image labels found")
    summary["clinical_label_review_completed"] = False
    summary[
        "limitations"
    ] = "Geometry checks do not establish complete or clinically correct labels. Positive images can still contain unlabelled sites. Empty-labelled images are unverified, not confirmed healthy."
    (out / "audit.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out / "train-positive-only.txt").write_text(
        "\n".join(positive) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary), flush=True)


def prepare(root, local, split, out):
    from ml_training.archive import Archive
    from ml_training.prepare import load_case
    from ml_training.split import build
    from ml_training.evaluate_ensemble import file_sha

    manifest = json.loads(split.read_text())
    if build(local / "listing.json", local / "labels") != manifest:
        raise ValueError("fixed split changed")
    mapping = json.loads((local / "yolo-data/mapping.json").read_text())
    wanted = {
        name
        for name, row in manifest["cases"].items()
        if row["used"] and row["split"] == "validation"
    }
    val = {key: row for key, row in mapping.items() if key.startswith("val/")}
    if {row["case"] for row in val.values()} != wanted:
        raise ValueError("validation manifest mismatch")
    images = out / "images/val"
    images.mkdir(parents=True, exist_ok=True)
    record = {
        "preprocessing": "native_xy_axial_mean2_baseline_percentiles_v1",
        "inplane_scale": 2,
        "axial_channels": "same adjacent mean2 slice pairs as baseline",
        "test_used": False,
        "cases": {},
        "images": {},
    }
    archive = Archive(root, local / "listing.json")
    for number, name in enumerate(sorted(wanted), 1):
        item = load_case(archive, name, 1)
        with np.load(
            local / "prepared" / f"{name}.npz", allow_pickle=False
        ) as prepared:
            if str(prepared["split"]) != "validation":
                raise ValueError("non-validation case")
            voxels, limits = native_axial(item.volume.voxels, prepared["voxels"])
        del item
        for key, row in val.items():
            if row["case"] != name:
                continue
            k = row["slice"]
            pixels = np.stack(
                [voxels[min(max(n, 0), len(voxels) - 1)] for n in (k - 1, k, k + 1)],
                axis=2,
            )
            target = images / f"{Path(key).name}.png"
            Image.fromarray(pixels).save(target)
            record["images"][target.name] = {**row, "sha256": file_sha(target)}
        record["cases"][name] = {
            "brightness_limits": limits,
            "baseline_uint8_reproduced_exactly": True,
            "native_inplane_shape": list(voxels.shape[1:]),
        }
        del voxels
        print(f"Native validation cases {number}/{len(wanted)}", flush=True)
    if {p.name for p in images.glob("*.png")} != set(record["images"]):
        raise ValueError("native image manifest incomplete")
    (out / "mapping.json").write_text(json.dumps(record, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("local", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("split", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    audit(args.local / "yolo-data", args.out)
    prepare(args.root, args.local, args.split, args.out / "native-data")


if __name__ == "__main__":
    main()
