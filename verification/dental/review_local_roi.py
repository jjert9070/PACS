"""Read-only A data audit. Reports checks, never patient names, UIDs or ROI coordinates.

This offline tool does not define B/C contracts or establish annotation ownership.
"""
import argparse
import itertools
import json
from pathlib import Path

import numpy as np
from pydicom import dcmread


def roi_lps(markup):
    if markup.get("type") != "ROI" or markup.get("roiType") != "Box":
        raise ValueError("unsupported_roi_type")
    if markup.get("coordinateUnits") not in ("mm", ["mm", "UCUM", "millimeter"]):
        raise ValueError("unit_not_explicit_mm")
    system = markup.get("coordinateSystem")
    if system not in ("LPS", "RAS"):
        raise ValueError("coordinate_system_not_explicit")
    center = np.asarray(markup.get("center"), dtype=float)
    size = np.asarray(markup.get("size"), dtype=float)
    axes = np.asarray(markup.get("orientation"), dtype=float)
    if center.shape != (3,) or size.shape != (3,) or axes.shape != (9,):
        raise ValueError("invalid_roi_shape")
    axes = axes.reshape(3, 3)
    if not all(np.isfinite(a).all() for a in (center, size, axes)) or np.any(size <= 0):
        raise ValueError("invalid_roi_numbers")
    if not np.allclose(axes.T @ axes, np.eye(3), atol=1e-5) or not np.isclose(np.linalg.det(axes), 1, atol=1e-5):
        raise ValueError("invalid_roi_axes")
    if system == "RAS":
        flip = np.diag([-1, -1, 1])
        center, axes = flip @ center, flip @ axes
    return center, size, axes


def dicom_geometry(files):
    headers = [dcmread(str(path), stop_before_pixels=True) for path in files]
    if len(headers) < 2:
        raise ValueError("insufficient_slices")
    first = headers[0]
    references = {}
    for name in ("StudyInstanceUID", "SeriesInstanceUID", "FrameOfReferenceUID"):
        values = [str(getattr(h, name, "")) for h in headers]
        references[name + "_present"] = all(values)
        if not all(values) and name != "FrameOfReferenceUID":
            raise ValueError("missing_dicom_reference")
        if len({value for value in values if value}) > 1:
            raise ValueError("mixed_dicom_references")
    for name in ("PatientID", "IssuerOfPatientID"):
        references[name + "_present"] = all(bool(str(getattr(h, name, ""))) for h in headers)
    orientation = np.asarray(first.ImageOrientationPatient, dtype=float)
    spacing = np.asarray(first.PixelSpacing, dtype=float)
    if orientation.shape != (6,) or spacing.shape != (2,) or not np.isfinite(spacing).all() or np.any(spacing <= 0):
        raise ValueError("invalid_dicom_geometry")
    col, row = orientation[:3], orientation[3:]
    normal = np.cross(col, row)
    basis = np.column_stack((col, row, normal))
    if not np.isfinite(basis).all() or not np.allclose(basis.T @ basis, np.eye(3), atol=1e-5):
        raise ValueError("invalid_dicom_axes")
    for h in headers:
        if (h.Rows, h.Columns) != (first.Rows, first.Columns) or not np.allclose(h.ImageOrientationPatient, orientation, atol=1e-5) or not np.allclose(h.PixelSpacing, spacing, atol=1e-5):
            raise ValueError("inconsistent_slice_geometry")
    positions = np.asarray([h.ImagePositionPatient for h in headers], dtype=float)
    if positions.shape != (len(headers), 3) or not np.isfinite(positions).all():
        raise ValueError("invalid_slice_positions")
    positions = positions[np.argsort(positions @ normal)]
    gaps = np.diff(positions @ normal)
    # Rounded DICOM decimal positions can alternate between two gap spellings.
    # Use the measured end-to-end extent so quantization does not accumulate drift.
    step = float((positions[-1] @ normal - positions[0] @ normal) / (len(headers) - 1))
    if step <= 0 or not np.allclose(gaps, step, atol=1e-3, rtol=1e-4):
        raise ValueError("irregular_slice_spacing")
    expected = positions[0] + np.arange(len(headers))[:, None] * step * normal
    if not np.allclose(positions, expected, atol=1e-3):
        raise ValueError("slice_shear_requires_review")
    affine = np.eye(4)
    affine[:3, :3] = np.column_stack((col * spacing[1], row * spacing[0], normal * step))
    affine[:3, 3] = positions[0]
    return affine, np.array([first.Columns, first.Rows, len(headers)]), references


def review_case(folder, alias):
    result = {"alias": alias, "status": "not_verified", "slicer_review": "not_performed_by_this_tool"}
    try:
        document = json.loads((folder / "roi.mrk.json").read_text(encoding="utf-8"))
        markups = document["markups"]
        if len(markups) != 1:
            raise ValueError("expected_one_roi_for_this_review")
        center, size, axes = roi_lps(markups[0])
        files = sorted(folder.glob("*.dcm"))
        result.update(dicom_count=len(files), coordinate_system=markups[0]["coordinateSystem"],
                      units="mm", center_size_finite=True, positive_size=True,
                      orientation_orthonormal=True)
        affine, dimensions, references = dicom_geometry(files)
        corners = np.array([center + axes @ (np.array(s) * size / 2) for s in itertools.product((-1, 1), repeat=3)])
        ijk = (np.linalg.inv(affine) @ np.column_stack((corners, np.ones(8))).T).T[:, :3]
        inside = bool(np.all(ijk >= -0.5) and np.all(ijk <= dimensions - 0.5))
        result.update(
            status="geometry_consistent" if inside else "roi_outside_volume",
            dicom_count=len(files), dimensions=dimensions.tolist(),
            coordinate_system=markups[0]["coordinateSystem"], units="mm",
            center_size_finite=True, positive_size=True, orientation_orthonormal=True,
            dicom_series_consistent=True, dicom_reference_presence=references,
            roi_corners_inside_volume=inside,
            annotation_source_reference="folder_pairing_only_no_explicit_dicom_uid",
        )
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        # Detailed paths/metadata stay local; failed reads never become successful checks.
        result.update(status="not_verified", reason="read_or_geometry_validation_failed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Local review folder outside Git")
    parser.add_argument("--output", type=Path, required=True, help="Redacted JSON report")
    args = parser.parse_args()
    results = [review_case(args.root / f"A-{n:02d}", f"A-{n:02d}") for n in range(1, 4)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"actual_public_dataset": True, "cases": results}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    if any(row["status"] != "geometry_consistent" for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
