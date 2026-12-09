"""Targeted branch-coverage tests for api/auth.py, vtk_handoff.py, and api/main.py."""

from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from api.auth import verify_firebase_id_token
from api.config import ApiSettings
from api.main import _execute_b_algorithm, _http_from_error, create_app
from dicom_input import DicomInvalidValueError, DicomUnsupportedError
from dicom_instance_store import DicomInstanceConflict
from dicom_storage_flow import DicomOpenError
from dicomweb_client import DicomWebError
from firebase_client import FirebaseRequestError, Session
from image_processing import GAMMA_ALGORITHM_ID, THRESHOLD_ALGORITHM_ID
from local_storage import LocalStorageError
from mpr_volume import Volume, build_volume
from patient_study_identity import PatientIdentity, StudyIdentity, StudyPatientConflict
from review_sources import ReviewSourceError
from tests.test_dicom_storage_flow import JsonFirestore
from tests.test_mpr_volume import AXIAL, HIGH, series as make_series
from vtk_handoff import (
    VTK_IMAGE_DATA_SCHEMA,
    _expand_multiframe_slices,
    _extract_enhanced_multiframe_geometry,
    _finite_real_list,
    load_series_volume,
    load_series_vtk_bundle,
    slice_to_2d_fallback,
    surface_points_to_vtk_polydata,
    volume_to_vtk_image_data,
    vtk_index_to_world,
)


def _make_enhanced_multiframe_bytes(
    *,
    frames: int = 3,
    top_ipp: list[float] | None = None,
    top_iop: list[float] | None = None,
    top_pixel_spacing: list[float] | None = None,
    top_sbs: float | None = None,
    top_st: float | None = None,
    per_frame_z: list[float] | None = None,
    bad_pffg_mode: str | None = None,
    shared_iop: list[float] | None = None,
    shared_pixel_spacing: list[float] | None = None,
    shared_sbs: float | str | None = None,
    shared_st: float | str | None = None,
) -> bytes:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = CTImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.ImplementationClassUID = generate_uid()

    ds = FileDataset("mf_cov.dcm", {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.FrameOfReferenceUID = generate_uid()
    ds.Modality = "CT"
    ds.PatientID = "COV-MF-01"
    ds.IssuerOfPatientID = "COV-HOSP"
    ds.PatientName = "COV^MF"
    ds.Rows = 4
    ds.Columns = 4
    ds.NumberOfFrames = str(frames)
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1

    if top_pixel_spacing is not None:
        ds.PixelSpacing = top_pixel_spacing
    if top_iop is not None:
        ds.ImageOrientationPatient = top_iop
    if top_ipp is not None:
        ds.ImagePositionPatient = top_ipp
    if top_sbs is not None:
        ds.SpacingBetweenSlices = top_sbs
    if top_st is not None:
        ds.SliceThickness = top_st

    if per_frame_z is not None:
        pffg = []
        for idx, z in enumerate(per_frame_z):
            fg = Dataset()
            if bad_pffg_mode == "no_plane_pos" and idx == 1:
                pass
            elif bad_pffg_mode == "bad_ipp" and idx == 1:
                pos_item = Dataset()
                pos_item.ImagePositionPatient = [0.0, 0.0]
                fg.PlanePositionSequence = Sequence([pos_item])
            else:
                pos_item = Dataset()
                pos_item.ImagePositionPatient = [0.0, 0.0, float(z)]
                fg.PlanePositionSequence = Sequence([pos_item])
            pffg.append(fg)
        ds.PerFrameFunctionalGroupsSequence = Sequence(pffg)

    if any(v is not None for v in (shared_iop, shared_pixel_spacing, shared_sbs, shared_st)):
        s0 = Dataset()
        if shared_iop is not None:
            ori_item = Dataset()
            ori_item.ImageOrientationPatient = shared_iop
            s0.PlaneOrientationSequence = Sequence([ori_item])
        if any(v is not None for v in (shared_pixel_spacing, shared_sbs, shared_st)):
            pm = Dataset()
            if shared_pixel_spacing is not None:
                pm.PixelSpacing = shared_pixel_spacing
            if shared_sbs is not None:
                pm.SpacingBetweenSlices = shared_sbs
            if shared_st is not None:
                pm.SliceThickness = shared_st
            s0.PixelMeasuresSequence = Sequence([pm])
        ds.SharedFunctionalGroupsSequence = Sequence([s0])

    arr = np.zeros((frames, 4, 4), dtype=np.int16)
    for k in range(frames):
        arr[k, 1, 1] = 200 + k * 100
    ds.PixelData = arr.tobytes()
    buf = BytesIO()
    pydicom.dcmwrite(buf, ds, enforce_file_format=True)
    return buf.getvalue()


class ApiAuthTests(unittest.TestCase):
    def test_verify_firebase_id_token_all_branches(self):
        # Missing/blank api_key -> 500
        for bad_key in ("", "   ", None):
            with self.assertRaises(FirebaseRequestError) as ctx:
                verify_firebase_id_token(bad_key, "tok")  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.status, 500)

        # Missing/blank id_token -> 401
        for bad_tok in ("", "   ", None):
            with self.assertRaises(FirebaseRequestError) as ctx:
                verify_firebase_id_token("api-key", bad_tok)  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.status, 401)

        # Firebase 400 -> converted to 401
        with patch("api.auth.request_json", side_effect=FirebaseRequestError(400)):
            with self.assertRaises(FirebaseRequestError) as ctx:
                verify_firebase_id_token("api-key", "expired-tok")
            self.assertEqual(ctx.exception.status, 401)

        # Non-400 Firebase error -> re-raised unchanged
        with patch("api.auth.request_json", side_effect=FirebaseRequestError(503)):
            with self.assertRaises(FirebaseRequestError) as ctx:
                verify_firebase_id_token("api-key", "tok")
            self.assertEqual(ctx.exception.status, 503)

        # Malformed lookup payloads -> 401
        for bad_payload in (
            "not-a-dict",
            {},
            {"users": []},
            {"users": ["not-a-dict"]},
            {"users": [{"localId": "", "email": "a@b.com"}]},
            {"users": [{"localId": "u1", "email": 123}]},
        ):
            with patch("api.auth.request_json", return_value=bad_payload):
                with self.assertRaises(FirebaseRequestError) as ctx:
                    verify_firebase_id_token("api-key", "tok")
                self.assertEqual(ctx.exception.status, 401)

        # Valid lookup -> Session
        with patch(
            "api.auth.request_json",
            return_value={"users": [{"localId": "uid-123", "email": "doc@pacs.test"}]},
        ):
            sess = verify_firebase_id_token(" api-key ", "  valid-token  ")
            self.assertEqual(sess.uid, "uid-123")
            self.assertEqual(sess.email, "doc@pacs.test")
            self.assertEqual(sess.id_token, "valid-token")
            self.assertGreater(sess.expires_at, time.monotonic())


