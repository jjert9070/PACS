"""#49 B-T03: physical-unit evidence on real (de-identified) DICOM files shipped with pydicom.

The files are read from the installed pydicom package (pydicom.data); nothing is copied into this
repository. B's reader requires IssuerOfPatientID, which these files lack, so an in-memory copy gets
the test value "PYDICOM-TESTDATA"; pixels and every geometry tag are unchanged. Only numbers and
file hashes are written (no patient names or IDs).

Run: uv run --locked python experiments/real_dicom_evidence.py
"""

from hashlib import sha256
from io import BytesIO
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pydicom  # noqa: E402
from pydicom.data import get_testdata_file  # noqa: E402
from pydicom.filewriter import dcmwrite  # noqa: E402

from dicom_input import read_dicom  # noqa: E402
from measurement_tools import calibration_from_metadata, measure_annotation  # noqa: E402

OUTPUT = ROOT / "docs" / "image-processing" / "results" / "real_dicom_evidence.json"
FILES = ("CT_small.dcm", "MR_small.dcm", "MR2_J2KR.dcm")
TEST_ISSUER = "PYDICOM-TESTDATA"


def _with_issuer(data: bytes) -> bytes:
    ds = pydicom.dcmread(BytesIO(data))
    ds.IssuerOfPatientID = TEST_ISSUER
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue()


def evidence(name: str) -> dict:
    path = get_testdata_file(name)
    if path is None:
        return {"file": name, "available": False}
    original = Path(path).read_bytes()
    imported = read_dicom(name, _with_issuer(original))
    ref = {"schema": "pacs_source_ref_v1", "owner_uid": "evidence", "project_id": "evidence",
           "patient_issuer": TEST_ISSUER, "patient_id": "evidence", "study_id": imported.study_uid,
           "series_id": imported.series_uid, "object_id": imported.sop_uid, "source_id": imported.source_id,
           "file_format": "DICOM", "frame_index": 0, "width": imported.columns, "height": imported.rows,
           "coordinate_space": "exif_transposed_original_pixels_v1"}
    calibration = calibration_from_metadata(ref, imported.pixel_geometry)
    middle = imported.rows // 2
    line = {"kind": "line", "points": [[0, middle], [imported.columns - 1, middle]]}
    result = measure_annotation(ref, line, calibration)
    spacing = imported.pixel_geometry["pixel_spacing"]["values_mm"]
    diameter = imported.pixel_geometry["reconstruction_diameter_mm"]
    field_mm = imported.columns * spacing[1] if spacing else None
    expected_line_mm = (imported.columns - 1) * spacing[1] if spacing else None
    return {
        "file": name,
        "available": True,
        "source": f"pydicom {pydicom.__version__} test data (pydicom.data.get_testdata_file)",
        "original_sha256": sha256(original).hexdigest(),
        "modality": imported.modality,
        "transfer_syntax": imported.transfer_syntax_uid,
        "rows": imported.rows,
        "columns": imported.columns,
        "pixel_spacing_mm": spacing,
        "reconstruction_diameter_mm": diameter,
        "field_of_view_mm": field_mm,
        "diameter_ratio": (diameter / field_mm) if diameter and field_mm else None,
        "calibration_status": calibration["status"],
        "calibration_reason": calibration["reason"],
        "line_pixels": result["pixel_value"],
        "line_mm": result["physical_value"],
        "expected_line_mm_from_tags": expected_line_mm,
        "line_matches_tags": (result["physical_value"] is not None
                              and math.isclose(result["physical_value"], expected_line_mm, rel_tol=1e-9)),
    }


def build() -> dict:
    return {
        "note": ("Real de-identified DICOM shipped with pydicom. IssuerOfPatientID was added in memory only "
                 f"('{TEST_ISSUER}'). The horizontal line runs across the middle row from the first to the last "
                 "column centre, so the tag-based expectation is (columns - 1) x column spacing."),
        "files": [evidence(name) for name in FILES],
    }


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
