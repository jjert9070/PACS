"""C-T01: Unit tests for report_store.py, report_pdf.py, and C-D03 firestore.rules parity."""

from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from firebase_client import FirebaseRequestError, Session
from patient_study_store import save_patient, save_study
from report_store import export_report_pdf, list_reports, load_report, save_report
from review_store import save_review
from roi import COORDINATE_SYSTEM
from tests.test_dicom_storage_flow import CT, JsonFirestore, ct_identity
from dicom_storage_flow import register_dicom_file


class ReportStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = Session("owner", "test", "token", time.monotonic() + 3600)
        self.store = JsonFirestore(self.root / "firestore.json")
        self._tick = 0
        stack = ExitStack()
        self.addCleanup(stack.close)
        for mod in ("patient_study_store", "series_store", "study_image_store",
                    "dicom_instance_store", "report_store", "review_store",
                    "review_commit_transport"):
            stack.enter_context(patch(mod + "._request", side_effect=self._request))
        stack.enter_context(patch("storage_query.request_json", side_effect=self._run_query))
        stack.enter_context(patch("report_store.request_json", side_effect=self._list_versions))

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
        self.report_id = "a" * 32
        self.op1 = "1" * 32
        self.op2 = "2" * 32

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

    def _run_query(self, request, array_response=False):
        body = json.loads(request.data.decode("utf-8"))["structuredQuery"]
        kind = body["from"][0]["collectionId"]
        flt = body["where"]["fieldFilter"]
        field = flt["field"]["fieldPath"]
        val = flt["value"]["stringValue"]
        docs = self.store._load()
        prefix = f"projects/p/databases/(default)/documents/users/{self.session.uid}/{kind}/"
        matched = []
        for name in sorted(docs):
            if not name.startswith(prefix):
                continue
            rest = name.removeprefix(prefix)
            if "/" in rest:
                continue
            doc = docs[name]
            if doc.get("fields", {}).get(field) == {"stringValue": val}:
                matched.append({"document": deepcopy(doc), "readTime": "2026-11-24T00:00:00Z"})
        if not matched:
            return [{"readTime": "2026-11-24T00:00:00Z"}]
        return matched

    def _list_versions(self, request):
        url = request.full_url
        marker = "/v1/"
        path_and_q = url.split(marker, 1)[1]
        col_path = path_and_q.split("?", 1)[0]
        docs = self.store._load()
        items = [deepcopy(doc) for name, doc in docs.items() if name.startswith(col_path + "/")]
        items.sort(key=lambda d: int(d["fields"]["revision"]["integerValue"]), reverse=True)
        return {"documents": items}

    def _draft(self, **changes):
        base = {
            "schema": "pacs_report_v1",
            "report_id": self.report_id,
            "study_id": self.selected.study_id,
            "author_uid": "owner",
            "source_ref": deepcopy(self.source_ref),
            "note": "CT phantom 검토 메모 - 정상 경계 확인",
            "annotations": [],
            "source_review_id": "b" * 32,
            "source_review_revision": 1,
        }
        base.update(changes)
        return base

    def test_save_idempotent_reuse_conflict_and_load_report(self):
        r1 = save_report("p", self.session, self.root, self._draft(), None, self.op1)
        self.assertEqual((r1["status"], r1["code"]), ("saved", "ok"))
        self.assertEqual(r1["snapshot"]["revision"], 1)

        # Idempotent retry with same operation_id and identical payload -> reused
        reused = save_report("p", self.session, self.root, self._draft(), None, self.op1)
        self.assertEqual((reused["status"], reused["code"]), ("reused", "ok"))
        self.assertEqual(reused["snapshot"]["note"], r1["snapshot"]["note"])

        # Same operation_id with modified payload -> operation_payload_mismatch conflict
        mismatch = save_report("p", self.session, self.root, self._draft(note="변조 메모"), None, self.op1)
        self.assertEqual((mismatch["status"], mismatch["code"]), ("conflict", "operation_payload_mismatch"))

        # Stale expected_version -> stale_version conflict
        stale = save_report("p", self.session, self.root, self._draft(note="수정"), "wrong-token", self.op2)
        self.assertEqual((stale["status"], stale["code"]), ("conflict", "stale_version"))

        # Valid rev 2 update preserves rev 1 immutable snapshot
        r2 = save_report("p", self.session, self.root, self._draft(note="두 번째 버전 메모"),
                         r1["current_version"], self.op2)
        self.assertEqual((r2["status"], r2["code"]), ("saved", "ok"))
        self.assertEqual(r2["snapshot"]["revision"], 2)

        loaded_latest = load_report("p", self.session, self.root, self.source_ref, self.report_id)
        self.assertEqual(loaded_latest["status"], "ok")
        self.assertEqual(loaded_latest["snapshot"]["revision"], 2)
        self.assertEqual(loaded_latest["source"].source_id, self.imported.source_id)

        loaded_v1 = load_report("p", self.session, self.root, self.source_ref, self.report_id, revision=1)
        self.assertEqual(loaded_v1["status"], "ok")
        self.assertEqual(loaded_v1["snapshot"]["note"], "CT phantom 검토 메모 - 정상 경계 확인")

    def test_saved_report_stays_immutable_when_later_review_version_changes(self):
        # Save review rev 1
        review_draft = {
            "schema": "pacs_review_v1", "review_id": "b" * 32,
            "source_ref": deepcopy(self.source_ref), "annotations": [],
            "roi": None, "roi_statistics": None, "processing": None,
            "display_mapping": self.imported.provenance(),
        }
        rv1 = save_review("p", self.session, self.root, review_draft, None, "3" * 32)
        self.assertEqual(rv1["status"], "saved")

        # Save report referencing review rev 1
        rep = save_report(
            "p", self.session, self.root,
            self._draft(source_review_id="b" * 32, source_review_revision=1, note="고정 보고서"),
            None, self.op1,
        )
        self.assertEqual(rep["status"], "saved")

        # Mutate review to rev 2 (e.g. different ROI)
        from roi import compare_roi
        bounds = [0, 0, 10, 10]
        stats = compare_roi(self.imported.display_image, None, bounds)
        stats["source_id"] = self.imported.source_id
        review_v2 = dict(review_draft, roi=bounds, roi_statistics=stats)
        rv2 = save_review("p", self.session, self.root, review_v2, rv1["current_version"], "4" * 32)
        self.assertEqual(rv2["status"], "saved")

        # Reloading saved report must keep its original frozen provenance and note unchanged
        loaded = load_report("p", self.session, self.root, self.source_ref, self.report_id)
        self.assertEqual(loaded["status"], "ok")
        self.assertEqual(loaded["snapshot"]["source_review_revision"], 1)
        self.assertEqual(loaded["snapshot"]["note"], "고정 보고서")

    def test_rejects_cross_study_frame_and_foreign_author(self):
        cross_study = save_report(
            "p", self.session, self.root, self._draft(study_id="2.25.999999"), None, self.op1,
        )
        self.assertEqual((cross_study["status"], cross_study["code"]), ("rejected", "source_mismatch"))

        foreign_author = save_report(
            "p", self.session, self.root, self._draft(author_uid="other-user"), None, self.op1,
        )
        self.assertEqual((foreign_author["status"], foreign_author["code"]), ("rejected", "source_mismatch"))

        foreign_ref = dict(self.source_ref, owner_uid="other-user")
        foreign_owner = save_report(
            "p", self.session, self.root, self._draft(source_ref=foreign_ref), None, self.op1,
        )
        self.assertEqual((foreign_owner["status"], foreign_owner["code"]), ("rejected", "source_mismatch"))

    def test_list_reports_and_export_report_pdf(self):
        saved = save_report("p", self.session, self.root, self._draft(), None, self.op1)
        self.assertEqual(saved["status"], "saved")

        listed = list_reports("p", self.session, self.source_ref)
        self.assertEqual((listed["status"], listed["code"]), ("ok", "ok"))
        self.assertEqual(len(listed["reports"]), 1)
        self.assertEqual(listed["reports"][0]["report_id"], self.report_id)

        exported = export_report_pdf("p", self.session, self.root, self.source_ref, self.report_id)
        self.assertEqual((exported["status"], exported["code"]), ("ok", "ok"))
        pdf = exported["pdf_bytes"]
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"%%EOF", pdf)
        self.assertIn(self.report_id.encode("ascii"), pdf)
        self.assertIn(self.selected.study_id.encode("ascii"), pdf)
        self.assertIn(b"/ImFrame", pdf)

    def test_firestore_rules_cover_c_v3_collections(self):
        rules = Path("firestore.rules").read_text(encoding="utf-8")
        for marker in (
            "match /users/{uid}/reports/{reportId}",
            "match /users/{uid}/audit_logs/{eventId}",
            "match /users/{uid}/hold_resolutions/{resolutionId}",
            "match /users/{uid}/role_assignments/{targetUid}",
            "targetUid != request.auth.uid",
            "request.auth.token.role == 'admin'",
        ):
            self.assertIn(marker, rules)


if __name__ == "__main__":
    unittest.main()