class VtkHandoffBranchTests(unittest.TestCase):
    def test_multiframe_large_display_preserves_all_frame_positions_and_plane_extent(self):
        from src.pacs.domains.imaging import mpr_volume

        raw = _make_enhanced_multiframe_bytes(
            top_iop=[1, 0, 0, 0, 1, 0], top_pixel_spacing=[0.5, 0.75], per_frame_z=[0, 1, 2],
        )
        original, _ = _expand_multiframe_slices("original.dcm", raw, 3, 64)
        rows, cols = original[0].rows, original[0].columns
        full = mpr_volume.build_volume(original)
        with patch.object(mpr_volume, "MAX_VOLUME_VOXELS", 3 * rows * cols - 1):
            reduced, meta = _expand_multiframe_slices("original.dcm", raw, 3, 64, allow_reduced=True)
            view = mpr_volume.build_volume(reduced)
        self.assertEqual(meta["source_dimensions"], [cols, rows, 3])
        self.assertEqual(view.source_frames, full.source_frames)
        self.assertEqual(view.origin_mm, full.origin_mm)
        self.assertLess(view.voxels.size, full.voxels.size)
        np.testing.assert_allclose(view.affine() @ [*(np.array(view.voxels.shape) - 1), 1],
                                   full.affine() @ [*(np.array(full.voxels.shape) - 1), 1])
        np.testing.assert_array_equal(view.voxels[:, -1, -1], full.voxels[:, -1, -1])

    def test_multiframe_volume_limit_stops_after_first_frame(self):
        from src.pacs.domains.dicom import dicom_input

        raw = _make_enhanced_multiframe_bytes()
        with (
            patch("src.pacs.domains.imaging.mpr_volume.MAX_VOLUME_VOXELS", 1),
            patch.object(dicom_input, "pixel_array", wraps=dicom_input.pixel_array) as decode,
            self.assertRaisesRegex(DicomUnsupportedError, "복셀"),
        ):
            _expand_multiframe_slices("large.dcm", raw, 3, 64)
        decode.assert_called_once()
        self.assertEqual(decode.call_args.kwargs["index"], 0)

    def _make_volume(self, value: float = 100.0) -> Volume:
        slices, _ = make_series(
            count=2, rows=4, columns=4, spacing=(0.5, 0.5),
            orientation=AXIAL, origin=(0.0, 0.0, 0.0), step=2.0,
        )
        vol = build_volume(slices)
        if value != 100.0:
            arr = np.full(vol.voxels.shape, value, dtype=np.float64)
            arr.setflags(write=False)
            return Volume(
                voxels=arr,
                spacing_mm=vol.spacing_mm,
                origin_mm=vol.origin_mm,
                row_direction=vol.row_direction,
                column_direction=vol.column_direction,
                normal=vol.normal,
                source_ids=vol.source_ids,
                series_uid=vol.series_uid,
                frame_of_reference_uid=vol.frame_of_reference_uid,
            )
        return vol

    def test_volume_to_vtk_image_data_validation_and_int16(self):
        vol = self._make_volume()

        with self.assertRaises(ValueError):
            volume_to_vtk_image_data(vol, dtype="uint8")
        with self.assertRaises(ValueError):
            volume_to_vtk_image_data(vol, include_scalars="yes")  # type: ignore[arg-type]

        empty_vol = Volume(
            voxels=np.zeros((2, 2), dtype=np.float64),
            spacing_mm=vol.spacing_mm,
            origin_mm=vol.origin_mm,
            row_direction=vol.row_direction,
            column_direction=vol.column_direction,
            normal=vol.normal,
            source_ids=vol.source_ids,
            series_uid=vol.series_uid,
            frame_of_reference_uid=vol.frame_of_reference_uid,
        )
        with self.assertRaises(ValueError):
            volume_to_vtk_image_data(empty_vol)

        nan_meta_vol = Volume(
            voxels=vol.voxels,
            spacing_mm=(float("nan"), 0.5, 0.5),
            origin_mm=vol.origin_mm,
            row_direction=vol.row_direction,
            column_direction=vol.column_direction,
            normal=vol.normal,
            source_ids=vol.source_ids,
            series_uid=vol.series_uid,
            frame_of_reference_uid=vol.frame_of_reference_uid,
        )
        with self.assertRaises(ValueError):
            volume_to_vtk_image_data(nan_meta_vol)

        nan_voxel_vol = self._make_volume(float("nan"))
        with self.assertRaises(ValueError):
            volume_to_vtk_image_data(nan_voxel_vol)

        # Valid int16 & include_scalars=False
        p16 = volume_to_vtk_image_data(vol, dtype="int16", include_scalars=False)
        self.assertEqual(p16["scalars_dtype"], "int16")
        self.assertIsNone(p16["scalars_b64"])

        # Out-of-range int16
        big_vol = self._make_volume(40000.0)
        with self.assertRaises(ValueError):
            volume_to_vtk_image_data(big_vol, dtype="int16")

    def test_vtk_index_to_world_surface_and_fallback_validation(self):
        with self.assertRaises(ValueError):
            vtk_index_to_world({"schema": "wrong"}, 0, 0, 0)
        with self.assertRaises(ValueError):
            vtk_index_to_world({"schema": VTK_IMAGE_DATA_SCHEMA}, float("nan"), 0, 0)
        with self.assertRaises(ValueError):
            vtk_index_to_world(
                {"schema": VTK_IMAGE_DATA_SCHEMA, "origin": [0, 0], "spacing": [1, 1, 1], "direction": [1] * 9},
                0, 0, 0,
            )

        # surface_points_to_vtk_polydata: empty, NaN, mismatched count
        empty_poly = surface_points_to_vtk_polydata({
            "points_mm": np.zeros((0, 3), dtype=np.float32),
            "threshold": 100.0,
            "count": 0,
            "derivation": {},
        })
        self.assertIsNone(empty_poly["bounds_mm"])
        self.assertEqual(empty_poly["count"], 0)

        with self.assertRaises(ValueError):
            surface_points_to_vtk_polydata({
                "points_mm": [[float("nan"), 0.0, 0.0]],
                "threshold": 100.0,
                "derivation": {},
            })
        with self.assertRaises(ValueError):
            surface_points_to_vtk_polydata({
                "points_mm": [[1.0, 2.0, 3.0]],
                "threshold": 100.0,
                "count": 2,
                "derivation": {},
            })

        # slice_to_2d_fallback invalid inputs
        with self.assertRaises(ValueError):
            slice_to_2d_fallback("bad")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            slice_to_2d_fallback({"pixels": np.zeros((4,), dtype=np.float64), "derivation": {}})
        with self.assertRaises(ValueError):
            slice_to_2d_fallback({
                "pixels": np.full((2, 2), float("nan")),
                "row_spacing_mm": 1.0,
                "column_spacing_mm": 1.0,
                "derivation": {},
            })

    def test_finite_real_list_and_enhanced_multiframe_branches(self):
        self.assertIsNone(_finite_real_list(None, 3))
        self.assertIsNone(_finite_real_list("123", 3))
        self.assertIsNone(_finite_real_list(42, 3))
        self.assertIsNone(_finite_real_list([1, 2], 3))
        self.assertIsNone(_finite_real_list([1, "bad", 3], 3))
        self.assertIsNone(_finite_real_list([1, float("inf"), 3], 3))
        self.assertEqual(_finite_real_list([1, "2.5", 3], 3), [1.0, 2.5, 3.0])

        # Corrupt bytes -> empty info dict
        corrupt = _extract_enhanced_multiframe_geometry(b"not-a-dicom", 3)
        self.assertIsNone(corrupt["per_frame_positions"])

        # Bad PerFrameFunctionalGroupsSequence must be explicitly rejected (never silently fall back)
        raw_no_pp = _make_enhanced_multiframe_bytes(
            frames=3, top_ipp=[0, 0, 0], top_iop=list(AXIAL), top_pixel_spacing=[0.5, 0.5],
            top_sbs=2.0, per_frame_z=[0.0, 2.0, 4.0], bad_pffg_mode="no_plane_pos",
        )
        self.assertIsNotNone(_extract_enhanced_multiframe_geometry(raw_no_pp, 3)["per_frame_error"])
        with self.assertRaises(DicomInvalidValueError):
            _expand_multiframe_slices("no_pp.dcm", raw_no_pp, 3, 64)

        raw_bad_ipp = _make_enhanced_multiframe_bytes(
            frames=3, top_ipp=[0, 0, 0], top_iop=list(AXIAL), top_pixel_spacing=[0.5, 0.5],
            top_sbs=2.0, per_frame_z=[0.0, 2.0, 4.0], bad_pffg_mode="bad_ipp",
        )
        self.assertIsNotNone(_extract_enhanced_multiframe_geometry(raw_bad_ipp, 3)["per_frame_error"])
        with self.assertRaises(DicomInvalidValueError):
            _expand_multiframe_slices("bad_ipp.dcm", raw_bad_ipp, 3, 64)

        # SharedFunctionalGroupsSequence provides orientation, pixel spacing, and SpacingBetweenSlices (assumed +normal)
        raw_shared = _make_enhanced_multiframe_bytes(
            frames=3,
            top_ipp=[0.0, 0.0, 5.0],
            shared_iop=list(AXIAL),
            shared_pixel_spacing=[0.4, 0.4],
            shared_sbs=1.25,
            shared_st=2.0,
        )
        slices_shared, meta_shared = _expand_multiframe_slices("shared.dcm", raw_shared, 3, 64)
        vol_shared = build_volume(slices_shared)
        self.assertEqual(meta_shared["z_spacing_source"], "spacing_between_slices_assumed_normal")
        self.assertFalse(meta_shared["z_spacing_verified"])
        self.assertAlmostEqual(vol_shared.spacing_mm[0], 1.25, places=6)

        # Top-level vs SharedFunctionalGroupsSequence orientation/pixel_spacing mismatch -> rejected
        raw_ori_mismatch = _make_enhanced_multiframe_bytes(
            frames=3,
            top_ipp=[0.0, 0.0, 0.0],
            top_iop=[1.0, 0.0, 0.0, 0.0, 1.0, 0.0],
            shared_iop=[0.0, 1.0, 0.0, 0.0, 0.0, -1.0],
            top_pixel_spacing=[0.5, 0.5],
            top_sbs=1.0,
        )
        with self.assertRaises(DicomInvalidValueError):
            _expand_multiframe_slices("ori_mismatch.dcm", raw_ori_mismatch, 3, 64)

        raw_ps_mismatch = _make_enhanced_multiframe_bytes(
            frames=3,
            top_ipp=[0.0, 0.0, 0.0],
            top_iop=list(AXIAL),
            top_pixel_spacing=[0.5, 0.5],
            shared_pixel_spacing=[0.8, 0.8],
            top_sbs=1.0,
        )
        with self.assertRaises(DicomInvalidValueError):
            _expand_multiframe_slices("ps_mismatch.dcm", raw_ps_mismatch, 3, 64)

        # Per-frame positions with SharedFunctionalGroupsSequence orientation & pixel spacing
        raw_pffg_shared = _make_enhanced_multiframe_bytes(
            frames=3,
            per_frame_z=[0.0, 1.0, 2.0],
            shared_iop=list(AXIAL),
            shared_pixel_spacing=[0.5, 0.5],
        )
        slices_ps, meta_ps = _expand_multiframe_slices("ps.dcm", raw_pffg_shared, 3, 64)
        self.assertEqual(meta_ps["z_spacing_source"], "per_frame_position")
        self.assertEqual(len(slices_ps), 3)

        # Per-frame positions without any orientation -> DicomInvalidValueError
        raw_no_ori = _make_enhanced_multiframe_bytes(frames=3, per_frame_z=[0.0, 1.0, 2.0])
        with self.assertRaises(DicomInvalidValueError):
            _expand_multiframe_slices("noori.dcm", raw_no_ori, 3, 64)

        # Shared SliceThickness fallback (no SBS)
        raw_shared_st = _make_enhanced_multiframe_bytes(
            frames=3, top_ipp=[0.0, 0.0, 0.0], shared_iop=list(AXIAL),
            shared_pixel_spacing=[0.5, 0.5], shared_st=3.5,
        )
        _, meta_sst = _expand_multiframe_slices("sst.dcm", raw_shared_st, 3, 64)
        self.assertEqual(meta_sst["z_spacing_source"], "slice_thickness_fallback")
        self.assertFalse(meta_sst["z_spacing_verified"])

        # Missing all spacing -> DicomInvalidValueError
        raw_no_z = _make_enhanced_multiframe_bytes(
            frames=3, top_ipp=[0.0, 0.0, 0.0], top_iop=list(AXIAL), top_pixel_spacing=[0.5, 0.5],
        )
        with self.assertRaises(DicomInvalidValueError):
            _expand_multiframe_slices("noz.dcm", raw_no_z, 3, 64)

        # frame_count > max_slices -> ValueError
        with self.assertRaises(ValueError):
            _expand_multiframe_slices("too_many.dcm", raw_shared, 10, 4)

    def test_load_series_volume_and_bundle_edge_paths(self):
        from dicom_input import read_dicom_frame
        from dicom_storage_flow import REGISTERED, register_dicom_file

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        store = JsonFirestore(root / "firestore.json")
        session = Session("owner", "owner@test", "tok", time.monotonic() + 3600)

        # Invalid max_slices / threshold
        dummy_selected = StudyIdentity("s1", PatientIdentity("H", "P1"))
        with self.assertRaises(ValueError):
            load_series_volume("p", session, root, dummy_selected, "ser", max_slices=1)
        with self.assertRaises(ValueError):
            load_series_vtk_bundle("p", session, root, dummy_selected, "ser", threshold=float("nan"))

        # Repeated page token & max_slices exceeded
        fake_inst = unittest.mock.MagicMock()
        with patch("patient_study_store.get_study", return_value=dummy_selected):
            with (
                patch("dicom_instance_store.list_series_instances", return_value=([fake_inst], "same-tok")),
                self.assertRaisesRegex(ValueError, "페이지"),
            ):
                load_series_volume("p", session, root, dummy_selected, "ser", max_slices=5)
            with (
                patch("dicom_instance_store.list_series_instances", return_value=([fake_inst] * 3, "")),
                self.assertRaisesRegex(ValueError, "슬라이스"),
            ):
                load_series_volume("p", session, root, dummy_selected, "ser", max_slices=2)

        # Single multi-frame DICOM through C storage -> load_series_vtk_bundle sets z_spacing_verified=False
        raw_st = _make_enhanced_multiframe_bytes(
            frames=3, top_ipp=[0.0, 0.0, 0.0], top_iop=list(AXIAL),
            top_pixel_spacing=[0.5, 0.5], top_st=2.0,
        )
        imp = read_dicom_frame("mf_st.dcm", raw_st, 0)
        selected = StudyIdentity(imp.study_uid, PatientIdentity(imp.patient_issuer, imp.patient_id))

        with ExitStack() as stack:
            from patient_study_store import save_patient, save_study
            for mod in ("patient_study_store", "series_store", "study_image_store", "dicom_instance_store"):
                stack.enter_context(patch(mod + "._request", side_effect=store))
            save_patient("p", session, selected.patient)
            save_study("p", session, selected)
            reg = register_dicom_file(
                "p", session, root, selected, imp.series_uid, "mf_st.dcm", raw_st, allow_multiframe=True,
            )
            self.assertEqual(reg.status, REGISTERED, reg.message)

            def fake_query(_req, **_kwargs):
                docs = sorted(
                    (deepcopy(d) for n, d in store._load().items() if "/dicom_instances/" in n),
                    key=lambda item: item["name"],
                )
                return [{"document": d} for d in docs]

            stack.enter_context(patch("storage_query.request_json", side_effect=fake_query))
            bundle = load_series_vtk_bundle(
                "p", session, root, selected, imp.series_uid, threshold=250.0,
            )
            self.assertEqual(bundle["slice_count"], 3)
            self.assertEqual(bundle["vtk_image_data"]["derivation"]["z_spacing_source"], "slice_thickness_fallback")
            self.assertFalse(bundle["vtk_image_data"]["derivation"]["z_spacing_verified"])
            self.assertFalse(bundle["vtk_surface_points"]["derivation"]["z_spacing_verified"])

            # Item 1: 2D mpr-fallback endpoint also surfaces z_spacing_source and z_spacing_verified
            app = create_app(
                settings=ApiSettings(firebase_project_id="p", firebase_api_key="k", local_storage_dir=root),
                token_verifier=lambda _k, _t: session,
            )
            client = TestClient(app)
            r_fb = client.post(
                f"/api/v1/studies/{imp.study_uid}/series/{imp.series_uid}/mpr-fallback",
                headers={"Authorization": "Bearer tok"},
                json={"issuer": imp.patient_issuer, "patient_id": imp.patient_id, "mode": "orthogonal", "plane": "axial", "index": 1},
            )
            self.assertEqual(r_fb.status_code, 200, r_fb.text)
            fb_deriv = r_fb.json()["derivation"]
            self.assertEqual(fb_deriv["z_spacing_source"], "slice_thickness_fallback")
            self.assertFalse(fb_deriv["z_spacing_verified"])

    def test_enhanced_ct_mr_sop_classes_and_per_frame_orientation_measures_checks(self):
        from pydicom.uid import EnhancedCTImageStorage, EnhancedMRImageStorage

        for sop_uid, modality in ((EnhancedCTImageStorage, "CT"), (EnhancedMRImageStorage, "MR")):
            meta = FileMetaDataset()
            meta.MediaStorageSOPClassUID = sop_uid
            meta.MediaStorageSOPInstanceUID = generate_uid()
            meta.TransferSyntaxUID = ExplicitVRLittleEndian
            meta.ImplementationClassUID = generate_uid()

            ds = FileDataset("enh.dcm", {}, file_meta=meta, preamble=b"\0" * 128)
            ds.SOPClassUID = sop_uid
            ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
            ds.StudyInstanceUID = generate_uid()
            ds.SeriesInstanceUID = generate_uid()
            ds.FrameOfReferenceUID = generate_uid()
            ds.Modality = modality
            ds.PatientID = "ENH-01"
            ds.IssuerOfPatientID = "HOSP"
            ds.PatientName = "ENH^TEST"
            ds.Rows = 4
            ds.Columns = 4
            ds.NumberOfFrames = "3"
            ds.SamplesPerPixel = 1
            ds.PhotometricInterpretation = "MONOCHROME2"
            ds.BitsAllocated = 16
            ds.BitsStored = 16
            ds.HighBit = 15
            ds.PixelRepresentation = 1

            if modality == "CT":
                shared = Dataset()
                rescale = Dataset()
                rescale.RescaleSlope = 1
                rescale.RescaleIntercept = -1024
                rescale.RescaleType = "HU"
                shared.PixelValueTransformationSequence = Sequence([rescale])
                ds.SharedFunctionalGroupsSequence = Sequence([shared])

            pffg = []
            for k in range(3):
                fg = Dataset()
                pos_item = Dataset()
                pos_item.ImagePositionPatient = [0.0, 0.0, float(k) * 1.5]
                fg.PlanePositionSequence = Sequence([pos_item])
                ori_item = Dataset()
                ori_item.ImageOrientationPatient = list(AXIAL)
                fg.PlaneOrientationSequence = Sequence([ori_item])
                pm_item = Dataset()
                pm_item.PixelSpacing = [0.5, 0.5]
                fg.PixelMeasuresSequence = Sequence([pm_item])
                pffg.append(fg)
            ds.PerFrameFunctionalGroupsSequence = Sequence(pffg)
            ds.PixelData = np.zeros((3, 4, 4), dtype=np.int16).tobytes()
            buf = BytesIO()
            pydicom.dcmwrite(buf, ds, enforce_file_format=True)

            slices, meta_out = _expand_multiframe_slices("enh.dcm", buf.getvalue(), 3, 64)
            vol = build_volume(slices)
            self.assertEqual(meta_out["z_spacing_source"], "per_frame_position")
            self.assertTrue(meta_out["z_spacing_verified"])
            self.assertAlmostEqual(vol.spacing_mm[0], 1.5, places=6)
            if modality == "CT":
                np.testing.assert_array_equal(vol.voxels, np.full((3, 4, 4), -1024.0))

            # Frame-level PixelSpacing mismatch -> rejected by build_volume
            ds.PerFrameFunctionalGroupsSequence[1].PixelMeasuresSequence[0].PixelSpacing = [0.9, 0.9]
            buf_bad_ps = BytesIO()
            pydicom.dcmwrite(buf_bad_ps, ds, enforce_file_format=True)
            slices_bad_ps, _ = _expand_multiframe_slices("enh_bad_ps.dcm", buf_bad_ps.getvalue(), 3, 64)
            with self.assertRaises(DicomInvalidValueError):
                build_volume(slices_bad_ps)

            # Frame-level PlaneOrientationSequence mismatch vs top-level -> rejected
            ds.PerFrameFunctionalGroupsSequence[1].PixelMeasuresSequence[0].PixelSpacing = [0.5, 0.5]
            ds.ImageOrientationPatient = [0.0, 1.0, 0.0, 0.0, 0.0, -1.0]
            buf_bad_ori = BytesIO()
            pydicom.dcmwrite(buf_bad_ori, ds, enforce_file_format=True)
            with self.assertRaises(DicomInvalidValueError):
                _expand_multiframe_slices("enh_bad_ori.dcm", buf_bad_ori.getvalue(), 3, 64)


