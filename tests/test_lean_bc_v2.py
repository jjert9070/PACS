"""Exhaustive BC v2 Lean correspondence and B25 save/reload preservation tests."""

from copy import deepcopy
from dataclasses import replace
from io import BytesIO
from itertools import product
import unittest

import pydicom

from dicom_input import read_dicom
from dicom_storage_flow import register_dicom_file
from measurement_tools import (
    calibration_from_metadata,
    measure_annotation,
    synthetic_calibration,
)
from processing_compat import check_compatibility, processing_environment
from review_sources import open_review_context
from review_store import load_review, save_review
from tests.test_dicom_storage_flow import CT
import tests.test_review_store as store_tests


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

    def test_bc01_bc02_verified_ct_dicom_mm_roundtrip_and_forged_physical_rejection(self):
        fixture = store_tests.ReviewStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        args = fixture.args

        # Build a real CT DICOM with PixelSpacing = [0.5, 0.8] (row, column)
        ds = pydicom.dcmread(BytesIO(CT))
        ds.PixelSpacing = [0.5, 0.8]
        ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9001"
        ds.SeriesInstanceUID = "1.2.826.0.1.3680043.8.498.9002"
        buf = BytesIO()
        ds.save_as(buf, enforce_file_format=True)
        ct_spaced_bytes = buf.getvalue()
        imported = read_dicom("ct_spaced.dcm", ct_spaced_bytes)
        src_fix = fixture.fixture.fixture
        reg = register_dicom_file(
            args[0], args[1], args[2], src_fix.selected, imported.series_uid, "ct_spaced.dcm", ct_spaced_bytes
        )
        self.assertTrue(reg.completed)
        ref = src_fix.ref(
            imported.source_id, "DICOM", src_fix.selected, imported.series_uid,
            imported.sop_uid, (imported.columns, imported.rows),
        )
        _, mapping, geometry = open_review_context(*args, ref)
        cal = calibration_from_metadata(ref, geometry)
        self.assertEqual(cal["status"], "verified")
        self.assertEqual(cal["row_spacing_mm"], 0.5)
        self.assertEqual(cal["column_spacing_mm"], 0.8)

        line_geom = {"kind": "line", "points": [[10, 20], [13, 24]]}
        rect_geom = {"kind": "rectangle", "bounds": [10, 20, 30, 50]}
        line_m = measure_annotation(ref, line_geom, cal)
        rect_m = measure_annotation(ref, rect_geom, cal)
        self.assertEqual(line_m["physical_unit"], "mm")
        self.assertAlmostEqual(line_m["physical_value"], 3.124099870362662, places=9)
        self.assertEqual(rect_m["physical_unit"], "mm2")
        self.assertAlmostEqual(rect_m["physical_value"], 240.0, places=9)

        annotations = [
            dict(
                line_geom, schema="pacs_annotation_v1", annotation_id="5" * 32,
                source_ref=deepcopy(ref), label="verified-line",
                calibration=deepcopy(cal), measurement=line_m,
            ),
            dict(
                rect_geom, schema="pacs_annotation_v1", annotation_id="6" * 32,
                source_ref=deepcopy(ref), label="verified-rect",
                calibration=deepcopy(cal), measurement=rect_m,
            ),
        ]
        review_id = "7" * 32
        draft = {
            "schema": "pacs_review_v1",
            "review_id": review_id,
            "source_ref": deepcopy(ref),
            "display_mapping": deepcopy(mapping),
            "processing": None,
            "roi": None,
            "roi_statistics": None,
            "annotations": annotations,
        }
        saved = save_review(*args, draft, None, "8" * 32)
        self.assertEqual(saved["status"], "saved", saved)
        loaded = load_review(*args, ref, review_id)
        self.assertEqual(loaded["status"], "ok")
        self.assertEqual(loaded["snapshot"]["annotations"], annotations)

        # BC02: Forged physical_value (mm) and forged calibration are rejected with 0 DB writes
        docs_before = deepcopy(fixture.store.docs)
        forged_mm = deepcopy(annotations)
        forged_mm[0]["measurement"]["physical_value"] = 99.9
        refused_mm = save_review(
            *args, dict(draft, annotations=forged_mm), saved["snapshot"]["version_token"], "9" * 32
        )
        self.assertEqual(refused_mm["status"], "rejected")
        self.assertEqual(fixture.store.docs, docs_before)

        forged_cal = deepcopy(annotations)
        forged_cal[0]["calibration"]["row_spacing_mm"] = 1.0
        refused_cal = save_review(
            *args, dict(draft, annotations=forged_cal), saved["snapshot"]["version_token"], "a" * 32
        )
        self.assertEqual(refused_cal["status"], "rejected")
        self.assertEqual(fixture.store.docs, docs_before)

    def test_bc03_bc04_bc05_unverified_mm_injection_bad_params_and_legacy_resave(self):
        fixture = store_tests.ReviewStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        args, draft, ref, key = fixture.args, fixture.draft, fixture.ref, fixture.key

        # BC03: Injecting physical_value/mm on unverified DICOM is rejected with 0 DB writes
        _, _, geometry = open_review_context(*args, ref)
        cal = calibration_from_metadata(ref, geometry)
        self.assertEqual(cal["status"], "unverified")
        line_geom = {"kind": "line", "points": [[10, 20], [13, 24]]}
        m = measure_annotation(ref, line_geom, cal)
        injected = dict(
            line_geom, schema="pacs_annotation_v1", annotation_id="1" * 32,
            source_ref=deepcopy(ref), label="injected-mm",
            calibration=deepcopy(cal),
            measurement=dict(m, physical_value=5.0, physical_unit="mm"),
        )
        docs_before = deepcopy(fixture.store.docs)
        refused_inj = save_review(*args, dict(draft, annotations=[injected]), None, "b" * 32)
        self.assertEqual(refused_inj["status"], "rejected")
        self.assertEqual(fixture.store.docs, docs_before)

        # BC04: Out-of-range new parameter (radius=-5) is rejected by B processing_compat
        bad_param_proc = replace(draft["processing"], parameters={"radius": -5})
        refused_param = save_review(*args, dict(draft, processing=bad_param_proc), None, "c" * 32)
        self.assertEqual(refused_param["status"], "rejected")
        self.assertEqual(fixture.store.docs, docs_before)

        # BC05: Save v1 with current processing, then simulate legacy unsupported version stored in DB
        # and verify unchanged-processing resave succeeds while reload preserves legacy environment.
        v1 = save_review(*args, draft, None, "d" * 32)
        self.assertEqual(v1["status"], "saved")
        # Rewrite stored head/version snapshot to legacy algorithm_version="0.9.0" with old environment
        head_path = next(p for p in fixture.store.docs if p.endswith("/review_records/" + key))
        import json as _json
        snap = _json.loads(fixture.store.docs[head_path]["fields"]["snapshot_json"]["stringValue"])
        snap["processing"]["algorithm_version"] = "0.9.0"
        snap["processing"]["environment"] = {"schema": "b_processing_environment_v1", "libraries": {"numpy": "1.0.0"}}
        fixture.store.docs[head_path]["fields"]["snapshot_json"]["stringValue"] = _json.dumps(
            snap, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        legacy_loaded = load_review(*args, ref, key)
        self.assertEqual(legacy_loaded["status"], "ok")
        self.assertEqual(legacy_loaded["processing_record"].algorithm_version, "0.9.0")
        self.assertEqual(
            legacy_loaded["processing_record"].environment,
            {"schema": "b_processing_environment_v1", "libraries": {"numpy": "1.0.0"}},
        )

        # Resaving v2 with the exact same legacy processing_record (unchanged) + a new valid annotation succeeds!
        valid_ann = dict(
            line_geom, schema="pacs_annotation_v1", annotation_id="2" * 32,
            source_ref=deepcopy(ref), label="legacy-ok",
            calibration=deepcopy(cal), measurement=m,
        )
        v2_draft = dict(
            draft,
            processing=legacy_loaded["processing_record"],
            annotations=[valid_ann],
        )
        v2 = save_review(*args, v2_draft, legacy_loaded["snapshot"]["version_token"], "e" * 32)
        self.assertEqual(v2["status"], "saved", v2)
        reloaded_v2 = load_review(*args, ref, key)
        self.assertEqual(reloaded_v2["status"], "ok")
        self.assertEqual(reloaded_v2["processing_record"].algorithm_version, "0.9.0")
        self.assertEqual(reloaded_v2["snapshot"]["annotations"], [valid_ann])


if __name__ == "__main__":
    unittest.main()
