"""Exhaustive BC v2 Lean correspondence and B25 save/reload preservation tests."""

from copy import deepcopy
from dataclasses import replace
from itertools import product
import unittest

from measurement_tools import (
    calibration_from_metadata,
    measure_annotation,
    synthetic_calibration,
)
from processing_compat import check_compatibility, processing_environment
from review_sources import open_review_context
from review_store import load_review, save_review
import test_review_store as store_tests


class LeanBCv2IntegrationTests(unittest.TestCase):
    def test_calibration_physical_unit_gating_matches_lean(self):
        fixture = store_tests.ReviewStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        args, ref = fixture.args, fixture.ref
        _, _, geometry = open_review_context(*args, ref)

        calibrations = [
            ("verified", synthetic_calibration(ref, row_spacing_mm=0.5, column_spacing_mm=0.8)),
            ("unverified", calibration_from_metadata(ref, geometry)),
            ("unsupported", calibration_from_metadata(dict(ref, file_format="PNG"), None)),
        ]
        geometries = [
            ("line", {"kind": "line", "points": [[10, 20], [13, 24]]}, "mm"),
            ("rectangle", {"kind": "rectangle", "bounds": [10, 20, 30, 50]}, "mm2"),
        ]
        for expected_status, cal in calibrations:
            self.assertEqual(cal["status"], expected_status)
            use_ref = dict(ref, file_format="PNG") if expected_status == "unsupported" else ref
            for kind, geom, expected_unit in geometries:
                with self.subTest(status=expected_status, kind=kind):
                    m = measure_annotation(use_ref, geom, cal)
                    if expected_status == "verified":
                        self.assertEqual(m["physical_unit"], expected_unit)
                        self.assertIsNotNone(m["physical_value"])
                    else:
                        self.assertIsNone(m["physical_unit"])
                        self.assertIsNone(m["physical_value"])

    def test_anisotropic_axis_order_matches_lean(self):
        fixture = store_tests.ReviewStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ref = fixture.ref
        cal = synthetic_calibration(ref, row_spacing_mm=0.5, column_spacing_mm=0.8)

        horiz = measure_annotation(ref, {"kind": "line", "points": [[10, 20], [20, 20]]}, cal)
        vert = measure_annotation(ref, {"kind": "line", "points": [[10, 20], [10, 30]]}, cal)
        self.assertAlmostEqual(horiz["physical_value"], 10 * 0.8, places=12)
        self.assertAlmostEqual(vert["physical_value"], 10 * 0.5, places=12)

    def test_processing_compat_and_environment_gating_matches_lean(self):
        env_current = processing_environment("gaussian_blur")
        env_cases = [
            ("same", env_current),
            ("changed", {"schema": "b_processing_environment_v1", "libraries": {"numpy": "0.0", "pillow": "0.0", "opencv": "0.0"}}),
            ("missing", None),
            ("not_checked", {"schema": "unknown_v99", "libraries": env_current["libraries"]}),
        ]
        compat_cases = [
            ("supported", "gaussian_blur", "2.0.0", {"radius": 2}),
            ("unknown_algorithm", "mystery_filter", "1.0.0", {"radius": 2}),
            ("unsupported_version", "gaussian_blur", "9.9.9", {"radius": 2}),
            ("invalid_parameters", "gaussian_blur", "2.0.0", {"radius": -5}),
        ]
        for (c_expected, alg, ver, params), (e_expected, env) in product(compat_cases, env_cases):
            with self.subTest(compat=c_expected, env=e_expected):
                res = check_compatibility(alg, ver, params, env)
                self.assertEqual(res.status, c_expected)
                if c_expected == "supported":
                    self.assertEqual(res.environment_status, e_expected)
                self.assertEqual(res.same_conditions, (c_expected == "supported" and e_expected == "same"))

    def test_b25_c_save_and_reload_preserves_b_coordinates_measurements_calibration_and_environment(self):
        fixture = store_tests.ReviewStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        args, draft, ref, key = fixture.args, fixture.draft, fixture.ref, fixture.key

        # Real B environment + real B measurements from actual DICOM geometry
        env = processing_environment("gaussian_blur")
        proc = replace(draft["processing"], environment=env)
        _, _, geometry = open_review_context(*args, ref)
        cal = calibration_from_metadata(ref, geometry)
        line_geom = {"kind": "line", "points": [[10, 20], [13, 24]]}
        rect_geom = {"kind": "rectangle", "bounds": [10, 20, 30, 50]}
        line_m = measure_annotation(ref, line_geom, cal)
        rect_m = measure_annotation(ref, rect_geom, cal)
        annotations = [
            dict(
                line_geom,
                schema="pacs_annotation_v1",
                annotation_id="1" * 32,
                source_ref=deepcopy(ref),
                label="line-1",
                calibration=deepcopy(cal),
                measurement=line_m,
            ),
            dict(
                rect_geom,
                schema="pacs_annotation_v1",
                annotation_id="2" * 32,
                source_ref=deepcopy(ref),
                label="rect-1",
                calibration=deepcopy(cal),
                measurement=rect_m,
            ),
        ]
        full_draft = dict(draft, processing=proc, annotations=annotations)

        # Save v1 and reload
        saved = save_review(*args, full_draft, None, "a" * 32)
        self.assertEqual(saved["status"], "saved")
        loaded = load_review(*args, ref, key)
        self.assertEqual(loaded["status"], "ok")
        self.assertEqual(loaded["snapshot"]["annotations"], annotations)
        self.assertEqual(loaded["processing_record"].environment, env)
        self.assertEqual(loaded["snapshot"]["processing"]["environment"], env)

        # Forged B measurement is rejected by C with 0 extra DB writes
        forged_ann = deepcopy(annotations)
        forged_ann[0]["measurement"]["pixel_value"] = 999.0
        docs_before = deepcopy(fixture.store.docs)
        rejected = save_review(
            *args,
            dict(full_draft, annotations=forged_ann),
            saved["snapshot"]["version_token"],
            "b" * 32,
        )
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(fixture.store.docs, docs_before)

        # Unsupported new processing version is rejected by C via B processing_compat
        bad_proc = replace(proc, algorithm_version="9.9.9")
        rejected_proc = save_review(
            *args,
            dict(full_draft, processing=bad_proc),
            saved["snapshot"]["version_token"],
            "c" * 32,
        )
        self.assertEqual(rejected_proc["status"], "rejected")
        self.assertEqual(fixture.store.docs, docs_before)


if __name__ == "__main__":
    unittest.main()