class ApiMainBranchTests(unittest.TestCase):
    def test_execute_b_algorithm_and_http_from_error_mapping(self):
        from PIL import Image

        img = Image.fromarray(np.array([[0, 128], [200, 255]], dtype=np.uint8), mode="L").convert("RGB")
        g_out = _execute_b_algorithm(img, GAMMA_ALGORITHM_ID, {"gamma": 1.2})
        self.assertEqual(g_out.size, (2, 2))
        t_out = _execute_b_algorithm(img, THRESHOLD_ALGORITHM_ID, {"threshold": 150})
        self.assertEqual(t_out.size, (2, 2))
        with self.assertRaises(ValueError):
            _execute_b_algorithm(img, "unknown_algo", {})

        # _http_from_error mappings
        ex = HTTPException(status_code=418, detail="teapot")
        self.assertIs(_http_from_error(ex), ex)
        self.assertEqual(_http_from_error(FirebaseRequestError(409)).status_code, 409)
        self.assertEqual(_http_from_error(FirebaseRequestError(500)).status_code, 503)
        self.assertEqual(_http_from_error(FirebaseRequestError(reason="network")).status_code, 503)
        self.assertEqual(_http_from_error(FirebaseRequestError()).status_code, 502)
        self.assertEqual(_http_from_error(FirebaseRequestError(400)).status_code, 502)
        quota = _http_from_error(FirebaseRequestError(429, "RESOURCE_EXHAUSTED"))
        self.assertEqual(quota.status_code, 429)
        self.assertEqual(quota.detail["code"], "firestore_quota_exceeded")
        self.assertEqual(_http_from_error(FirebaseRequestError(503)).detail["code"], "firestore_unavailable")
        self.assertEqual(_http_from_error(ReviewSourceError("original_unavailable", "missing")).status_code, 404)
        self.assertEqual(_http_from_error(ReviewSourceError("other", "bad")).status_code, 400)
        self.assertEqual(_http_from_error(DicomOpenError("link_mismatch", "mismatch")).status_code, 409)
        self.assertEqual(_http_from_error(DicomOpenError("other", "bad")).status_code, 400)
        self.assertEqual(_http_from_error(DicomInstanceConflict("dup")).status_code, 409)
        self.assertEqual(_http_from_error(StudyPatientConflict("dup")).status_code, 409)
        self.assertEqual(_http_from_error(LocalStorageError("no file")).status_code, 404)
        self.assertEqual(_http_from_error(DicomWebError("qido", "not found", status=404)).status_code, 404)
        self.assertEqual(_http_from_error(DicomWebError("stow", "upstream", status=500)).status_code, 502)
        self.assertEqual(_http_from_error(RuntimeError("boom")).status_code, 500)

    def test_auth_login_crud_list_routes_and_rate_limiter(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        store = JsonFirestore(root / "firestore.json")

        def fake_verifier(_api_key: str, token: str) -> Session:
            if token == "owner-tok":
                return Session("owner", "owner@test", token, time.monotonic() + 3600)
            raise FirebaseRequestError(401)

        settings = ApiSettings(
            firebase_project_id="pacs-cov",
            firebase_api_key="test-key",
            local_storage_dir=root,
        )

        # Rate limiter test with low write limit (2/min)
        with patch.dict(os.environ, {"PACS_RATE_LIMIT_WRITE_PER_MIN": "2", "PACS_RATE_LIMIT_READ_PER_MIN": "0"}):
            app = create_app(settings=settings, token_verifier=fake_verifier)
            client = TestClient(app)
            auth = {"Authorization": "Bearer owner-tok"}

            # Read limit=0 bypasses rate limiter
            self.assertEqual(client.get("/api/v1/auth/me", headers=auth).status_code, 200)
            # OPTIONS bypasses rate limiter
            self.assertIn(client.options("/api/v1/auth/me").status_code, (200, 400, 405))

            with ExitStack() as stack:
                for mod in ("patient_study_store", "series_store", "study_image_store", "dicom_instance_store"):
                    stack.enter_context(patch(mod + "._request", side_effect=store))

                def fake_query(req, **_kwargs):
                    body = json.loads(req.data.decode("utf-8")) if getattr(req, "data", None) else {}
                    coll = body.get("structuredQuery", {}).get("from", [{}])[0].get("collectionId", "")
                    marker = f"/{coll}/" if coll else ""
                    return [
                        {"document": deepcopy(d)}
                        for name, d in store._load().items()
                        if not marker or marker in name
                    ]

                def fake_list_docs(req, **_kwargs):
                    url = getattr(req, "full_url", "")
                    coll = "patients" if "/patients" in url else "studies" if "/studies" in url else ""
                    marker = f"/{coll}/" if coll else ""
                    docs = [
                        deepcopy(d)
                        for name, d in store._load().items()
                        if not marker or marker in name
                    ]
                    return {"documents": docs, "nextPageToken": ""}

                stack.enter_context(patch("storage_query.request_json", side_effect=fake_query))
                stack.enter_context(patch("patient_study_store.request_json", side_effect=fake_list_docs))

                # Login success & error
                with patch(
                    "api.routers.auth.sign_in",
                    return_value=Session("owner", "owner@test", "id-tok", time.monotonic() + 3600),
                ):
                    r_login = client.post(
                        "/api/v1/auth/login",
                        json={"email": "owner@test", "password": "pw"},
                        headers={"x-forwarded-for": "10.0.0.1"},
                    )
                    self.assertEqual(r_login.status_code, 200)
                    self.assertEqual(r_login.json()["uid"], "owner")

                with patch("api.routers.auth.sign_in", side_effect=FirebaseRequestError(401)):
                    r_bad = client.post(
                        "/api/v1/auth/login",
                        json={"email": "owner@test", "password": "wrong"},
                        headers={"x-forwarded-for": "10.0.0.1"},
                    )
                    self.assertEqual(r_bad.status_code, 401)

                # 3rd write from same IP hits 429 rate limit
                r_429 = client.post(
                    "/api/v1/auth/login",
                    json={"email": "owner@test", "password": "pw"},
                    headers={"x-forwarded-for": "10.0.0.1"},
                )
                self.assertEqual(r_429.status_code, 429)
                self.assertIn("Retry-After", r_429.headers)

                # Create patient, study, series & list patients/studies/series/instances from separate IPs
                r_pat = client.post(
                    "/api/v1/patients",
                    headers={**auth, "x-forwarded-for": "10.0.0.2"},
                    json={"issuer": "HOSP", "patient_id": "P-1"},
                )
                self.assertEqual(r_pat.status_code, 201)
                r_st = client.post(
                    "/api/v1/studies",
                    headers={**auth, "x-forwarded-for": "10.0.0.2"},
                    json={"study_id": "1.2.826.0.1.3680043.8.498.100", "issuer": "HOSP", "patient_id": "P-1"},
                )
                self.assertEqual(r_st.status_code, 201)
                r_ser = client.post(
                    "/api/v1/studies/1.2.826.0.1.3680043.8.498.100/series",
                    headers={**auth, "x-forwarded-for": "10.0.0.3"},
                    json={"series_id": "1.2.826.0.1.3680043.8.498.1", "modality": "CT", "body_region": "HEAD"},
                )
                self.assertEqual(r_ser.status_code, 201)
                self.assertEqual(client.get("/api/v1/patients", headers=auth).status_code, 200)
                self.assertEqual(client.get("/api/v1/studies", headers=auth).status_code, 200)
                self.assertEqual(
                    client.get("/api/v1/studies/1.2.826.0.1.3680043.8.498.100/series", headers=auth).status_code,
                    200,
                )
                self.assertEqual(
                    client.get(
                        "/api/v1/studies/1.2.826.0.1.3680043.8.498.100/series/1.2.826.0.1.3680043.8.498.1/instances",
                        headers=auth,
                    ).status_code,
                    200,
                )

        # Login with missing Firebase API key -> 503
        no_key_app = create_app(
            settings=ApiSettings(firebase_project_id="pacs-cov", firebase_api_key="", local_storage_dir=root),
            token_verifier=fake_verifier,
        )
        no_key_client = TestClient(no_key_app)
        self.assertEqual(
            no_key_client.post("/api/v1/auth/login", json={"email": "a@b.c", "password": "x"}).status_code,
            503,
        )

    def test_reports_holds_overlays_and_error_branches(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)

        def fake_verifier(_api_key: str, token: str) -> Session:
            if token == "owner-tok":
                return Session("owner", "owner@test", token, time.monotonic() + 3600)
            raise FirebaseRequestError(401)

        settings = ApiSettings(
            firebase_project_id="pacs-cov",
            firebase_api_key="test-key",
            local_storage_dir=root,
        )
        app = create_app(settings=settings, token_verifier=fake_verifier)
        client = TestClient(app)
        auth = {"Authorization": "Bearer owner-tok"}
        src_ref = {
            "study_id": "ST-1",
            "series_id": "SER-1",
            "sop_uid": "1.2.3.4",
            "issuer": "HOSP",
            "patient_id": "P-1",
            "frame_index": 0,
        }

        # /api/v1/reports/list (ok & error)
        with patch("api.routers.reports.list_reports", return_value={"status": "ok", "code": "ok", "reports": [], "next_page_token": ""}):
            self.assertEqual(
                client.post("/api/v1/reports/list", headers=auth, json={"source_ref": src_ref}).status_code, 200,
            )
        with patch("api.routers.reports.list_reports", return_value={"status": "failed", "code": "permission_denied"}):
            self.assertEqual(
                client.post("/api/v1/reports/list", headers=auth, json={"source_ref": src_ref}).status_code, 403,
            )

        # /api/v1/reports/{id}/load (ok, not_found, error)
        fake_source = unittest.mock.MagicMock(source_id="src-1")
        with patch("api.routers.reports.load_report", return_value={"status": "ok", "code": "ok", "snapshot": {"v": 1}, "source": fake_source}):
            r_load = client.post("/api/v1/reports/R-1/load", headers=auth, json={"source_ref": src_ref})
            self.assertEqual(r_load.status_code, 200)
            self.assertEqual(r_load.json()["source_id"], "src-1")
        with patch("api.routers.reports.load_report", return_value={"status": "not_found", "code": "not_found"}):
            self.assertEqual(
                client.post("/api/v1/reports/R-1/load", headers=auth, json={"source_ref": src_ref}).status_code, 404,
            )
        with patch("api.routers.reports.load_report", return_value={"status": "failed", "code": "session_expired"}):
            self.assertEqual(
                client.post("/api/v1/reports/R-1/load", headers=auth, json={"source_ref": src_ref}).status_code, 401,
            )

        # /api/v1/reports/{id}/pdf (not_found & error)
        with patch("api.routers.reports.export_report_pdf", return_value={"status": "not_found", "code": "not_found"}):
            self.assertEqual(
                client.post("/api/v1/reports/R-1/pdf", headers=auth, json={"source_ref": src_ref}).status_code, 404,
            )
        with patch("api.routers.reports.export_report_pdf", return_value={"status": "failed", "code": "source_mismatch"}):
            self.assertEqual(
                client.post("/api/v1/reports/R-1/pdf", headers=auth, json={"source_ref": src_ref}).status_code, 403,
            )

        # /api/v1/holds/pending & /api/v1/holds/retry (ok & error)
        with patch("api.routers.admin.list_pending", return_value=[]):
            self.assertEqual(client.get("/api/v1/holds/pending", headers=auth).status_code, 200)
        with patch("api.routers.admin.list_pending", side_effect=LocalStorageError("io")):
            self.assertEqual(client.get("/api/v1/holds/pending", headers=auth).status_code, 404)

        fake_retry = unittest.mock.MagicMock(
            sop_uid="1.2.3.4", status="registered", stage="done", message="ok",
            error_code="", original_key="k1", completed=True,
        )
        with patch("api.routers.admin.retry_pending", return_value=fake_retry):
            r_ret = client.post("/api/v1/holds/retry", headers=auth, json={"sop_uid": "1.2.3.4"})
            self.assertEqual(r_ret.status_code, 200)
            self.assertTrue(r_ret.json()["completed"])
        with patch("api.routers.admin.retry_pending", side_effect=ValueError("bad sop")):
            self.assertEqual(
                client.post("/api/v1/holds/retry", headers=auth, json={"sop_uid": "bad"}).status_code, 422,
            )

        # /api/v1/overlays/load & /api/v1/overlays/save (ok, PermissionError->403, ValueError->422)
        with patch("api.routers.overlays.load_viewer_overlays", return_value={"drawings": [], "key_image": False}):
            self.assertEqual(
                client.post("/api/v1/overlays/load", headers=auth, json={"source_ref": src_ref}).status_code, 200,
            )
        with patch("api.routers.overlays.load_viewer_overlays", side_effect=PermissionError("denied")):
            self.assertEqual(
                client.post("/api/v1/overlays/load", headers=auth, json={"source_ref": src_ref}).status_code, 403,
            )
        with patch("api.routers.overlays.load_viewer_overlays", side_effect=ValueError("bad")):
            self.assertEqual(
                client.post("/api/v1/overlays/load", headers=auth, json={"source_ref": src_ref}).status_code, 422,
            )
        with patch("api.routers.overlays.save_viewer_overlays", return_value={"saved": True}):
            self.assertEqual(
                client.post(
                    "/api/v1/overlays/save",
                    headers=auth,
                    json={"source_ref": src_ref, "drawings": [], "key_image": True},
                ).status_code,
                200,
            )
        with patch("api.routers.overlays.save_viewer_overlays", side_effect=PermissionError("denied")):
            self.assertEqual(
                client.post(
                    "/api/v1/overlays/save",
                    headers=auth,
                    json={"source_ref": src_ref, "drawings": [], "key_image": False},
                ).status_code,
                403,
            )
        with patch("api.routers.overlays.save_viewer_overlays", side_effect=ValueError("bad")):
            self.assertEqual(
                client.post(
                    "/api/v1/overlays/save",
                    headers=auth,
                    json={"source_ref": src_ref, "drawings": [], "key_image": False},
                ).status_code,
                422,
            )


if __name__ == "__main__":
    unittest.main()
