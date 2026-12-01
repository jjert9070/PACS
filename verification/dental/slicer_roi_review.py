"""Independent Slicer DICOM/markups audit. Run with Slicer's --python-script.

Set PACS_CBCT_REVIEW_ROOT to the local, non-Git review directory and
PACS_CBCT_REVIEW_CASE to A-01, A-02 or A-03. Only redacted checks are reported.
"""
print("A_REVIEW_SCRIPT_STARTED", flush=True)
import itertools
import json
import os
from pathlib import Path
import sys

import numpy as np
import slicer
import vtk
from DICOMLib import DICOMUtils

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from verification.dental.review_local_roi import dicom_geometry, roi_lps


def main():
    root = Path(os.environ["PACS_CBCT_REVIEW_ROOT"])
    alias = os.environ["PACS_CBCT_REVIEW_CASE"]
    if alias not in {"A-01", "A-02", "A-03"}:
        raise ValueError("Invalid review alias")
    folder = root / alias
    document = json.loads((folder / "roi.mrk.json").read_text(encoding="utf-8"))
    center, size, axes = roi_lps(document["markups"][0])
    expected_affine, expected_dimensions, references = dicom_geometry(sorted(folder.glob("*.dcm")))
    slicer.mrmlScene.Clear(0)
    with DICOMUtils.TemporaryDICOMDatabase() as db:
        DICOMUtils.importDicom(str(folder), db)
        patients = db.patients()
        if len(patients) != 1:
            raise ValueError("Expected one DICOM patient in isolated case")
        ids = DICOMUtils.loadPatientByUID(patients[0])
    volumes = [slicer.mrmlScene.GetNodeByID(node_id) for node_id in ids]
    volumes = [node for node in volumes if node and node.IsA("vtkMRMLScalarVolumeNode")]
    if len(volumes) != 1:
        raise ValueError("Expected one scalar volume")
    volume = volumes[0]
    volume.SetName(alias + " original")
    roi = slicer.util.loadMarkups(str(folder / "roi.mrk.json"))
    roi.SetName(alias + " expert ROI")
    if roi.GetParentTransformNode() or volume.GetParentTransformNode():
        raise ValueError("Unexpected parent transform")
    flip = np.diag([-1, -1, 1])
    matrix = roi.GetObjectToWorldMatrix()
    roi_matrix = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in range(4)])
    center_error = float(np.max(np.abs(roi_matrix[:3, 3] - flip @ center)))
    size_error = float(np.max(np.abs(np.asarray(roi.GetSize()) - size)))
    axes_error = float(np.max(np.abs(roi_matrix[:3, :3] - flip @ axes)))
    ijk_to_ras_vtk = vtk.vtkMatrix4x4()
    volume.GetIJKToRASMatrix(ijk_to_ras_vtk)
    ijk_to_ras = np.array([[ijk_to_ras_vtk.GetElement(i, j) for j in range(4)] for i in range(4)])
    dimensions = np.array(volume.GetImageData().GetDimensions())
    # Readers may reverse slice order; compare physical corner sets rather than a signed K axis.
    signs = list(itertools.product((0, 1), repeat=3))
    slicer_corners = np.array([(ijk_to_ras @ np.r_[np.array(s) * (dimensions - 1), 1])[:3] for s in signs])
    expected_corners = np.array([flip @ (expected_affine @ np.r_[np.array(s) * (expected_dimensions - 1), 1])[:3] for s in signs])
    corner_error = float(max(min(np.linalg.norm(p-q) for q in expected_corners) for p in slicer_corners))
    result = {
        "alias": alias, "slicer_version": slicer.app.applicationVersion,
        "dicom_volume_count": len(volumes), "dimensions": dimensions.tolist(),
        "roi_center_max_error_mm": center_error, "roi_size_max_error_mm": size_error,
        "roi_axes_max_error": axes_error, "volume_corner_max_error_mm": corner_error,
        "parent_transform_present": False,
        "explicit_annotation_dicom_uid": False,
        "source_association": "folder_pairing_only",
        "dicom_reference_presence": references,
        "anatomical_label_accuracy": "not_evaluated",
    }
    result["status"] = "pass_spatial_comparison" if center_error < 1e-4 and size_error < 1e-4 and axes_error < 1e-5 and corner_error < 1e-3 else "spatial_mismatch"
    (folder / "slicer-review-redacted.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("A_REVIEW_RESULT " + json.dumps(result), flush=True)
    slicer.util.exit(0 if result["status"] == "pass_spatial_comparison" else 1)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    slicer.util.exit(1)
