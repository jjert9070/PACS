"""Prepare an extracted ScienceDB copy without modifying originals or the fixed split."""

import argparse
import contextlib
import io
import json
import shutil
import zlib
from pathlib import Path

from ml_training.archive import CASE, label_files
from ml_training.export_slices import main as export
from ml_training.split import build


def main(root, out, split):
    out.mkdir(parents=True, exist_ok=True)
    labels = out / "labels"
    labels.mkdir(exist_ok=True)
    for path in (root / "Dataset/annotated/mask").rglob("*.mrk.json"):
        case = path.name.split("_", 1)[0]
        target = labels / f"{case}__{path.name}"
        if target.exists() and target.read_bytes() != path.read_bytes():
            raise ValueError("ambiguous label")
        shutil.copyfile(path, target)
    files = sorted((root / "Dataset/annotated/image").rglob("*.dcm"))
    if not files or not label_files(labels):
        raise ValueError("no DICOM or labels")
    listing = out / "listing.json"
    if not listing.exists():
        rows = []
        for index, path in enumerate(files, 1):
            name = path.relative_to(root).as_posix()
            if not CASE.fullmatch(name):
                raise ValueError("unexpected DICOM layout")
            raw = path.read_bytes()
            rows.append([name, 0, 0, len(raw), 0, zlib.crc32(raw)])
            if index % 500 == 0 or index == len(files):
                print(
                    f"Integrity scan {index}/{len(files)} ({100 * index / len(files):.1f}%)",
                    flush=True,
                )
        listing.write_text(json.dumps(rows), encoding="utf-8")
    calculated = build(listing, labels)
    expected = json.loads(split.read_text(encoding="utf-8"))
    if calculated != expected:
        raise ValueError(
            "local data split/duplicates differ from fixed manifest; review required"
        )
    print("Fixed split and duplicate groups verified", expected["persons"], flush=True)
    prepared = out / "prepared"
    prepared.mkdir(exist_ok=True)
    wanted = [
        name
        for name, row in expected["cases"].items()
        if row["used"] and row["split"] in ("train", "validation")
    ]
    for name in wanted:
        # Existing exporter emits case keys. The console only needs anonymous counts.
        with contextlib.redirect_stdout(io.StringIO()):
            export(
                root,
                listing,
                labels,
                split,
                prepared,
                [expected["cases"][name]["split"]],
                [name],
            )
        prepared_count = len(list(prepared.glob("*.npz")))
        print(
            f"Prepared {prepared_count}/{len(wanted)} cases",
            flush=True,
        )
        if prepared_count == len(wanted):
            break
    print("Preparation complete; test and calibration remain excluded", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("split", type=Path)
    args = parser.parse_args()
    main(args.root, args.out, args.split)
