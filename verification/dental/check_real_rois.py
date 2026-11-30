"""Run the B code (#81) on the real expert ROIs and write a redacted summary: counts and error sizes only.

uv run --locked python -m verification.dental.check_real_rois ARCHIVE LISTING LABEL_FOLDER OUTPUT.json
No coordinates, UIDs, file names or pixels are written. Labels are tied to images by the dataset's folder names.
"""

from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import sys

import numpy as np

from ml_training.archive import Archive, label_files
from ml_training.dental_data import SliceDetection, box_iou, merge_slices, slice_labels
from ml_training.prepare import load_case
from plugins.contracts import ContractError, SpatialFinding, placement, require_same_source, volume_snapshot_id
from plugins.dental_measurement.measurement import measure
from plugins.dental_measurement.roi_json import read_slicer_rois


def independent_corners(markup):
    """Same box by plain matrix algebra, without the B reader."""
    axes = np.array(markup["orientation"], float).reshape(3, 3)
    signs = np.array([[a, b, c] for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)], float)
    return np.array(markup["center"], float) + (signs * np.array(markup["size"], float) / 2) @ axes.T


def as_ras(document):
    copy = json.loads(json.dumps(document))
    markup = copy["markups"][0]
    markup["coordinateSystem"] = "RAS"
    markup["center"] = [-markup["center"][0], -markup["center"][1], markup["center"][2]]
    markup["orientation"] = [-v if n < 6 else v for n, v in enumerate(markup["orientation"])]
    return json.dumps(copy)


def sorted_corners(points):
    return np.array(sorted(np.round(points, 6).tolist()))


def main(archive_path, listing, label_folder, output):
    archive, labels = Archive(archive_path, listing), label_files(label_folder)
    count: Counter = Counter()
    worst: Counter = Counter()
    sizes, tilts, ious, size_errors = [], [], [], []
    boxes = {}
    for case, files in labels.items():
        for region, path in files:
            text = path.read_text(encoding="utf-8")
            document = json.loads(text)
            (box,), (ras,) = read_slicer_rois(text), read_slicer_rois(as_ras(document))
            count["roi_json_read"] += 1
            worst["reader_vs_matrix_mm"] = max(worst["reader_vs_matrix_mm"], float(np.abs(
                sorted_corners(box.corners()) - sorted_corners(independent_corners(document["markups"][0]))).max()))
            worst["lps_vs_ras_copy_mm"] = max(worst["lps_vs_ras_copy_mm"],
                                              float(np.abs(box.corners() - ras.corners()).max()))
            axes = np.array(box.axes_lps)
            worst["axes_error"] = max(worst["axes_error"], float(np.abs(axes @ axes.T - np.eye(3)).max()))
            count["right_handed" if np.linalg.det(axes) > 0 else "left_handed"] += 1
            tilts.append(float(np.degrees(np.arccos(min(1.0, np.abs(axes).max(axis=1).min())))))
            sizes.append(box.size_mm)
            boxes.setdefault(case, []).append((region, box))
    previous = None
    checked = []
    for case in archive.cases:
        try:
            item = load_case(archive, case, factor=2)
        except ValueError as error:
            count["case_rejected: " + str(error)] += 1
            continue
        checked.append(case)
        count["case_loaded"] += 1
        count["vendor_" + archive.vendor[case]] += 1
        count["over_64M_voxels"] += int(np.prod(item.full_shape) > 64_000_000)
        for note in item.notes:
            count[note] += 1
        volume, snapshot = item.volume, volume_snapshot_id(item.volume)
        worst["half_voxel_origin_mm"] = max(worst["half_voxel_origin_mm"], float(np.abs(
            volume.affine() @ [1, 2, 3, 1] - item.full_affine @ [2.5, 4.5, 6.5, 1]).max()))
        for number, (region, box) in enumerate(boxes.get(case, [])):
            found = SpatialFinding(f"{case}-{number}", volume.series_uid, volume.frame_of_reference_uid, snapshot,
                                   box.center_mm, box.size_mm, box.axes_lps, "expert_label", region)
            require_same_source(found, volume)
            count["roi_" + placement(box, volume)] += 1
            index = (np.column_stack((box.corners(), np.ones(8))) @ np.linalg.inv(item.full_affine).T)[:, :3]
            inside = (index >= -0.5).all() and (index <= np.array(item.full_shape) - 0.5).all()
            count["roi_inside_original" if inside else "roi_not_inside_original"] += 1
            worst["measured_vs_json_mm"] = max(worst["measured_vs_json_mm"], float(np.abs(
                np.array(measure(found).axis_lengths_mm) - box.size_mm).max()))
            if SpatialFinding.from_dict(json.loads(json.dumps(found.to_dict()))) != found:
                raise AssertionError("JSON round trip changed a finding")
            if previous is not None:
                try:
                    require_same_source(found, previous)
                    raise AssertionError("another patient's volume was accepted")
                except ContractError as error:
                    count["other_patient_rejected"] += error.code == "source_mismatch"
            merged = merge_slices([SliceDetection(k, r, 1.0) for k, r in slice_labels(box, volume).items()],
                                  volume, "label-round-trip")
            if len(merged) == 1:
                count["label_round_trip_one_box"] += 1
                ious.append(box_iou(merged[0].box, box))
                order = np.abs(np.array(merged[0].axes_lps) @ np.array(box.axes_lps).T).argmax(axis=1)
                size_errors.append(np.abs(np.array(merged[0].size_mm) - np.array(box.size_mm)[order]))
            else:
                count["label_round_trip_failed"] += 1
        previous = replace(volume, voxels=volume.voxels[:1])
    sizes_a, errors_a = np.array(sizes), np.array(size_errors)

    def spread(v):
        return [round(float(x), 3) for x in (np.min(v), np.median(v), np.max(v))]

    report = {
        "scope": "complete cases of a partial download" if len(archive.cases) < len(archive.all_cases) else "all cases",
        "patients_in_dataset": len(archive.all_cases), "patients_checked": len(checked),
        "counts": dict(sorted(count.items())), "largest_error": {k: float(f"{v:.3g}") for k, v in sorted(worst.items())},
        "roi_edge_mm_min_median_max": spread(sizes_a), "roi_tilt_deg_min_median_max": spread(tilts),
        "label_round_trip_iou_min_median_max": spread(ious), "label_round_trip_size_error_mm_min_median_max": spread(errors_a),
        "not_checked": ["anatomical correctness", "whether every gap is labelled", "parent transforms"],
    }
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:5]))
