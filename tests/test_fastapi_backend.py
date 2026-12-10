"""Phase 1 commercial FastAPI backend tests wrapping real B and C modules."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.config import ApiSettings
from api.main import create_app
from firebase_client import FirebaseRequestError, Session
from roi import COORDINATE_SYSTEM
from tests.test_dicom_multiframe import multiframe
from tests.test_dicom_storage_flow import CT, JsonFirestore
from tests.test_mpr_volume import AXIAL, HIGH, series as make_series


class FastApiBackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = JsonFirestore(self.root / "firestore.json")
        self._tick = 0
        stack = ExitStack()
        self.addCleanup(stack.close)
        for mod in (
            "patient_study_store", "series_store", "study_image_store",
            "dicom_instance_store", "review_store", "review_commit_transport", "report_store",
            "viewer_overlay_store",
        ):
            stack.enter_context(patch(mod + "._request", side_effect=self._request))

        self.settings = ApiSettings(
            firebase_project_id="pacs-test",
            firebase_api_key="test-api-key",
            local_storage_dir=self.root,
        )

        def fake_verifier(_api_key: str, token: str) -> Session:
            if token == "valid-owner-token":
                return Session("owner", "owner@example.com", token, time.monotonic() + 3600)
            if token == "valid-viewer-token":
                return Session("viewer1", "viewer1@example.com", token, time.monotonic() + 3600)
            raise FirebaseRequestError(401)

        self.app = create_app(settings=self.settings, token_verifier=fake_verifier)
        self.client = TestClient(self.app)
        self.auth = {"Authorization": "Bearer valid-owner-token"}
        self.viewer_auth = {"Authorization": "Bearer valid-viewer-token"}

    def _request(self, path, session, payload=None):
        import json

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

    def test_health_responds_while_dicom_upload_waits(self):
        uploads = (
            (
                "/api/v1/studies/1.2.3/series/1.2.4/instances",
                {"issuer": "PACS-TEST", "patient_id": "SYNTHETIC"},
                "api.routers.dicom.register_dicom_file",
            ),
            ("/api/v1/dicomweb/studies", {}, "api.routers.orthanc.read_dicom_frame"),
        )
        for path, data, operation in uploads:
            with self.subTest(path=path):
                entered = Event()
                release = Event()

                def wait_for_release(*args, **kwargs):
                    entered.set()
                    if not release.wait(10):
                        raise TimeoutError("Test did not release the upload worker")
                    raise ValueError("Synthetic upload stopped after concurrency check")

                with (
                    patch(operation, side_effect=wait_for_release),
                    TestClient(self.app) as client,
                    ThreadPoolExecutor(max_workers=2) as executor,
                ):
                    upload = executor.submit(
                        client.post,
                        path,
                        headers=self.auth,
                        data=data,
                        files={"file": ("synthetic.dcm", CT, "application/dicom")},
                    )
                    try:
                        self.assertTrue(entered.wait(5), "Upload did not enter the processing step")
                        health = executor.submit(client.get, "/api/v1/health")
                        self.assertEqual(health.result(timeout=3).status_code, 200)
                        self.assertFalse(upload.done())
                    finally:
                        release.set()
                    self.assertEqual(upload.result(timeout=5).status_code, 422)


    def test_health_openapi_and_bearer_auth_gating(self):
        health = self.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        openapi = self.client.get("/openapi.json")
        self.assertEqual(openapi.status_code, 200)
        self.assertIn("/api/v1/reports", openapi.json()["paths"])

        self.assertEqual(self.client.get("/api/v1/auth/me").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/auth/me", headers={"Authorization": "Bearer bad"}).status_code, 401)
        me = self.client.get("/api/v1/auth/me", headers=self.auth)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json(), {"uid": "owner", "email": "owner@example.com", "role": "admin"})

        viewer_me = self.client.get("/api/v1/auth/me", headers=self.viewer_auth)
        self.assertEqual(viewer_me.status_code, 200)
        self.assertEqual(viewer_me.json(), {"uid": "viewer1", "email": "viewer1@example.com", "role": "viewer"})

    def test_overlay_save_uses_version_preconditions_and_returns_conflict(self):
        source_ref = {
            "schema": "pacs_source_ref_v1",
            "owner_uid": "owner",
            "project_id": "pacs-test",
            "patient_issuer": "SYNTHETIC",
            "patient_id": "P1",
            "study_id": "1.2.3",
            "series_id": "1.2.4",
            "object_id": "1.2.5",
            "source_id": "a" * 64,
            "file_format": "DICOM",
            "frame_index": 0,
            "width": 256,
            "height": 256,
            "coordinate_space": COORDINATE_SYSTEM,
        }
        drawings = [
            {
                "id": "note-1",
                "kind": "note",
                "point": [10, 10],
                "text": "synthetic note",
                "color": "#fff",
            }
        ]
        first = self.client.post(
            "/api/v1/overlays/save",
            headers=self.auth,
            json={
                "source_ref": source_ref,
                "drawings": drawings,
                "key_image": False,
                "expected_version": None,
                "operation_id": "1" * 32,
            },
        )
        self.assertEqual(first.status_code, 200)
        saved = first.json()
        self.assertEqual((saved["status"], saved["revision"]), ("saved", 1))

        stale = self.client.post(
            "/api/v1/overlays/save",
            headers=self.auth,
            json={
                "source_ref": source_ref,
                "drawings": [],
                "key_image": True,
                "expected_version": None,
                "operation_id": "2" * 32,
            },
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"]["code"], "stale_version")
        self.assertEqual(stale.json()["detail"]["current_version"], saved["version_token"])

        loaded = self.client.post(
            "/api/v1/overlays/load",
            headers=self.auth,
            json={"source_ref": source_ref},
        )
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json()["drawings"], drawings)
        self.assertEqual(loaded.json()["version_token"], saved["version_token"])

    def test_import_manifest_resumes_from_registered_originals_after_restart(self):
        from io import BytesIO
        from pydicom import dcmread, dcmwrite
        from dicom_input import read_dicom_frame
        from tests.test_patient_study_integration import ScreenFirestore

        cloud = ScreenFirestore()

        def query(request, array_response=False):
            cloud.documents = self.store._load()
            return cloud.http(request, array_response)

        query_patch = patch("storage_query.request_json", side_effect=query)
        query_patch.start()
        self.addCleanup(query_patch.stop)

        first = read_dicom_frame("first.dcm", CT, 0)
        dataset = dcmread(BytesIO(CT))
        dataset.SOPInstanceUID = dataset.file_meta.MediaStorageSOPInstanceUID = "2.25.12345"
        buffer = BytesIO()
        dcmwrite(buffer, dataset, enforce_file_format=True)
        second = buffer.getvalue()
        identity = {"issuer": first.patient_issuer, "patient_id": first.patient_id}
        base = f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}"
        manifest = base + "/import-manifest"
        def upload(client, raw):
            reply = client.post(base + "/instances", headers=self.auth, data=identity,
                                files={"file": ("original.dcm", raw, "application/dicom")})
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertTrue(reply.json()["completed"], reply.text)

        self.assertEqual(self.client.post("/api/v1/patients", headers=self.auth, json=identity).status_code, 201)
        self.assertEqual(self.client.post("/api/v1/studies", headers=self.auth,
                                         json={**identity, "study_id": first.study_uid}).status_code, 201)
        self.assertIsNone(self.client.get(manifest, headers=self.auth, params=identity).json())
        expected = {first.sop_uid: sha256(CT).hexdigest(), str(dataset.SOPInstanceUID): sha256(second).hexdigest()}
        started = self.client.post(manifest, headers=self.auth, json={**identity, "files": expected})
        self.assertEqual(started.json(), {"total": 2, "received": []})
        upload(self.client, CT)

        new_app = create_app(settings=self.settings,
                             token_verifier=lambda _key, token: Session("owner", "owner@example.com", token, float("inf")))
        with TestClient(new_app) as reopened:
            self.assertEqual(reopened.get(manifest, headers=self.auth, params=identity).json(),
                             {"total": 2, "received": [first.sop_uid]})
            same_job = reopened.post(manifest, headers=self.auth, json={**identity, "files": {
                str(dataset.SOPInstanceUID): sha256(second).hexdigest(),
            }})
            self.assertEqual(same_job.json(), {"total": 2, "received": [first.sop_uid]})
            conflict = reopened.post(manifest, headers=self.auth, json={**identity, "files": {first.sop_uid: "a" * 64}})
            self.assertEqual(conflict.status_code, 409)
            upload(reopened, second)
            finished = reopened.get(manifest, headers=self.auth, params=identity).json()
            self.assertEqual(finished["total"], 2)
            self.assertEqual(set(finished["received"]), set(expected))
        self.assertIsNone(self.client.get(manifest, headers=self.viewer_auth, params=identity).json())
        self.assertEqual(self.client.get(manifest, params=identity).status_code, 401)

    def test_multiframe_upload_raw_frame_measure_profile_report_pdf_and_anonymize(self):
        from dicom_input import read_dicom_frame

        raw_mf, _ = multiframe(frames=4)
        imp = read_dicom_frame("mf.dcm", raw_mf, 0)

        # 1) Create Patient, Study, Series
        r_pat = self.client.post("/api/v1/patients", headers=self.auth, json={
            "issuer": imp.patient_issuer, "patient_id": imp.patient_id,
        })
        self.assertEqual(r_pat.status_code, 201)
        r_study = self.client.post("/api/v1/studies", headers=self.auth, json={
            "study_id": imp.study_uid, "issuer": imp.patient_issuer, "patient_id": imp.patient_id,
        })
        self.assertEqual(r_study.status_code, 201)

        # 2) Upload 4-frame DICOM
        r_up = self.client.post(
            f"/api/v1/studies/{imp.study_uid}/series/{imp.series_uid}/instances",
            headers=self.auth,
            data={"issuer": imp.patient_issuer, "patient_id": imp.patient_id, "allow_multiframe": "true"},
            files={"file": ("mf.dcm", raw_mf, "application/dicom")},
        )
        self.assertEqual(r_up.status_code, 200)
        up = r_up.json()
        self.assertTrue(up["completed"])
        self.assertEqual(up["frame_count"], 4)

        # 3) Fetch raw DICOM bytes for Cornerstone3D / WADO
        r_raw = self.client.get(
            f"/api/v1/studies/{imp.study_uid}/series/{imp.series_uid}/instances/{imp.sop_uid}/raw",
            headers=self.auth,
            params={"issuer": imp.patient_issuer, "patient_id": imp.patient_id},
        )
        self.assertEqual(r_raw.status_code, 200)
        self.assertEqual(r_raw.headers["content-type"], "application/dicom")
        self.assertEqual(r_raw.headers["x-pacs-source-sha256"], sha256(raw_mf).hexdigest())
        self.assertEqual(r_raw.content, raw_mf)

        # 4) Fetch frame 2 display PNG with auto windowing
        r_frame = self.client.get(
            f"/api/v1/studies/{imp.study_uid}/series/{imp.series_uid}/instances/{imp.sop_uid}/frames/2",
            headers=self.auth,
            params={"issuer": imp.patient_issuer, "patient_id": imp.patient_id, "auto": "true"},
        )
        self.assertEqual(r_frame.status_code, 200)
        self.assertTrue(r_frame.content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(r_frame.headers["x-pacs-frame-count"], "4")
        self.assertEqual(r_frame.headers["x-pacs-frame-index"], "2")

        source_ref = {
            "schema": "pacs_source_ref_v1",
            "owner_uid": "owner",
            "project_id": "pacs-test",
            "patient_issuer": imp.patient_issuer,
            "patient_id": imp.patient_id,
            "study_id": imp.study_uid,
            "series_id": imp.series_uid,
            "object_id": imp.sop_uid,
            "source_id": imp.source_id,
            "file_format": "DICOM",
            "frame_index": 2,
            "width": imp.columns,
            "height": imp.rows,
            "coordinate_space": COORDINATE_SYSTEM,
        }

        # 5) Evaluate trusted measurement and line profile on frame 2
        r_meas = self.client.post("/api/v1/measurements/evaluate", headers=self.auth, json={
            "source_ref": source_ref,
            "geometry": {"kind": "line", "points": [[10, 10], [13, 14]]},
        })
        self.assertEqual(r_meas.status_code, 200)
        meas_body = r_meas.json()
        self.assertEqual(meas_body["measurement"]["pixel_value"], 5.0)
        self.assertEqual(meas_body["calibration"]["status"], "unverified")

        r_prof = self.client.post("/api/v1/measurements/line-profile", headers=self.auth, json={
            "source_ref": source_ref,
            "geometry": {"kind": "line", "points": [[10, 10], [13, 14]]},
        })
        self.assertEqual(r_prof.status_code, 200)
        self.assertEqual(len(r_prof.json()["values"]), 5)

        # 6) Save report and export PDF
        report_draft = {
            "schema": "pacs_report_v1",
            "report_id": "a" * 32,
            "study_id": imp.study_uid,
            "author_uid": "owner",
            "source_ref": source_ref,
            "note": "FastAPI 상용 백엔드 검토 보고서",
            "annotations": [],
            "source_review_id": None,
            "source_review_revision": None,
        }
        r_rep = self.client.post("/api/v1/reports", headers=self.auth, json={
            "draft": report_draft,
            "expected_version": None,
            "operation_id": "b" * 32,
        })
        self.assertEqual(r_rep.status_code, 200)
        self.assertEqual(r_rep.json()["status"], "saved")

        # Stale version conflict returns HTTP 409
        r_conflict = self.client.post("/api/v1/reports", headers=self.auth, json={
            "draft": report_draft,
            "expected_version": "stale-token",
            "operation_id": "c" * 32,
        })
        self.assertEqual(r_conflict.status_code, 409)

        r_pdf = self.client.post(f"/api/v1/reports/{'a' * 32}/pdf", headers=self.auth, json={
            "source_ref": source_ref,
        })
        self.assertEqual(r_pdf.status_code, 200)
        self.assertEqual(r_pdf.headers["content-type"], "application/pdf")
        self.assertTrue(r_pdf.content.startswith(b"%PDF-1.4"))

        # 7) De-identified DICOM export + Audit log + Self-escalation 403
        r_anon = self.client.post("/api/v1/export/anonymize", headers=self.auth, json={
            "source_ref": source_ref,
            "original_key": up["original_key"],
            "pseudonym": "API-CASE-01",
            "salt_hex": "0123456789abcdef0123456789abcdef",
        })
        self.assertEqual(r_anon.status_code, 200)
        self.assertEqual(r_anon.headers["content-type"], "application/dicom")
        self.assertEqual(r_anon.headers["x-pacs-requires-visual-review"], "true")

        r_audit = self.client.get("/api/v1/audit/events", headers=self.auth, params={"action": "anonymize_export"})
        self.assertEqual(r_audit.status_code, 200)
        self.assertEqual(len(r_audit.json()["events"]), 1)

        r_role = self.client.post("/api/v1/admin/roles", headers=self.auth, json={
            "actor_role": "admin",
            "target_uid": "owner",
            "new_role": "admin",
            "reason": "self escalation attempt",
        })
        self.assertEqual(r_role.status_code, 403)

        # Non-admin viewer cannot change roles even if claiming actor_role="admin" in body
        r_forged = self.client.post("/api/v1/admin/roles", headers=self.viewer_auth, json={
            "actor_role": "admin",
            "target_uid": "someone-else",
            "new_role": "admin",
            "reason": "forged actor_role in request body",
        })
        self.assertEqual(r_forged.status_code, 403)

        # Admin can change another user's role without passing actor_role, and query /api/v1/admin/roles
        r_grant = self.client.post("/api/v1/admin/roles", headers=self.auth, json={
            "target_uid": "viewer1",
            "new_role": "reviewer",
            "reason": "promote to reviewer",
        })
        self.assertEqual(r_grant.status_code, 200)
        self.assertEqual(r_grant.json()["new_role"], "reviewer")

        r_roles = self.client.get("/api/v1/admin/roles", headers=self.auth, params={"target_uid": "viewer1"})
        self.assertEqual(r_roles.status_code, 200)
        self.assertEqual(r_roles.json()["caller_role"], "admin")
        self.assertEqual(r_roles.json()["target_role"], "reviewer")

        # 8) Frame context + ROI evaluate + Review save/load with processing & ROI statistics
        r_ctx = self.client.get(
            f"/api/v1/studies/{imp.study_uid}/series/{imp.series_uid}/instances/{imp.sop_uid}/frames/2/context",
            headers=self.auth,
            params={"issuer": imp.patient_issuer, "patient_id": imp.patient_id},
        )
        self.assertEqual(r_ctx.status_code, 200)
        ctx = r_ctx.json()
        self.assertEqual(ctx["source_ref"], source_ref)
        self.assertIn("display_mapping", ctx)

        r_roi = self.client.post("/api/v1/roi/evaluate", headers=self.auth, json={
            "source_ref": ctx["source_ref"],
            "roi": [2, 2, 12, 12],
            "algorithm_id": "gaussian_blur",
            "parameters": {"radius": 1.0},
        })
        self.assertEqual(r_roi.status_code, 200)
        roi_eval = r_roi.json()
        self.assertEqual(roi_eval["roi"], [2, 2, 12, 12])
        self.assertIsNotNone(roi_eval["roi_statistics"])
        self.assertIsNotNone(roi_eval["processing"])
        self.assertTrue(len(roi_eval["result_png_base64"]) > 20)

        review_draft = {
            "schema": "pacs_review_v1",
            "review_id": "d" * 32,
            "source_ref": ctx["source_ref"],
            "annotations": [],
            "roi": roi_eval["roi"],
            "roi_statistics": roi_eval["roi_statistics"],
            "processing": roi_eval["processing"],
            "display_mapping": ctx["display_mapping"],
        }
        r_rev_save = self.client.post("/api/v1/reviews", headers=self.auth, json={
            "draft": review_draft,
            "expected_version": None,
            "operation_id": "e" * 32,
        })
        self.assertEqual(r_rev_save.status_code, 200)
        self.assertEqual(r_rev_save.json()["status"], "saved")

        r_rev_load = self.client.post(f"/api/v1/reviews/{'d' * 32}/load", headers=self.auth, json={
            "source_ref": ctx["source_ref"],
        })
        self.assertEqual(r_rev_load.status_code, 200)
        loaded_rev = r_rev_load.json()
        self.assertTrue(loaded_rev["has_processing"])
        self.assertEqual(loaded_rev["processing_result"]["algorithm_id"], "gaussian_blur")
        self.assertEqual(loaded_rev["processing_result"]["compatibility"]["status"], "supported")

        # 9) Pending holds vs resolved holds in GET /api/v1/holds
        from dicom_registration import PendingDicom, _remember
        from patient_study_identity import PatientIdentity, StudyIdentity

        pending_sop = "1.2.840.10008.999.77"
        _remember(
            self.root,
            "pacs-test",
            Session("owner", "owner@example.com", "valid-owner-token", time.monotonic() + 3600),
            PendingDicom(
                StudyIdentity(imp.study_uid, PatientIdentity(imp.patient_issuer, imp.patient_id)),
                imp.series_uid,
                pending_sop,
                up["original_key"],
            ),
        )
        r_holds = self.client.get("/api/v1/holds", headers=self.auth)
        self.assertEqual(r_holds.status_code, 200)
        self.assertEqual(len(r_holds.json()["pending_holds"]), 1)
        self.assertEqual(r_holds.json()["pending_holds"][0]["sop_uid"], pending_sop)

        r_res_hold = self.client.post("/api/v1/holds/resolve", headers=self.auth, json={
            "sop_uid": pending_sop,
            "action": "approve",
            "reason": "verified patient study match",
            "before_study_id": imp.study_uid,
            "before_issuer": imp.patient_issuer,
            "before_patient_id": imp.patient_id,
            "original_key": up["original_key"],
            "before_status": "on_hold",
        })
        self.assertEqual(r_res_hold.status_code, 200)
        r_holds_after = self.client.get("/api/v1/holds", headers=self.auth)
        self.assertEqual([row["sop_uid"] for row in r_holds_after.json()["pending_holds"]], [pending_sop])
        self.assertEqual(len(r_holds_after.json()["resolutions"]), 1)

    def test_vtk_bundle_and_mpr_fallback_endpoints(self):
        from base64 import b64decode
        import json
        from struct import unpack_from

        slices, _ = make_series(
            count=3, rows=6, columns=8, spacing=(0.5, 0.75),
            orientation=AXIAL, origin=(0.0, 0.0, 10.0), step=2.0,
            markers={(1, 2, 4): HIGH},
        )
        first = slices[0]
        self.client.post("/api/v1/patients", headers=self.auth, json={
            "issuer": first.patient_issuer, "patient_id": first.patient_id,
        })
        self.client.post("/api/v1/studies", headers=self.auth, json={
            "study_id": first.study_uid, "issuer": first.patient_issuer, "patient_id": first.patient_id,
        })
        for idx, item in enumerate(slices):
            resp = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/instances",
                headers=self.auth,
                data={"issuer": first.patient_issuer, "patient_id": first.patient_id, "allow_multiframe": "false"},
                files={"file": (f"s{idx}.dcm", item.original_bytes, "application/dicom")},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["completed"])

        def fake_query(req, **_kwargs):
            docs = sorted(
                (deepcopy(d) for n, d in self.store._load().items() if "/dicom_instances/" in n),
                key=lambda item: item["name"],
            )
            return [{"document": d} for d in docs]

        with (
            patch("storage_query.request_json", side_effect=fake_query),
            patch(
                "src.pacs.domains.dicom.dicom_instance_store.get_dicom_instance",
                side_effect=AssertionError("volume loading must reuse the verified series listing"),
            ),
        ):
            r_vtk = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/vtk-bundle",
                headers=self.auth,
                json={"issuer": first.patient_issuer, "patient_id": first.patient_id, "threshold": 500.0},
            )
            self.assertEqual(r_vtk.status_code, 200)
            body = r_vtk.json()
            self.assertEqual(body["slice_count"], 3)
            ordered = sorted(slices, key=lambda item: item.plane_geometry["image_position_patient"][2])
            self.assertEqual(body["source_frames"], [[item.sop_uid, 0] for item in ordered])
            self.assertEqual(body["vtk_image_data"]["dimensions"], [8, 6, 3])
            self.assertEqual(body["vtk_surface_points"]["count"], 1)
            with patch("src.pacs.domains.dicom.dicom_input.pixel_array",
                       side_effect=AssertionError("stack order must not decode pixels")):
                r_order = self.client.get(
                    f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/stack-order",
                    headers=self.auth, params={"issuer": first.patient_issuer, "patient_id": first.patient_id},
                )
            self.assertEqual(r_order.status_code, 200)
            self.assertEqual([row["sop_uid"] for row in r_order.json()["instances"]],
                             [item.sop_uid for item in ordered])
            r_stream = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/vtk-bundle",
                headers=self.auth,
                json={"issuer": first.patient_issuer, "patient_id": first.patient_id, "stream": True,
                      "preview": {"sop_uid": ordered[1].sop_uid, "frame": 0, "pixel": [4, 2]}},
            )
            self.assertEqual(r_stream.status_code, 200)
            header_size, = unpack_from("<I", r_stream.content)
            meta = json.loads(r_stream.content[4:4 + header_size])
            self.assertEqual([part["plane"] for part in meta["preview"]], ["sagittal", "coronal", "axial"])
            self.assertEqual(meta["preview"][2]["position_mm"], 12.0)
            self.assertEqual(r_stream.content[4 + header_size:], b64decode(body["vtk_image_data"]["scalars_b64"]))

            r_gzip = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/vtk-bundle",
                headers=self.auth,
                json={"issuer": first.patient_issuer, "patient_id": first.patient_id, "stream": True,
                      "gzip_stream": True,
                      "preview": {"sop_uid": ordered[1].sop_uid, "frame": 0, "pixel": [4, 2]}},
            )
            self.assertEqual(r_gzip.status_code, 200)
            self.assertEqual(r_gzip.headers["content-encoding"], "gzip")
            self.assertEqual(r_gzip.content, r_stream.content)

            from src.pacs.domains.dicom.dicom_input import read_dicom

            with (
                patch("src.pacs.domains.imaging.mpr_volume.MAX_VOLUME_VOXELS", 100),
                patch("src.pacs.domains.dicom.dicom_input.read_dicom", wraps=read_dicom) as read_slice,
            ):
                oversized = self.client.post(
                    f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/vtk-bundle",
                    headers=self.auth,
                    json={"issuer": first.patient_issuer, "patient_id": first.patient_id},
                )
            self.assertEqual(oversized.status_code, 422)
            self.assertIn("복셀", oversized.json()["detail"])
            read_slice.assert_called_once()

            path = f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/vtk-bundle"
            original_request = {"issuer": first.patient_issuer, "patient_id": first.patient_id,
                                "stream": True, "original_resolution": True}
            with patch("src.pacs.domains.imaging.mpr_volume.MAX_VOLUME_VOXELS", 100):
                reduced = self.client.post(path, headers=self.auth, json={
                    "issuer": first.patient_issuer, "patient_id": first.patient_id, "allow_reduced": True,
                })
                self.assertEqual(reduced.json()["vtk_image_data"]["dimensions"], [4, 3, 3])
                with patch("src.pacs.domains.imaging.mpr_volume.MAX_ORIGINAL_VOLUME_VOXELS", 120):
                    over_limit = self.client.post(path, headers=self.auth, json=original_request)
                self.assertEqual(over_limit.status_code, 422)
                original = self.client.post(path, headers=self.auth, json=original_request)
                self.assertEqual(original.status_code, 200)
                header_size, = unpack_from("<I", original.content)
                meta = json.loads(original.content[4:4 + header_size])["bundle"]
                self.assertEqual(meta["vtk_image_data"]["dimensions"], [8, 6, 3])
                self.assertNotIn("source_pixel_step", meta)
                self.assertEqual(original.content[4 + header_size:], b64decode(body["vtk_image_data"]["scalars_b64"]))
                self.assertEqual(self.client.post(path, headers=self.auth, json=original_request).status_code, 200)
            for incompatible in ({"stream": False}, {"allow_reduced": True}, {"threshold": 100}):
                response = self.client.post(path, headers=self.auth, json=original_request | incompatible)
                self.assertEqual(response.status_code, 422)

            r_fb = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/mpr-fallback",
                headers=self.auth,
                json={
                    "issuer": first.patient_issuer,
                    "patient_id": first.patient_id,
                    "mode": "orthogonal",
                    "plane": "axial",
                    "index": 1,
                },
            )
            self.assertEqual(r_fb.status_code, 200)
            self.assertEqual(r_fb.json()["schema"], "pacs_vtk_fallback_slice_v1")
            wrong_patient = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/mpr-fallback",
                headers=self.auth,
                json={"issuer": first.patient_issuer, "patient_id": "unrelated-synthetic-patient"},
            )
            self.assertEqual(wrong_patient.status_code, 409)
            self.assertEqual(self.client.get(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/stack-order",
                headers=self.auth, params={"issuer": first.patient_issuer, "patient_id": "unrelated-synthetic-patient"},
            ).status_code, 409)

    def test_dicomweb_orthanc_bridge_qido_wado_stow_and_import(self):
        import json
        from dicom_input import read_dicom
        from dicomweb_client import DicomWebClient, StageProbeResult

        # Unconfigured Orthanc returns 503
        self.assertEqual(self.client.get("/api/v1/dicomweb/status", headers=self.auth).status_code, 503)

        imp = read_dicom("ct.dcm", CT)
        boundary = "ORTHANCBOUND"
        multipart = (
            f"--{boundary}\r\nContent-Type: application/dicom\r\n\r\n".encode("ascii")
            + CT
            + f"\r\n--{boundary}--\r\n".encode("ascii")
        )
        seen_auth = []

        class _FakeResp:
            def __init__(self, status, body, ctype="application/dicom+json"):
                self.status = status
                self._body = body
                self.headers = {"Content-Type": ctype}

            def read(self, _n=-1):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def transport(req, timeout=10.0):
            seen_auth.append(req.headers.get("Authorization", ""))
            if req.method == "POST":
                return _FakeResp(200, b'{"stored": true}')
            if f"/instances/{imp.sop_uid}" in req.full_url:
                return _FakeResp(200, multipart, f'multipart/related; type="application/dicom"; boundary={boundary}')
            if "/instances?" in req.full_url:
                return _FakeResp(200, json.dumps([{"00080018": {"Value": [imp.sop_uid]}, "00080016": {"Value": [imp.sop_class_uid]}}]).encode("utf-8"))
            if "/series?" in req.full_url:
                return _FakeResp(200, json.dumps([{"0020000E": {"Value": [imp.series_uid]}, "00080060": {"Value": ["CT"]}}]).encode("utf-8"))
            return _FakeResp(200, json.dumps([{"0020000D": {"Value": [imp.study_uid]}, "00100020": {"Value": [imp.patient_id]}}]).encode("utf-8"))

        dw_client = DicomWebClient(
            "http://127.0.0.1:8042/dicom-web",
            username="pacs_service",
            password="secret",
            transport=transport,
        )
        dw_client.probe_tcp = lambda: StageProbeResult("tcp_connect", True, None, "ok")

        dw_settings = ApiSettings(
            firebase_project_id="pacs-test",
            firebase_api_key="test-api-key",
            local_storage_dir=self.root,
            orthanc_dicomweb_url="http://127.0.0.1:8042/dicom-web",
            orthanc_username="pacs_service",
            orthanc_password="secret",
        )
        dw_app = create_app(
            settings=dw_settings,
            token_verifier=lambda _k, t: Session("owner", "owner@example.com", t, time.monotonic() + 3600),
            dicomweb_client_factory=lambda _cfg: dw_client,
        )
        dw_tc = TestClient(dw_app)

        self.assertTrue(dw_tc.get("/api/v1/dicomweb/status", headers=self.auth).json()["ready"])

        # Corrupt upload rejected by B before STOW-RS
        r_bad = dw_tc.post(
            "/api/v1/dicomweb/studies",
            headers=self.auth,
            files={"file": ("bad.dcm", b"not-a-dicom", "application/dicom")},
        )
        self.assertEqual(r_bad.status_code, 422)

        # Valid DICOM stored via STOW-RS with Basic Auth
        r_stow = dw_tc.post(
            "/api/v1/dicomweb/studies",
            headers=self.auth,
            files={"file": ("ct.dcm", CT, "application/dicom")},
        )
        self.assertEqual(r_stow.status_code, 200)
        self.assertEqual(r_stow.json()["sop_uid"], imp.sop_uid)
        self.assertTrue(any(h.startswith("Basic ") for h in seen_auth))

        # QIDO-RS studies, series, instances
        self.assertEqual(dw_tc.get("/api/v1/dicomweb/studies", headers=self.auth).json()["studies"][0]["study_uid"], imp.study_uid)
        self.assertEqual(dw_tc.get(f"/api/v1/dicomweb/studies/{imp.study_uid}/series", headers=self.auth).json()["series"][0]["series_uid"], imp.series_uid)
        self.assertEqual(dw_tc.get(f"/api/v1/dicomweb/studies/{imp.study_uid}/series/{imp.series_uid}/instances", headers=self.auth).json()["instances"][0]["sop_uid"], imp.sop_uid)

        # WADO-RS raw bytes
        r_wado = dw_tc.get(f"/api/v1/dicomweb/studies/{imp.study_uid}/series/{imp.series_uid}/instances/{imp.sop_uid}/raw", headers=self.auth)
        self.assertEqual(r_wado.status_code, 200)
        self.assertEqual(r_wado.content, CT)
        self.assertEqual(r_wado.headers["x-pacs-source-sha256"], imp.source_id)

        # Import from Orthanc WADO-RS into C owner-scoped storage
        dw_tc.post("/api/v1/patients", headers=self.auth, json={"issuer": imp.patient_issuer, "patient_id": imp.patient_id})
        dw_tc.post("/api/v1/studies", headers=self.auth, json={"study_id": imp.study_uid, "issuer": imp.patient_issuer, "patient_id": imp.patient_id})
        r_imp = dw_tc.post(
            f"/api/v1/dicomweb/studies/{imp.study_uid}/series/{imp.series_uid}/instances/{imp.sop_uid}/import",
            headers=self.auth,
            params={"issuer": imp.patient_issuer, "patient_id": imp.patient_id},
        )
        self.assertEqual(r_imp.status_code, 200)
        self.assertTrue(r_imp.json()["completed"])


if __name__ == "__main__":
    unittest.main()
