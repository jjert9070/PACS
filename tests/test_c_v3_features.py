"""C-T01: Tests for C-D04 multi-frame, C-D06 search, C-D08 hold, C-D09 export, C-D11 DICOMweb, C-D07/12 docs."""

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image

from anonymize_export import export_anonymized_dicom
from audit_log import query_audit_events
from dicom_storage_flow import register_dicom_file
from dicomweb_client import DicomWebClient, DicomWebError
from firebase_client import Session
from hold_resolution import list_hold_resolutions, resolve_held_dicom
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import list_patient_studies, list_patients, list_studies, save_patient, save_study
from review_sources import ReviewSourceError, open_review_source
from review_store import load_review, save_review
from roi import COORDINATE_SYSTEM
from tests.test_dicom_storage_flow import CT, JsonFirestore, ct_identity


class FakeHttpResponse:
    def __init__(self, status: int, body: bytes, content_type: str = "application/dicom+json"):
        self.status = status
        self._body = body
        self.headers = {"Content-Type": content_type}

    def read(self, _n: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class CThirdRoundFeatureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = Session("owner", "e", "tok", time.monotonic() + 3600)
        self.store = JsonFirestore(self.root / "firestore.json")
        self._tick = 0
        stack = ExitStack()
        self.addCleanup(stack.close)
        for mod in ("patient_study_store", "series_store", "study_image_store",
                    "dicom_instance_store", "review_store", "review_commit_transport"):
            stack.enter_context(patch(mod + "._request", side_effect=self._request))
        self.imported, self.selected = ct_identity()
        save_patient("p", self.session, self.selected.patient)
        save_study("p", self.session, self.selected)
        reg = register_dicom_file(
            "p", self.session, self.root, self.selected, self.imported.series_uid, "ct.dcm", CT,
        )
        self.assertTrue(reg.completed)
        self.source_ref = {
            "schema": "pacs_source_ref_v1", "owner_uid": "owner", "project_id": "p",
            "patient_issuer": self.selected.patient.issuer, "patient_id": self.selected.patient.patient_id,
            "study_id": self.selected.study_id, "series_id": self.imported.series_uid,
            "object_id": self.imported.sop_uid, "source_id": self.imported.source_id,
            "file_format": "DICOM", "frame_index": 0,
            "width": self.imported.columns, "height": self.imported.rows,
            "coordinate_space": COORDINATE_SYSTEM,
        }

    def _request(self, path, session, payload=None):
        from firebase_client import FirebaseRequestError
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

    def test_c_d04_multiframe_review_save_reload_and_oob_rejection(self):
        def fake_multiframe_reader(raw_bytes: bytes, frame_index: int):
            # Simulate a 3-frame DICOM where each frame has distinct brightness
            img = Image.new("RGB", (self.imported.columns, self.imported.rows), (frame_index * 40, 10, 10))
            return replace(self.imported, frame_count=3, display_image=img, original_bytes=raw_bytes)

        ref_f2 = dict(self.source_ref, frame_index=2)
        src, mapping = open_review_source("p", self.session, self.root, ref_f2, frame_reader=fake_multiframe_reader)
        self.assertEqual(src.image.getpixel((0, 0)), (80, 10, 10))

        # Out-of-range frame_index == 3 (>= frame_count) rejected as unsupported_frame
        with self.assertRaises(ReviewSourceError) as caught:
            open_review_source("p", self.session, self.root, dict(self.source_ref, frame_index=3),
                               frame_reader=fake_multiframe_reader)
        self.assertEqual(caught.exception.code, "unsupported_frame")

        # Save and reload review bound specifically to frame_index=2
        draft = {
            "schema": "pacs_review_v1", "review_id": "d" * 32,
            "source_ref": ref_f2, "annotations": [], "roi": None,
            "roi_statistics": None, "processing": None, "display_mapping": mapping,
        }
        saved = save_review("p", self.session, self.root, draft, None, "e" * 32, frame_reader=fake_multiframe_reader)
        self.assertEqual(saved["status"], "saved")
        loaded = load_review("p", self.session, self.root, ref_f2, "d" * 32, frame_reader=fake_multiframe_reader)
        self.assertEqual(loaded["status"], "ok")
        self.assertEqual(loaded["snapshot"]["source_ref"]["frame_index"], 2)
        self.assertEqual(loaded["source"].image.getpixel((0, 0)), (80, 10, 10))

    def test_c_d06_patient_and_study_search_filters(self):
        p2 = PatientIdentity("HOSP-B", "PAT-999")
        s2 = StudyIdentity("STUDY-XYZ", p2)
        save_patient("p", self.session, p2)
        save_study("p", self.session, s2)

        def fake_list(request):
            url = request.full_url
            col = url.split("/v1/", 1)[1].split("?", 1)[0]
            docs = [deepcopy(d) for n, d in self.store._load().items() if n.startswith(col + "/")]
            return {"documents": docs, "nextPageToken": "tok-next"}

        with patch("patient_study_store.request_json", side_effect=fake_list):
            pts, token = list_patients("p", self.session, query="999")
            self.assertEqual(token, "tok-next")
            self.assertEqual(pts, [p2])
            sts, _ = list_studies("p", self.session, issuer="HOSP-B", study_id="xyz")
            self.assertEqual(sts, [s2])
            empty, _ = list_studies("p", self.session, query="nonexistent")
            self.assertEqual(empty, [])

    def test_c_d08_hold_resolution_approve_reassign_and_immutability(self):
        orig_key = self.imported.source_id + ".dcm"
        # Empty reason rejected
        with self.assertRaises(ValueError):
            resolve_held_dicom(self.root, self.session, self.imported.sop_uid, "approve", "   ", self.selected, orig_key)

        new_study = StudyIdentity("2.25.88888", PatientIdentity("HOSP-NEW", "PAT-NEW"))
        # Reassign with identical before/after rejected
        with self.assertRaises(ValueError):
            resolve_held_dicom(
                self.root, self.session, self.imported.sop_uid, "reassign", "reason",
                self.selected, orig_key, after_study=self.selected,
            )

        res = resolve_held_dicom(
            self.root, self.session, self.imported.sop_uid, "reassign", "환자 오기입 정정 확인",
            self.selected, orig_key, before_status="conflict", after_study=new_study, resolution_id="f" * 32,
        )
        self.assertEqual(res.before["study_id"], self.selected.study_id)
        self.assertEqual(res.after["study_id"], "2.25.88888")
        self.assertEqual(res.after["linkage_status"], "confirmed")

        # Overwriting same resolution_id with different reason fails
        with self.assertRaises(ValueError):
            resolve_held_dicom(
                self.root, self.session, self.imported.sop_uid, "reassign", "다른 사유",
                self.selected, orig_key, before_status="conflict", after_study=new_study, resolution_id="f" * 32,
            )
        history = list_hold_resolutions(self.root, self.session, sop_uid=self.imported.sop_uid)
        self.assertEqual(len(history), 1)
        self.assertEqual(len(query_audit_events(self.root, self.session, action="hold_resolve")), 1)

    def test_c_d09_anonymize_export_owner_check_and_audit(self):
        orig_key = self.imported.source_id + ".dcm"
        # Cross-owner denied and audited
        with self.assertRaises(ReviewSourceError) as caught:
            export_anonymized_dicom(
                "p", self.session, self.root, dict(self.source_ref, owner_uid="other"), orig_key,
            )
        self.assertEqual(caught.exception.code, "source_mismatch")
        self.assertEqual(len(query_audit_events(self.root, self.session, action="access_denied")), 1)

        # Fake trusted B anonymizer that modifies preamble/bytes and returns verified report
        def trusted_b_anonymizer(raw: bytes) -> tuple[bytes, dict]:
            anon = b"\x01" + raw[1:]
            return anon, {"deidentified": True, "removed_tags_count": 4}

        out = export_anonymized_dicom(
            "p", self.session, self.root, self.source_ref, orig_key,
            anonymizer=trusted_b_anonymizer, destination_label="research_bundle",
        )
        self.assertTrue(out.deidentified_verified)
        self.assertNotEqual(out.source_sha256, out.exported_sha256)
        events = query_audit_events(self.root, self.session, action="anonymize_export")
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0].details["deidentified_verified"])

        # Unverified anonymizer output rejected
        with self.assertRaises(ValueError):
            export_anonymized_dicom(
                "p", self.session, self.root, self.source_ref, orig_key,
                anonymizer=lambda raw: (raw, {"deidentified": False}),
            )

    def test_c_d11_dicomweb_stages_qido_wado_stow(self):
        boundary = "BOUND123"
        multipart = (
            f"--{boundary}\r\nContent-Type: application/dicom\r\n\r\n".encode("ascii")
            + CT
            + f"\r\n--{boundary}--\r\n".encode("ascii")
        )
        qido_json = json.dumps([
            {"0020000D": {"Value": ["1.2.3"]}, "00100020": {"Value": ["P1"]},
             "00080020": {"Value": ["20261124"]}, "00080061": {"Value": ["CT"]}}
        ]).encode("utf-8")

        def transport(req, timeout=10.0):
            if req.method == "POST":
                return FakeHttpResponse(200, b'{"stored": true}')
            if "/instances/" in req.full_url:
                self.assertEqual(req.get_header("Accept"), 'multipart/related; type="application/dicom"; transfer-syntax=*')
                return FakeHttpResponse(200, multipart, f'multipart/related; type="application/dicom"; boundary={boundary}')
            return FakeHttpResponse(200, qido_json)

        client = DicomWebClient("https://dicom.example.org/dicom-web", transport=transport)
        self.assertTrue(client.probe_service().ok)
        studies = client.qido_studies(patient_id="P1")
        self.assertEqual(studies[0]["study_uid"], "1.2.3")
        obj = client.wado_retrieve_instance("1.2.3", "1.2.4", "1.2.5")
        self.assertEqual(obj.raw_bytes, CT)
        self.assertEqual(obj.sha256_hex, sha256(CT).hexdigest())
        stored = client.stow_store_instance(CT, study_uid="1.2.3")
        self.assertEqual(stored["status"], 200)
        with self.assertRaises(ValueError):
            client.stow_store_instance(b"not-a-dicom")

    def test_wado_multipart_preserves_binary_payload(self):
        content_type = 'multipart/related; boundary="a:b"'
        payload = CT[:-14] + b"--a:b\r\n\xff\r\n\r\n\r\n"
        part = b"--a:b\r\nContent-Type: application/dicom\r\n\r\n" + payload
        complete = part + b"\r\n--a:b--\r\n"

        def retrieve(body):
            client = DicomWebClient(
                "https://dicom.example.org", transport=lambda *a, **kw: FakeHttpResponse(200, body, content_type),
            )
            return client.wado_retrieve_instance("1.2.3", "1.2.4", "1.2.5")

        self.assertEqual(retrieve(complete).raw_bytes, payload)
        self.assertEqual(retrieve(complete).sha256_hex, sha256(payload).hexdigest())
        with self.assertRaises(DicomWebError):
            retrieve(part)

    def test_wado_rejects_incomplete_http_response(self):
        for status, declared_length in ((200, len(CT) + 256), (206, len(CT))):
            with self.subTest(status=status):
                response = FakeHttpResponse(status, CT, "application/dicom")
                response.headers["Content-Length"] = str(declared_length)
                client = DicomWebClient("https://dicom.example.org", transport=lambda *a, **kw: response)
                with self.assertRaises(DicomWebError) as caught:
                    client.wado_retrieve_instance("1.2.3", "1.2.4", "1.2.5")
                self.assertEqual(caught.exception.stage, "wado_retrieve")

    def test_c_d07_c_d12_handoff_and_deploy_artifacts_exist(self):
        for rel in (
            "THIRD_PARTY_NOTICES.md",
            "docs/handoff/c-report-results-examples.json",
            "docs/deploy/jcloud-deployment.md",
            "deploy/jcloud/.env.example",
            "deploy/jcloud/run_pacs.sh",
            "deploy/jcloud/backup_and_restore.sh",
            "experiments/verify_live_firebase_rules.py",
        ):
            self.assertTrue(Path(rel).is_file(), rel)
        handoff = json.loads(Path("docs/handoff/c-report-results-examples.json").read_text(encoding="utf-8"))
        self.assertIn("save_report", handoff)
        self.assertIn("export_report_pdf", handoff)


if __name__ == "__main__":
    unittest.main()
