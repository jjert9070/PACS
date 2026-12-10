"""BC 3rd-round integration tests: real B decoders/measurements/anonymizer wired through real C storage."""

from contextlib import ExitStack
from copy import deepcopy
import base64
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from anonymize_export import export_anonymized_dicom
from audit_log import query_audit_events
from dicom_anonymize import ANONYMIZE_METHOD
from dicom_input import DicomUnsupportedError, read_dicom_frame
from dicom_storage_flow import REGISTERED, REJECTED, open_dicom_display, register_dicom_file
from firebase_client import FirebaseRequestError, Session
from measurement_tools import calibration_from_metadata, measure_annotation
from mpr_volume import build_volume, oblique_slice, surface_points
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_patient, save_study
from report_store import export_report_pdf, list_reports, load_report, save_report
from review_sources import ReviewSourceError, open_review_source
from review_store import load_review, save_review
from roi import COORDINATE_SYSTEM
from tests.test_dicom_multiframe import multiframe
from tests.test_dicom_storage_flow import CT, JsonFirestore
from tests.test_mpr_volume import AXIAL, HIGH, SAGITTAL, series as make_series
from vtk_handoff import (
    COORDINATE_SYSTEM_LPS,
    VTK_FALLBACK_SLICE_SCHEMA,
    VTK_IMAGE_DATA_SCHEMA,
    VTK_SURFACE_POINTS_SCHEMA,
    load_series_vtk_bundle,
    slice_to_2d_fallback,
    surface_points_to_vtk_polydata,
    volume_to_vtk_image_data,
    vtk_index_to_world,
)


def _source_ref(imported, frame_index: int) -> dict:
    return {
        "schema": "pacs_source_ref_v1",
        "owner_uid": "owner",
        "project_id": "p",
        "patient_issuer": imported.patient_issuer,
        "patient_id": imported.patient_id,
        "study_id": imported.study_uid,
        "series_id": imported.series_uid,
        "object_id": imported.sop_uid,
        "source_id": imported.source_id,
        "file_format": "DICOM",
        "frame_index": frame_index,
        "width": imported.columns,
        "height": imported.rows,
        "coordinate_space": COORDINATE_SYSTEM,
    }


def _ct_with_phi(*, burned_in: str | None = None, sop_suffix: str = "1") -> bytes:
    ds = dcmread(BytesIO(CT))
    ds.SOPInstanceUID = f"2.25.999999999999999999999999999{sop_suffix}"
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    ds.PatientName = "Hong^GilDong"
    ds.InstitutionName = "Secret University Hospital"
    ds.ReferringPhysicianName = "Dr^Private"
    ds.AccessionNumber = "ACC-SECRET-999"
    ds.add_new((0x0011, 0x0010), "LO", "PRIVATE_CREATOR")
    ds.add_new((0x0011, 0x1001), "LO", "TOP_SECRET_NOTE")
    if burned_in is not None:
        ds.BurnedInAnnotation = burned_in
    elif "BurnedInAnnotation" in ds:
        del ds.BurnedInAnnotation
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue()


class BCThirdRoundIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = Session("owner", "owner@example.com", "tok", time.monotonic() + 3600)
        self.store = JsonFirestore(self.root / "firestore.json")
        self._tick = 0
        stack = ExitStack()
        self.addCleanup(stack.close)
        for mod in (
            "patient_study_store", "series_store", "study_image_store",
            "dicom_instance_store", "review_store", "review_commit_transport", "report_store",
        ):
            stack.enter_context(patch(mod + "._request", side_effect=self._request))

    def _request(self, path, session, payload=None):
        if payload is None:
            return self.store(path, session, None)
        docs = self.store._load()
        writes = payload["writes"]
        for write in writes:
            old = docs.get(write["update"]["name"])
            cond = write.get("currentDocument", {})
            if cond.get("exists") is False and old is not None:
                raise FirebaseRequestError(409)
            if "updateTime" in cond and (old is None or old.get("updateTime") != cond["updateTime"]):
                raise FirebaseRequestError(409)
        self._tick += 1
        stamp = f"2026-11-24T00:00:{self._tick:02d}Z"
        for write in writes:
            doc = deepcopy(write["update"])
            doc["updateTime"] = stamp
            for tr in write.get("updateTransforms", []):
                if tr.get("setToServerValue") == "REQUEST_TIME":
                    doc["fields"][tr["fieldPath"]] = {"timestampValue": stamp}
            docs[doc["name"]] = doc
        self.store.path.write_text(json.dumps(docs), encoding="utf-8")
        return {}

    def _register_bytes(self, raw: bytes, name: str, *, allow_multiframe: bool = False):
        imported = read_dicom_frame(name, raw, 0)
        patient = PatientIdentity(imported.patient_issuer, imported.patient_id)
        selected = StudyIdentity(imported.study_uid, patient)
        save_patient("p", self.session, patient)
        save_study("p", self.session, selected)
        reg = register_dicom_file(
            "p", self.session, self.root, selected, imported.series_uid, name, raw,
            allow_multiframe=allow_multiframe,
        )
        return imported, selected, reg

    def test_multiframe_register_reopen_review_annotations_and_report_pdf_real_bc(self):
        raw_mf, _ = multiframe(frames=4)
        # Default single-frame path still rejects multi-frame DICOMs (2nd-round compatibility)
        _, _, rejected = self._register_bytes(raw_mf, "mf.dcm", allow_multiframe=False)
        self.assertEqual((rejected.status, rejected.error_code), (REJECTED, "unsupported"))

        # 3rd-round multi-frame registration succeeds and records frame_count == 4
        imported0, selected, reg = self._register_bytes(raw_mf, "mf.dcm", allow_multiframe=True)
        self.assertEqual(reg.status, REGISTERED)
        self.assertEqual(reg.instance.metadata.frame_count, 4)

        # Reopen frame 0 vs frame 3 via dicom_storage_flow and review_sources (real B read_dicom_frame)
        disp0 = open_dicom_display("p", self.session, self.root, selected, imported0.series_uid, imported0.sop_uid, frame_index=0)
        disp3 = open_dicom_display("p", self.session, self.root, selected, imported0.series_uid, imported0.sop_uid, frame_index=3)
        self.assertEqual((disp3.object_frame_count, disp3.displayable_frame_count), (4, 4))
        self.assertNotEqual(disp0.source.image.tobytes(), disp3.source.image.tobytes())

        ref_f3 = _source_ref(disp3.imported, 3)
        src_f3, mapping_f3 = open_review_source("p", self.session, self.root, ref_f3)
        self.assertEqual(src_f3.image.tobytes(), disp3.source.image.tobytes())
        self.assertEqual(mapping_f3["frame_index"], 3)

        # Out-of-range frame_index == 4 rejected as unsupported_frame
        with self.assertRaises(ReviewSourceError) as caught:
            open_review_source("p", self.session, self.root, _source_ref(disp3.imported, 4))
        self.assertEqual(caught.exception.code, "unsupported_frame")

        # Real B calibration + measurement on frame 3 validated through C review_annotations + save_review
        cal = calibration_from_metadata(ref_f3, disp3.imported.pixel_geometry)
        self.assertEqual((cal["status"], cal["reason"]), ("unverified", "multiframe_spacing_not_verified"))
        geom = {"kind": "line", "points": [[10, 10], [13, 14]]}
        meas = measure_annotation(ref_f3, geom, cal, frame_count=4)
        self.assertEqual(meas["pixel_value"], 5.0)
        self.assertIsNone(meas["physical_value"])

        annotation = {
            "schema": "pacs_annotation_v1",
            "annotation_id": "a" * 32,
            "source_ref": ref_f3,
            "kind": "line",
            "points": [[10, 10], [13, 14]],
            "label": "frame-3 line",
            "calibration": cal,
            "measurement": meas,
        }
        review_draft = {
            "schema": "pacs_review_v1",
            "review_id": "b" * 32,
            "source_ref": ref_f3,
            "annotations": [annotation],
            "roi": None,
            "roi_statistics": None,
            "processing": None,
            "display_mapping": mapping_f3,
        }
        saved_rev = save_review("p", self.session, self.root, review_draft, None, "c" * 32)
        self.assertEqual(saved_rev["status"], "saved")
        loaded_rev = load_review("p", self.session, self.root, ref_f3, "b" * 32)
        self.assertEqual(loaded_rev["status"], "ok")
        self.assertEqual(loaded_rev["snapshot"]["source_ref"]["frame_index"], 3)
        self.assertEqual(loaded_rev["snapshot"]["annotations"][0]["measurement"]["pixel_value"], 5.0)

        # Real multi-frame report save, load, list and PDF export on frame 3
        report_draft = {
            "schema": "pacs_report_v1",
            "report_id": "d" * 32,
            "study_id": imported0.study_uid,
            "author_uid": "owner",
            "source_ref": ref_f3,
            "note": "다중 프레임 3번 슬라이스 검토 보고서",
            "annotations": [annotation],
            "source_review_id": "b" * 32,
            "source_review_revision": 1,
        }
        saved_rep = save_report("p", self.session, self.root, report_draft, None, "e" * 32)
        self.assertEqual(saved_rep["status"], "saved")
        loaded_rep = load_report("p", self.session, self.root, ref_f3, "d" * 32)
        self.assertEqual(loaded_rep["status"], "ok")
        self.assertEqual(loaded_rep["source"].image.tobytes(), disp3.source.image.tobytes())

        def fake_query(req, **_kwargs):
            docs = [deepcopy(d) for n, d in self.store._load().items() if "/reports/" in n and "/versions/" not in n]
            return [{"document": d} for d in docs]

        with patch("storage_query.request_json", side_effect=fake_query):
            listed = list_reports("p", self.session, ref_f3)
            self.assertEqual(listed["status"], "ok")
            self.assertEqual(len(listed["reports"]), 1)

        exported_pdf = export_report_pdf("p", self.session, self.root, ref_f3, "d" * 32)
        self.assertEqual(exported_pdf["status"], "ok")
        self.assertTrue(exported_pdf["pdf_bytes"].startswith(b"%PDF-1.4"))

    def test_real_b_anonymize_dicom_wired_through_c_export_and_audit(self):
        salt = b"0123456789abcdef0123456789abcdef"
        raw_unmarked = _ct_with_phi(burned_in=None, sop_suffix="1")
        imp1, _, reg1 = self._register_bytes(raw_unmarked, "phi1.dcm")
        self.assertEqual(reg1.status, REGISTERED)
        ref1 = _source_ref(imp1, 0)

        out1 = export_anonymized_dicom(
            "p", self.session, self.root, ref1, reg1.original_key,
            destination_label="research_export", pseudonym="CASE-001", salt=salt,
        )
        self.assertTrue(out1.deidentified_verified)
        self.assertTrue(out1.requires_visual_review)
        self.assertEqual(out1.burned_in_annotation, "not_recorded")
        self.assertEqual(out1.pseudonym, "CASE-001")
        self.assertEqual(out1.deidentification_method, ANONYMIZE_METHOD)
        self.assertGreater(out1.removed_tags_count, 0)
        for secret in (b"Hong^GilDong", b"Secret University Hospital", b"Dr^Private", b"ACC-SECRET-999", b"TOP_SECRET_NOTE"):
            self.assertNotIn(secret, out1.exported_bytes)
        reopened = read_dicom_frame("anon.dcm", out1.exported_bytes, 0)
        self.assertEqual(reopened.patient_id, "CASE-001")
        self.assertEqual(reopened.display_image.tobytes(), imp1.display_image.tobytes())

        # Second slice with BurnedInAnnotation=NO and same salt keeps consistent derived Series/Study UID
        raw_clean = _ct_with_phi(burned_in="NO", sop_suffix="2")
        imp2, _, reg2 = self._register_bytes(raw_clean, "phi2.dcm")
        self.assertEqual(reg2.status, REGISTERED)
        out2 = export_anonymized_dicom(
            "p", self.session, self.root, _source_ref(imp2, 0), reg2.original_key,
            destination_label="research_export", pseudonym="CASE-001", salt=salt,
        )
        self.assertFalse(out2.requires_visual_review)
        self.assertEqual(out2.burned_in_annotation, "NO")
        reopened2 = read_dicom_frame("anon2.dcm", out2.exported_bytes, 0)
        self.assertEqual(reopened.study_uid, reopened2.study_uid)
        self.assertEqual(reopened.series_uid, reopened2.series_uid)
        self.assertNotEqual(reopened.sop_uid, reopened2.sop_uid)

        # BurnedInAnnotation=YES is rejected by real B anonymizer and recorded in audit_log
        raw_burned = _ct_with_phi(burned_in="YES", sop_suffix="3")
        imp3, _, reg3 = self._register_bytes(raw_burned, "phi3.dcm")
        self.assertEqual(reg3.status, REGISTERED)
        with self.assertRaises(DicomUnsupportedError):
            export_anonymized_dicom(
                "p", self.session, self.root, _source_ref(imp3, 0), reg3.original_key,
                destination_label="research_export", pseudonym="CASE-001", salt=salt,
            )

        events = query_audit_events(self.root, self.session, action="anonymize_export")
        self.assertEqual(len(events), 3)
        by_reason = {ev.reason: ev for ev in events}
        self.assertIn("burned_in_annotation_rejected", by_reason)
        self.assertEqual(by_reason["burned_in_annotation_rejected"].outcome, "failed")
        for ev in events:
            raw_details = json.dumps(ev.details, ensure_ascii=False)
            self.assertNotIn("Hong^GilDong", raw_details)
            self.assertNotIn("0123456789abcdef", raw_details)

    def test_vtk_js_volume_and_surface_handoff_matches_volume_affine(self):
        # Verify both axial and sagittal acquisitions preserve exact LPS world coordinates & scalar order
        for orientation, origin, step in (
            (AXIAL, (10.0, 20.0, 30.0), 2.5),
            (SAGITTAL, (-15.0, 5.0, 40.0), 2.0),
        ):
            with self.subTest(orientation=orientation):
                slices, _ = make_series(
                    count=4, rows=6, columns=8, spacing=(0.5, 0.75),
                    orientation=orientation, origin=origin, step=step,
                    markers={(2, 3, 5): HIGH},
                )
                volume = build_volume(slices)
                payload = volume_to_vtk_image_data(volume, dtype="float32")
                self.assertEqual(payload["schema"], VTK_IMAGE_DATA_SCHEMA)
                self.assertEqual(payload["coordinate_system"], COORDINATE_SYSTEM_LPS)
                self.assertEqual(payload["dimensions"], [8, 6, 4])
                self.assertEqual(len(payload["direction"]), 9)

                # Decode flat scalars and verify VTK index (j, i, k) == Volume.voxels[k, i, j]
                scalars = np.frombuffer(base64.b64decode(payload["scalars_b64"]), dtype="<f4")
                nx, ny, nz = payload["dimensions"]
                self.assertEqual(scalars.size, nx * ny * nz)
                affine = volume.affine()
                for k, i, j in ((0, 0, 0), (2, 3, 5), (3, 5, 7)):
                    flat_vtk = j + nx * (i + ny * k)
                    self.assertAlmostEqual(float(scalars[flat_vtk]), float(volume.voxels[k, i, j]), places=4)
                    expected_world = (affine @ np.array([k, i, j, 1.0]))[:3]
                    actual_world = vtk_index_to_world(payload, j, i, k)
                    np.testing.assert_allclose(actual_world, expected_world, atol=1e-9)

                # Verify surface_points -> vtkPolyData handoff round-trip
                surf = surface_points(volume, threshold=500.0)
                poly = surface_points_to_vtk_polydata(surf)
                self.assertEqual(poly["schema"], VTK_SURFACE_POINTS_SCHEMA)
                self.assertEqual(poly["count"], 1)
                pts = np.frombuffer(base64.b64decode(poly["points_b64"]), dtype="<f4").reshape(-1, 3)
                np.testing.assert_allclose(pts, surf["points_mm"], atol=1e-5)
                self.assertIsNotNone(poly["bounds_mm"])

        # Reject invalid inputs cleanly
        with self.assertRaises(TypeError):
            volume_to_vtk_image_data("not-a-volume")  # type: ignore
        with self.assertRaises(ValueError):
            surface_points_to_vtk_polydata({"points_mm": [[1, 2]]})

    def test_vtk_handoff_rejects_dicom_values_outside_float32_range(self):
        for slope in ("1e38", "-1e38"):
            with self.subTest(slope=slope):
                def set_rescale_slope(dataset, _index):
                    dataset.RescaleSlope = slope

                slices, _ = make_series(count=2, change=set_rescale_slope)
                volume = build_volume(slices)
                self.assertTrue(np.isfinite(volume.voxels).all())
                with self.assertRaisesRegex(ValueError, "float32 범위"):
                    volume_to_vtk_image_data(volume)

    def test_load_series_vtk_bundle_and_2d_fallback_from_c_storage(self):
        slices, _ = make_series(
            count=3, rows=6, columns=8, spacing=(0.5, 0.75),
            orientation=AXIAL, origin=(0.0, 0.0, 10.0), step=2.0,
            markers={(1, 2, 4): HIGH},
        )
        first = slices[0]
        selected = StudyIdentity(first.study_uid, PatientIdentity(first.patient_issuer, first.patient_id))
        for idx, item in enumerate(slices):
            _, _, reg = self._register_bytes(item.original_bytes, f"s{idx}.dcm")
            self.assertEqual(reg.status, REGISTERED)

        def fake_query(req, **_kwargs):
            docs = sorted(
                (deepcopy(d) for n, d in self.store._load().items() if "/dicom_instances/" in n),
                key=lambda item: item["name"],
            )
            return [{"document": d} for d in docs]

        with patch("storage_query.request_json", side_effect=fake_query):
            bundle = load_series_vtk_bundle(
                "p", self.session, self.root, selected, first.series_uid, threshold=500.0,
            )
        self.assertEqual(bundle["slice_count"], 3)
        self.assertEqual(bundle["vtk_image_data"]["dimensions"], [8, 6, 3])
        self.assertEqual(bundle["vtk_surface_points"]["count"], 1)

        # 2D WebGL-unavailable fallback converts oblique slice with outside-volume NaNs to black PNG
        vol = build_volume(slices)
        ob = oblique_slice(vol, center_mm=(2.0, 1.5, 12.0), normal=(0.0, 0.0, 1.0), up=(0.0, -1.0, 0.0),
                           size=(10, 10), step_mm=1.0)
        fb = slice_to_2d_fallback(ob)
        self.assertEqual(fb["schema"], VTK_FALLBACK_SLICE_SCHEMA)
        png_bytes = base64.b64decode(fb["png_b64"])
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    def _make_multiframe_bytes(
        self,
        *,
        frames: int = 3,
        spacing_between_slices: float | None = None,
        slice_thickness: float | None = None,
        per_frame_z: list[float] | None = None,
    ) -> bytes:
        from io import BytesIO
        import pydicom
        from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
        from pydicom.sequence import Sequence
        from pydicom.uid import ExplicitVRLittleEndian, CTImageStorage, generate_uid

        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CTImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        meta.ImplementationClassUID = generate_uid()

        ds = FileDataset("mf.dcm", {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID = generate_uid()
        ds.SeriesInstanceUID = generate_uid()
        ds.FrameOfReferenceUID = generate_uid()
        ds.Modality = "CT"
        ds.PatientID = "MF-TEST-01"
        ds.IssuerOfPatientID = "TEST-HOSP"
        ds.PatientName = "TEST^MF"
        ds.Rows = 4
        ds.Columns = 4
        ds.NumberOfFrames = str(frames)
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 1
        ds.PixelSpacing = [0.5, 0.5]
        ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
        if per_frame_z is not None:
            pffg = []
            for z in per_frame_z:
                pos_item = Dataset()
                pos_item.ImagePositionPatient = [0.0, 0.0, float(z)]
                fg = Dataset()
                fg.PlanePositionSequence = Sequence([pos_item])
                pffg.append(fg)
            ds.PerFrameFunctionalGroupsSequence = Sequence(pffg)
        else:
            ds.ImagePositionPatient = [0.0, 0.0, 10.0]
        if spacing_between_slices is not None:
            ds.SpacingBetweenSlices = spacing_between_slices
        if slice_thickness is not None:
            ds.SliceThickness = slice_thickness
        arr = np.zeros((frames, 4, 4), dtype=np.int16)
        for k in range(frames):
            arr[k, 1, 1] = 100 + k * 50
        ds.PixelData = arr.tobytes()
        buf = BytesIO()
        pydicom.dcmwrite(buf, ds, enforce_file_format=True)
        return buf.getvalue()

    def test_multiframe_z_spacing_priority_and_verification_flags(self):
        from vtk_handoff import _expand_multiframe_slices

        # 1. PerFrameFunctionalGroupsSequence takes priority over SliceThickness
        raw_pffg = self._make_multiframe_bytes(
            frames=3, slice_thickness=5.0, per_frame_z=[10.0, 11.5, 13.0],
        )
        slices_pffg, meta_pffg = _expand_multiframe_slices("pffg.dcm", raw_pffg, 3, 64)
        vol_pffg = build_volume(slices_pffg)
        self.assertEqual(meta_pffg["z_spacing_source"], "per_frame_position")
        self.assertTrue(meta_pffg["z_spacing_verified"])
        self.assertAlmostEqual(vol_pffg.spacing_mm[0], 1.5, places=6)

        # 2. SpacingBetweenSlices takes priority over SliceThickness, but assumes +normal direction (unverified)
        raw_sbs = self._make_multiframe_bytes(
            frames=3, spacing_between_slices=2.5, slice_thickness=5.0,
        )
        slices_sbs, meta_sbs = _expand_multiframe_slices("sbs.dcm", raw_sbs, 3, 64)
        vol_sbs = build_volume(slices_sbs)
        self.assertEqual(meta_sbs["z_spacing_source"], "spacing_between_slices_assumed_normal")
        self.assertFalse(meta_sbs["z_spacing_verified"])
        self.assertAlmostEqual(vol_sbs.spacing_mm[0], 2.5, places=6)

        # 3. SliceThickness fallback is explicitly flagged as unverified
        raw_st = self._make_multiframe_bytes(frames=3, slice_thickness=3.0)
        slices_st, meta_st = _expand_multiframe_slices("st.dcm", raw_st, 3, 64)
        vol_st = build_volume(slices_st)
        self.assertEqual(meta_st["z_spacing_source"], "slice_thickness_fallback")
        self.assertFalse(meta_st["z_spacing_verified"])
        self.assertAlmostEqual(vol_st.spacing_mm[0], 3.0, places=6)


if __name__ == "__main__":
    unittest.main()
