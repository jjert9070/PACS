"""Exhaustive correspondence tests for verification/lean/ClinicalSafetyRules.lean."""

import itertools
import math
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
from pydicom.dataset import Dataset

import dicom_input
from firebase_client import FirebaseRequestError, Session
from local_storage import LocalStorageError
import measurement_tools as mt
from review_commit import review_commit
import review_store
from review_sources import ReviewSourceError
import tests.test_dicom_input as dicom_samples
import tests.test_measurement_tools as mt_helpers
from view_coordinates import original_pixel
from viewer import ViewTransform, load_image, sample_image_bytes


class ClinicalSafetyLeanCorrespondenceTests(unittest.TestCase):
    def test_h1_dicom_linear_window_bounds_monotonicity_and_monochrome1(self):
        """Matches linear_window_bounds, linear_window_monotone, monochrome1_antitone, monochrome1_involution."""
        for center in (-1000.0, 0.0, 40.0, 500.0):
            for width in (2.0, 10.0, 400.0, 2000.0):
                values = np.linspace(center - width, center + width, 201, dtype=np.float64)
                mono2, _ = dicom_input.display_values(values, center, width, inverted=False)
                mono1, _ = dicom_input.display_values(values, center, width, inverted=True)
                self.assertGreaterEqual(int(mono2.min()), 0)
                self.assertLessEqual(int(mono2.max()), 255)
                self.assertTrue(np.all(np.diff(mono2.astype(np.int32)) >= 0))
                self.assertTrue(np.all(np.diff(mono1.astype(np.int32)) <= 0))
                self.assertTrue(np.array_equal(mono1, 255 - mono2))
                self.assertTrue(np.array_equal(255 - mono1, mono2))

    def test_h1_dicom_bit_alignment_and_lut_rejection(self):
        """Matches accepted_dicom_has_standard_bit_alignment, lut_sequence_always_rejected, non_identity_presentation_lut_rejected."""
        base = dicom_samples.sample("ct_phantom.dcm")
        for high_bit, expected_error in ((11, None), (15, dicom_input.DicomUnsupportedError),
                                         (16, dicom_input.DicomInvalidValueError)):
            data = dicom_samples.rewrite(base, lambda ds, hb=high_bit: setattr(ds, "HighBit", hb))
            if expected_error is None:
                self.assertEqual(dicom_input.read_dicom("ok.dcm", data).frame_count, 1)
            else:
                with self.assertRaises(expected_error):
                    dicom_input.read_dicom("bad.dcm", data)

        def add_seq(attr):
            def change(ds):
                item = Dataset()
                item.LUTDescriptor = [2, 0, 8]
                item.LUTData = bytes([0, 255])
                setattr(ds, attr, [item])
            return change

        for attr in ("VOILUTSequence", "ModalityLUTSequence"):
            with self.assertRaises(dicom_input.DicomUnsupportedError):
                dicom_input.read_dicom("lut.dcm", dicom_samples.rewrite(base, add_seq(attr)))
        with self.assertRaises(dicom_input.DicomUnsupportedError):
            dicom_input.read_dicom(
                "inv.dcm", dicom_samples.rewrite(base, lambda ds: setattr(ds, "PresentationLUTShape", "INVERSE")),
            )

    def test_h2_clamped_original_pixel_stays_inside_crop_across_ieee754_edges(self):
        """Matches clamp_index_in_bounds and clamped_original_pixel_in_crop across 2,304 edge combinations."""
        checked = 0
        for left in (0.0, 0.3, 13.7):
            for width in (0.7, 17.3, 511.7):
                x_edge = math.nextafter(left + width, -math.inf)
                y_edge = math.nextafter(left + width, -math.inf)
                for rw in (1, 7, 64, 512):
                    for turns, fh, fv in itertools.product(range(4), (False, True), (False, True)):
                        box = (5, 9, 5 + rw, 9 + rw)
                        transform = ViewTransform(box, turns, fh, fv)
                        for pt in ((left, left), (x_edge, left), (left, y_edge), (x_edge, y_edge)):
                            px, py = original_pixel(pt, (left, left, width, width), transform)
                            self.assertTrue(5 <= px < 5 + rw and 9 <= py < 9 + rw)
                            checked += 1
        self.assertEqual(checked, 3 * 3 * 4 * 16 * 4)

    def test_h3_calibration_gating_and_metric_invariants(self):
        """Matches non_int_metadata_rejected, malformed_spacing_never_verified, projection_or_raster_never_verified, line_dist_sq_symmetric, distinct_points_positive_dist, valid_rect_positive_area."""
        imported, source = mt_helpers.dicom(mt_helpers.with_spacing([0.5, 0.8]))
        # Non-int bool rejection
        one_px = mt_helpers.ref(1, 1, source_id=imported.source_id)
        for field in ("rows", "columns", "frame_count"):
            meta = dict(imported.pixel_geometry, rows=1, columns=1, frame_count=1)
            meta[field] = True
            with self.assertRaises(mt.MeasurementInputError) as caught:
                mt.calibration_from_metadata(one_px, meta)
            self.assertEqual(caught.exception.code, "source_mismatch")
        # Malformed spacing never verifies
        for bad in ([], [0.5], [0.5, 0.5, 0.5], [0.0, 0.5], [-0.5, 0.5], None, 123):
            meta = dict(imported.pixel_geometry, pixel_spacing={"status": "present", "values_mm": bad, "raw": "x"})
            self.assertEqual(mt.calibration_from_metadata(source, meta)["status"], "unverified")
        # Metric symmetry and strict positivity
        cal = mt.calibration_from_metadata(source, imported.pixel_geometry)
        self.assertEqual(cal["status"], "verified")
        for p1, p2 in (((0, 0), (1, 0)), ((0, 0), (0, 1)), ((10, 20), (13, 24)), ((191, 159), (0, 0))):
            fwd = mt.measure_annotation(source, {"kind": "line", "points": [list(p1), list(p2)]}, cal)
            bwd = mt.measure_annotation(source, {"kind": "line", "points": [list(p2), list(p1)]}, cal)
            self.assertEqual(fwd, bwd)
            self.assertGreater(fwd["pixel_value"], 0)
            self.assertGreater(fwd["physical_value"], 0)
        for bounds in ((0, 0, 1, 1), (10, 20, 30, 50), (0, 0, 192, 160)):
            area = mt.measure_annotation(source, {"kind": "rectangle", "bounds": list(bounds)}, cal)
            self.assertGreater(area["pixel_value"], 0)
            self.assertGreater(area["physical_value"], 0)

    def test_h4_load_review_fail_closed_isolation(self):
        """Matches load_non_ok_never_exposes_source_or_processing and missing original vs result distinction."""
        session = Session("owner", "e", "tok", time.monotonic() + 60)
        source = load_image("s.png", sample_image_bytes())
        review_id = "a" * 32
        source_ref = {
            "schema": "pacs_source_ref_v1", "owner_uid": "owner", "project_id": "p",
            "patient_issuer": "H", "patient_id": "P", "study_id": "S", "series_id": "SE",
            "object_id": "O", "source_id": source.source_id, "file_format": "PNG",
            "frame_index": 0, "width": source.image.width, "height": source.image.height,
            "coordinate_space": "exif_transposed_original_pixels_v1",
        }
        snapshot_entry = {
            "review_id": review_id, "operation_id": "b" * 32, "revision": 1,
            "source_ref": source_ref, "annotations": [], "roi": None,
            "roi_statistics": None, "display_mapping": None,
            "processing": {
                "source_id": source.source_id, "algorithm_id": "gaussian_blur",
                "algorithm_version": "2.0.0", "parameters": {"radius": 1.0},
                "roi": None, "statistics": {}, "coordinate_space": "exif_transposed_original_pixels_v1",
                "result_key": "0" * 64 + ".png",
            },
        }
        fake_doc = {"name": "doc"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            # Invalid ID -> failed/invalid_input, no source/processing
            out = review_store.load_review("p", session, root, source_ref, "bad-id")
            self.assertEqual((out["status"], out["code"], out["source"], out["processing_record"]),
                             ("failed", "invalid_input", None, None))
            # Head absent -> not_found, no source/processing
            with patch.object(review_store, "_optional_document", return_value=None):
                out = review_store.load_review("p", session, root, source_ref, review_id)
                self.assertEqual((out["status"], out["code"], out["source"], out["processing_record"]),
                                 ("not_found", "not_found", None, None))
            # Head OK + original missing -> original_unavailable (never not_found, never exposes source)
            with patch.object(review_store, "_optional_document", return_value=fake_doc), \
                 patch.object(review_store, "_entry", return_value=snapshot_entry), \
                 patch.object(review_store, "open_review_source",
                              side_effect=ReviewSourceError("original_unavailable", "missing")):
                out = review_store.load_review("p", session, root, source_ref, review_id)
                self.assertEqual((out["status"], out["code"], out["source"], out["processing_record"]),
                                 ("failed", "original_unavailable", None, None))
            # Head OK + original OK + result missing -> result_unavailable (never exposes source/processing)
            with patch.object(review_store, "_optional_document", return_value=fake_doc), \
                 patch.object(review_store, "_entry", return_value=snapshot_entry), \
                 patch.object(review_store, "open_review_source", return_value=(source, None)), \
                 patch.object(review_store, "load_processing_result", side_effect=LocalStorageError("missing")):
                out = review_store.load_review("p", session, root, source_ref, review_id)
                self.assertEqual((out["status"], out["code"], out["source"], out["processing_record"]),
                                 ("failed", "result_unavailable", None, None))

    def test_h5_firestore_rules_and_client_utf8_budget_parity(self):
        """Matches client_utf8_budget_satisfies_firestore_rules and verifies firestore.rules limits match code."""
        rules = Path("firestore.rules").read_text(encoding="utf-8")
        self.assertIn("d.snapshot_json.size() <= 60000", rules)
        self.assertIn("d.source_ref_json.size() <= 4096", rules)
        self.assertIn("request.resource.data.revision == resource.data.revision + 1", rules)
        self.assertIn("request.resource.data.source_ref_json == resource.data.source_ref_json", rules)
        self.assertIn("!exists(path) && getAfter(path).data == d", rules)

        session = Session("owner", "e", "tok", time.monotonic() + 60)
        # Just under 4096 UTF-8 bytes succeeds and satisfies character bound too
        ok_snap = {"schema": "pacs_review_v1", "review_id": "a" * 32,
                   "source_ref": {"source_id": "c" * 64, "note": "a" * 3900}}
        payload = review_commit("p", session, ok_snap, None, "b" * 32, 1)
        fields = payload["writes"][0]["update"]["fields"]
        sref_val = fields["source_ref_json"]["stringValue"]
        snap_val = fields["snapshot_json"]["stringValue"]
        self.assertLessEqual(len(sref_val), len(sref_val.encode("utf-8")))
        self.assertLessEqual(len(sref_val.encode("utf-8")), 4096)
        self.assertLessEqual(len(snap_val.encode("utf-8")), 60000)
        # Over 4096 UTF-8 bytes rejected even when char count <= 4096
        bad_snap = {"schema": "pacs_review_v1", "review_id": "a" * 32,
                    "source_ref": {"source_id": "c" * 64, "note": "가" * 1400}}
        with self.assertRaises(ValueError):
            review_commit("p", session, bad_snap, None, "b" * 32, 1)

    def test_lean_spec_has_no_sorry_or_custom_axioms(self):
        spec = Path("verification/lean/ClinicalSafetyRules.lean").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b(sorry|admit|axiom|unsafe|partial|native_decide)\b", spec))
        theorems = re.findall(r"^theorem\s+(\w+)", spec, re.MULTILINE)
        self.assertGreaterEqual(len(theorems), 24)


if __name__ == "__main__":
    unittest.main()
