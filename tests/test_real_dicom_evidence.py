"""#49 B-T03: real-DICOM unit evidence, the reconstruction-diameter cross-check and the benchmark script."""

import json
import unittest

from pydicom.data import get_testdata_file

from dicom_input import read_dicom
from experiments import performance_benchmark, real_dicom_evidence
from measurement_tools import calibration_from_metadata, measure_annotation
import tests.test_dicom_input as samples

HAS_TESTDATA = all(get_testdata_file(name) for name in real_dicom_evidence.FILES)


def ct(diameter=None, spacing=(0.5, 0.5)):
    def change(ds):
        ds.PixelSpacing = list(spacing)
        if diameter is not None:
            ds.ReconstructionDiameter = diameter
    imported = read_dicom("ct.dcm", samples.rewrite(samples.sample("ct_phantom.dcm"), change))
    ref = {"schema": "pacs_source_ref_v1", "owner_uid": "u", "project_id": "p", "patient_issuer": "i",
           "patient_id": "x", "study_id": "2.25.1", "series_id": "2.25.2", "object_id": "2.25.3",
           "source_id": imported.source_id, "file_format": "DICOM", "frame_index": 0,
           "width": imported.columns, "height": imported.rows, "coordinate_space": "exif_transposed_original_pixels_v1"}
    return imported, ref


class ReconstructionDiameterTests(unittest.TestCase):
    def test_matching_diameter_keeps_verified_and_is_recorded(self):
        imported, ref = ct(diameter=128.0)                       # 256 x 0.5 mm = 128 mm
        calibration = calibration_from_metadata(ref, imported.pixel_geometry)
        self.assertEqual(calibration["status"], "verified")
        self.assertEqual(calibration["evidence"]["attributes"]["reconstruction_diameter_mm"], 128.0)

    def test_tolerance_is_one_percent(self):
        # Field 128 mm; allowed when |128 - diameter| <= 1 % of the diameter.
        for diameter, status in ((128.0 * 1.009, "verified"), (128.0 * 0.991, "verified"),
                                 (128.0 * 1.02, "unverified"), (128.0 * 0.98, "unverified"),
                                 (128.0 * 4, "unverified"), (32.0, "unverified")):
            with self.subTest(diameter=diameter):
                imported, ref = ct(diameter=diameter)
                calibration = calibration_from_metadata(ref, imported.pixel_geometry)
                self.assertEqual(calibration["status"], status)
                if status == "unverified":
                    self.assertEqual(calibration["reason"], "pixel_spacing_inconsistent_with_reconstruction_diameter")
                    self.assertIsNone(measure_annotation(ref, {"kind": "line", "points": [[0, 0], [9, 0]]},
                                                         calibration)["physical_value"])

    def test_absent_diameter_keeps_the_second_round_rule(self):
        imported, ref = ct()
        calibration = calibration_from_metadata(ref, imported.pixel_geometry)
        self.assertEqual(calibration["status"], "verified")
        self.assertNotIn("reconstruction_diameter_mm", calibration["evidence"]["attributes"])
        self.assertIsNone(imported.pixel_geometry["reconstruction_diameter_mm"])


@unittest.skipUnless(HAS_TESTDATA, "pydicom test data files are not installed")
class RealDicomEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.files = {item["file"]: item for item in real_dicom_evidence.build()["files"]}

    def test_resized_ct_small_is_caught_by_the_diameter_check(self):
        ct_small = self.files["CT_small.dcm"]
        self.assertAlmostEqual(ct_small["diameter_ratio"], 4.0, places=5)
        self.assertEqual((ct_small["calibration_status"], ct_small["calibration_reason"]),
                         ("unverified", "pixel_spacing_inconsistent_with_reconstruction_diameter"))
        self.assertIsNone(ct_small["line_mm"])

    def test_real_mr_lengths_follow_the_spacing_tags(self):
        for name, width_mm in (("MR2_J2KR.dcm", 200.000512), ("MR_small.dcm", 20.0)):
            with self.subTest(name=name):
                item = self.files[name]
                self.assertEqual(item["calibration_status"], "verified")
                self.assertAlmostEqual(item["field_of_view_mm"], width_mm, places=6)
                self.assertTrue(item["line_matches_tags"])

    def test_committed_evidence_matches_the_script(self):
        committed = json.loads(real_dicom_evidence.OUTPUT.read_text(encoding="utf-8"))
        self.assertEqual(committed, json.loads(json.dumps(real_dicom_evidence.build())))
        # No patient field is written, and no patient value of the source files appears.
        import pydicom
        keys = {key for item in committed["files"] for key in item}
        self.assertFalse([key for key in keys if "patient" in key.lower()])
        text = real_dicom_evidence.OUTPUT.read_text(encoding="utf-8")
        for name in real_dicom_evidence.FILES:
            ds = pydicom.dcmread(get_testdata_file(name), stop_before_pixels=True)
            for value in (str(ds.get("PatientName", "")), str(ds.get("PatientID", ""))):
                if value.strip():
                    self.assertNotIn(value, text)


class BenchmarkScriptTests(unittest.TestCase):
    def test_quick_run_covers_every_operation_without_timing_assertions(self):
        report = performance_benchmark.run(quick=True)
        operations = {row["operation"] for row in report["results"]}
        for expected in ("read_dicom", "apply_auto_window", "line_profile diagonal", "measure_annotation",
                         "compare_roi full", "anonymize_dicom", "read_dicom_frame (last frame)", "build_volume",
                         "orthogonal_slice coronal", "surface_points (threshold 200 HU)"):
            self.assertIn(expected, operations)
        for row in report["results"]:
            self.assertGreaterEqual(row["median_ms"], 0)
            self.assertGreaterEqual(row["peak_mib"], 0)
        self.assertTrue(report["environment"]["quick"])
        committed = json.loads(performance_benchmark.OUTPUT.read_text(encoding="utf-8"))
        self.assertFalse(committed["environment"]["quick"])
        self.assertEqual({row["operation"] for row in committed["results"]}, operations)


if __name__ == "__main__":
    unittest.main()
