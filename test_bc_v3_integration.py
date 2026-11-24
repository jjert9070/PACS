"""BC 3rd-round integration tests: real B decoders/measurements/anonymizer wired through real C storage."""

from contextlib import ExitStack
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from anonymize_export import export_anonymized_dicom
from audit_log import query_audit_events
from dicom_anonymize import ANONYMIZE_METHOD
from dicom_input import DicomUnsupportedError, read_dicom_frame
from dicom_storage_flow import REGISTERED, REJECTED, open_dicom_display, register_dicom_file
from firebase_client import FirebaseRequestError, Session
from measurement_tools import calibration_from_metadata, measure_annotation
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_patient, save_study
from report_store import export_report_pdf, list_reports, load_report, save_report
from review_sources import ReviewSourceError, open_review_source
from review_store import load_review, save_review
from roi import COORDINATE_SYSTEM
from test_dicom_multiframe import multiframe
from test_dicom_storage_flow import CT, JsonFirestore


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


if __name__ == "__main__":
    unittest.main()
