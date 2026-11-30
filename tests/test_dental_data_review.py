"""Offline A audit boundaries using synthetic images only."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from tests.test_mpr_volume import AXIAL, series
from verification.dental.review_local_roi import dicom_geometry, review_case, roi_lps


class DentalAuditTests(unittest.TestCase):
    def test_synthetic_ras_and_lps_describe_the_same_physical_box(self):
        root = Path(__file__).resolve().parents[1] / "docs/dental/examples"
        inputs = [json.loads((root / name).read_text())["markups"][0] for name in (
            "synthetic-roi-ras.mrk.json", "synthetic-roi-lps.mrk.json")]
        for left, right in zip(roi_lps(inputs[0]), roi_lps(inputs[1])):
            np.testing.assert_allclose(left, right)
        for field, value in (("coordinateSystem", None), ("coordinateUnits", None),
                             ("coordinateUnits", "um"), ("size", [1, 0, 1]),
                             ("center", [float("nan"), 0, 0]),
                             ("orientation", [1, 0, 0, 0, 1, 0, 0, 0, -1])):
            with self.subTest(field=field, value=value):
                bad = deepcopy(inputs[0])
                bad[field] = value
                with self.assertRaises(ValueError):
                    roi_lps(bad)

    def test_missing_or_unreadable_input_never_becomes_a_success(self):
        with tempfile.TemporaryDirectory() as temp:
            result = review_case(Path(temp), "A-01")
            self.assertEqual(result["status"], "not_verified")
            self.assertNotIn(temp, json.dumps(result))

    def test_real_dicom_headers_are_sorted_by_position_and_mixed_sources_are_rejected(self):
        images = series(count=3, rows=8, columns=9, orientation=AXIAL, markers={})[0]
        with tempfile.TemporaryDirectory() as temp:
            files = []
            for i, image in enumerate(images):
                path = Path(temp) / f"{i}.dcm"
                path.write_bytes(image.original_bytes)
                files.append(path)
            affine, dimensions, references = dicom_geometry(files)
            reverse_affine, _, _ = dicom_geometry(list(reversed(files)))
            np.testing.assert_allclose(affine, reverse_affine)
            self.assertEqual(dimensions.tolist(), [9, 8, 3])
            self.assertTrue(references["FrameOfReferenceUID_present"])
            # A missing frame-of-reference UID remains unknown, while geometry is auditable.
            from pydicom import dcmread
            for file in files:
                ds = dcmread(file)
                del ds.FrameOfReferenceUID
                ds.save_as(file, enforce_file_format=True)
            _, _, missing = dicom_geometry(files)
            self.assertFalse(missing["FrameOfReferenceUID_present"])
            other = series(count=2, rows=8, columns=9, orientation=AXIAL, markers={})[0][0]
            path = Path(temp) / "other.dcm"
            path.write_bytes(other.original_bytes)
            # Make the reference mismatch explicit rather than relying on fixture random IDs.
            ds = dcmread(path)
            ds.SeriesInstanceUID = "2.25.9988776655"
            ds.save_as(path, enforce_file_format=True)
            with self.assertRaisesRegex(ValueError, "mixed_dicom_references"):
                dicom_geometry([*files, path])


if __name__ == "__main__":
    unittest.main()
