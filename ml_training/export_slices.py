"""Write training inputs (uint8 volume + per-slice rectangles) for the separate training environment (#81).

uv run --locked python -m ml_training.export_slices ARCHIVE LISTING LABEL_FOLDER SPLIT.json OUT_FOLDER SPLIT_NAME...
Keep OUT_FOLDER outside Git. Test and calibration cases are exported only when they are named.
"""

import json
from pathlib import Path
import sys

import numpy as np

from ml_training.archive import Archive, label_files
from ml_training.dental_data import slice_labels
from ml_training.predictions import PREPROCESSING, to_u8
from ml_training.prepare import load_case
from plugins.contracts import volume_snapshot_id
from plugins.dental_measurement.roi_json import read_slicer_rois


def main(archive_path, listing, labels, split, out, names, case_names=None):
    archive, files = Archive(archive_path, listing), label_files(labels)
    cases = json.loads(split.read_text(encoding="utf-8"))["cases"]
    out.mkdir(parents=True, exist_ok=True)
    for case, row in cases.items():
        if case_names is not None and case not in case_names:
            continue
        target = out / f"{case}.npz"
        if (
            row["split"] not in names
            or not row["used"]
            or case not in archive.cases
            or target.exists()
        ):
            continue
        item = load_case(archive, case, 2)
        rects = []
        for number, (_, path) in enumerate(files[case]):
            box = read_slicer_rois(path.read_text(encoding="utf-8"))[0]
            rects += [
                (k, number, *rect) for k, rect in slice_labels(box, item.volume).items()
            ]
        np.savez_compressed(
            target,
            voxels=to_u8(item.volume.voxels),
            rects=np.array(rects, float),
            split=row["split"],
            vendor=row["vendor"],
            snapshot=volume_snapshot_id(item.volume),
            preprocessing=PREPROCESSING,
        )
        print(case, row["split"], item.volume.voxels.shape, len(rects), flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:6]), sys.argv[6:])
