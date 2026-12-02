"""Repeat the smallest quarter of labelled TRAIN images once, without editing labels."""

import json
from pathlib import Path

import numpy as np
import yaml


def prepare(data: Path, out: Path, *, positive_only=False):
    mapping = json.loads((data / "mapping.json").read_text())
    train_cases = {
        row["case"] for key, row in mapping.items() if key.startswith("train/")
    }
    val_cases = {row["case"] for key, row in mapping.items() if key.startswith("val/")}
    if not train_cases or not val_cases or train_cases & val_cases:
        raise ValueError("train/validation patient split is invalid")
    paths = sorted((data / "images/train").glob("*.png"))
    areas = {}
    for path in paths:
        if f"train/{path.stem}" not in mapping:
            raise ValueError("training image missing from manifest")
        boxes = []
        for line in (
            (data / "labels/train" / f"{path.stem}.txt").read_text().splitlines()
        ):
            values = np.asarray(list(map(float, line.split())))
            if (
                len(values) != 5
                or not np.isfinite(values).all()
                or values[0] != 0
                or np.any(values[3:] <= 0)
                or np.any(values[1:] > 1)
                or np.any(values[1:3] < 0)
            ):
                raise ValueError("invalid train label")
            boxes.append(values[3] * values[4])
        if boxes:
            areas[path] = min(boxes)
    if not areas:
        raise ValueError("no positive training images")
    available = len(paths)
    cutoff = None if positive_only else float(np.quantile(list(areas.values()), 0.25))
    repeated = (
        []
        if positive_only
        else [path for path, area in areas.items() if area <= cutoff]
    )
    if positive_only:
        paths = list(areas)
    out.mkdir(parents=True, exist_ok=True)
    listing = out / "train.txt"
    listing.write_text(
        "\n".join(path.resolve().as_posix() for path in paths + repeated) + "\n",
        encoding="utf-8",
    )
    config = out / "dataset.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "path": data.resolve().as_posix(),
                "train": listing.resolve().as_posix(),
                "val": (data / "images/val").resolve().as_posix(),
                "names": {0: "edentulous_region"},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (out / "sampling.json").write_text(
        json.dumps(
            {
                "method": "exclude unverified empty-label train images; no repetition"
                if positive_only
                else "one extra copy of train images in lowest quartile of minimum normalized box area",
                "available_train_images": available,
                "excluded_empty_label_images": available - len(paths),
                "unique_train_images": len(paths),
                "positive_train_images": len(areas),
                "extra_train_samples": len(repeated),
                "total_train_samples": len(paths) + len(repeated),
                "area_cutoff": cutoff,
                "repeated_train_stems": [p.stem for p in repeated],
                "validation_modified": False,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return config
