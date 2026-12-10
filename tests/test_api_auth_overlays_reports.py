"""Focused unit tests covering api/auth.py, api/routers/auth.py, overlays.py, and reports.py."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.auth import verify_firebase_id_token
from api.config import ApiSettings
from api.main import create_app
from src.pacs.infra.firebase_client import FirebaseRequestError, Session


def _make_settings(tmp_dir: str, *, api_key: str = "test-api-key") -> ApiSettings:
    return ApiSettings(
        firebase_project_id="test-project",
        firebase_api_key=api_key,
        local_storage_dir=tmp_dir,
        orthanc_dicomweb_url="",
        orthanc_username="",
        orthanc_password="",
        cors_origins=("http://localhost:5173",),
        admin_uids=(),
        admin_emails=(),
    )


class VerifyFirebaseIdTokenTests(unittest.TestCase):
    def test_rejects_missing_api_key_or_token(self) -> None:
        with self.assertRaises(FirebaseRequestError) as ctx:
            verify_firebase_id_token("", "tok")
        self.assertEqual(ctx.exception.status, 500)

        with self.assertRaises(FirebaseRequestError) as ctx2:
            verify_firebase_id_token("key", "   ")
        self.assertEqual(ctx2.exception.status, 401)

    @patch("api.auth.request_json")
    def test_maps_http_400_to_401_and_propagates_503(self, mock_req) -> None:
        mock_req.side_effect = FirebaseRequestError(400)
        with self.assertRaises(FirebaseRequestError) as ctx:
            verify_firebase_id_token("key", "bad-token")
        self.assertEqual(ctx.exception.status, 401)

        mock_req.side_effect = FirebaseRequestError(503)
        with self.assertRaises(FirebaseRequestError) as ctx2:
            verify_firebase_id_token("key", "tok")
        self.assertEqual(ctx2.exception.status, 503)

    @patch("api.auth.request_json")
    def test_rejects_malformed_users_payload_and_accepts_valid_user(self, mock_req) -> None:
        for bad_payload in [{}, {"users": []}, {"users": ["not-a-dict"]}, {"users": [{"localId": ""}]}]:
            mock_req.return_value = bad_payload
            with self.assertRaises(FirebaseRequestError) as ctx:
                verify_firebase_id_token("key", "tok")
            self.assertEqual(ctx.exception.status, 401)

        mock_req.return_value = {"users": [{"localId": "u-123", "email": "clinician@example.com"}]}
        session = verify_firebase_id_token(" key ", " valid-token ")
        self.assertEqual(session.uid, "u-123")
        self.assertEqual(session.email, "clinician@example.com")
        self.assertEqual(session.id_token, "valid-token")


class AuthOverlaysReportsRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.session = Session(uid="u-1", email="qa@example.com", id_token="tok-1", expires_at=9999999999.0)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _client(self, *, api_key: str = "test-api-key") -> TestClient:
        app = create_app(
            settings=_make_settings(self._tmp.name, api_key=api_key),
            token_verifier=lambda _k, _t: self.session,
        )
        return TestClient(app)

    def test_auth_login_paths(self) -> None:
        client_no_key = self._client(api_key="")
        res_503 = client_no_key.post("/api/v1/auth/login", json={"email": "a@b.com", "password": "pw"})
        self.assertEqual(res_503.status_code, 503)

        client = self._client()
        with patch("api.routers.auth.sign_in", return_value=self.session):
            res_ok = client.post("/api/v1/auth/login", json={"email": "qa@example.com", "password": "pw"})
        self.assertEqual(res_ok.status_code, 200)
        self.assertEqual(res_ok.json()["uid"], "u-1")

        with patch("api.routers.auth.sign_in", side_effect=FirebaseRequestError(401)):
            res_err = client.post("/api/v1/auth/login", json={"email": "qa@example.com", "password": "bad"})
        self.assertEqual(res_err.status_code, 401)

    def test_overlays_permission_and_error_paths(self) -> None:
        client = self._client()
        headers = {"Authorization": "Bearer tok-1"}
        source_ref = {"source_id": "a" * 64}

        with patch("api.routers.overlays.load_viewer_overlays", side_effect=PermissionError("denied")):
            r1 = client.post("/api/v1/overlays/load", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r1.status_code, 403)

        with patch("api.routers.overlays.load_viewer_overlays", side_effect=ValueError("invalid")):
            r2 = client.post("/api/v1/overlays/load", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r2.status_code, 422)

        with patch("api.routers.overlays.save_viewer_overlays", side_effect=PermissionError("denied")):
            r3 = client.post(
                "/api/v1/overlays/save",
                json={"source_ref": source_ref, "drawings": [], "expected_version": None},
                headers=headers,
            )
        self.assertEqual(r3.status_code, 403)

    def test_reports_error_not_found_and_pdf_paths(self) -> None:
        client = self._client()
        headers = {"Authorization": "Bearer tok-1"}
        source_ref = {"source_id": "a" * 64}

        op_id = "b" * 32
        with patch("api.routers.reports.save_report", return_value={"status": "rejected", "code": "bad_draft"}):
            r_rej = client.post(
                "/api/v1/reports",
                json={"draft": {"x": 1}, "expected_version": None, "operation_id": op_id},
                headers=headers,
            )
        self.assertEqual(r_rej.status_code, 422)

        with patch("api.routers.reports.save_report", return_value={"status": "failed", "code": "session_expired"}):
            r_exp = client.post(
                "/api/v1/reports",
                json={"draft": {"x": 1}, "expected_version": None, "operation_id": op_id},
                headers=headers,
            )
        self.assertEqual(r_exp.status_code, 401)

        with patch("api.routers.reports.list_reports", return_value={"status": "failed", "code": "permission_denied"}):
            r_list_err = client.post("/api/v1/reports/list", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_list_err.status_code, 403)

        with patch("api.routers.reports.list_reports", return_value={"status": "ok", "items": []}):
            r_list_ok = client.post("/api/v1/reports/list", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_list_ok.status_code, 200)

        with patch("api.routers.reports.load_report", return_value={"status": "not_found", "code": "missing"}):
            r_404 = client.post("/api/v1/reports/rep-1/load", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_404.status_code, 404)

        with patch("api.routers.reports.load_report", return_value={"status": "failed", "code": "source_mismatch"}):
            r_403 = client.post("/api/v1/reports/rep-1/load", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_403.status_code, 403)

        with patch(
            "api.routers.reports.load_report",
            return_value={
                "status": "ok",
                "code": "loaded",
                "snapshot": {"report_id": "rep-1"},
                "source": SimpleNamespace(source_id="a" * 64),
            },
        ):
            r_load_ok = client.post("/api/v1/reports/rep-1/load", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_load_ok.status_code, 200)
        self.assertEqual(r_load_ok.json()["source_id"], "a" * 64)

        with patch("api.routers.reports.export_report_pdf", return_value={"status": "not_found", "code": "missing"}):
            r_pdf_404 = client.post("/api/v1/reports/rep-1/pdf", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_pdf_404.status_code, 404)

        with patch("api.routers.reports.export_report_pdf", return_value={"status": "failed", "code": "session_expired"}):
            r_pdf_401 = client.post("/api/v1/reports/rep-1/pdf", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_pdf_401.status_code, 401)

        with patch("api.routers.reports.export_report_pdf", return_value={"status": "ok", "pdf_bytes": b"%PDF-1.4"}):
            r_pdf_ok = client.post("/api/v1/reports/rep-1/pdf", json={"source_ref": source_ref}, headers=headers)
        self.assertEqual(r_pdf_ok.status_code, 200)
        self.assertEqual(r_pdf_ok.headers["content-type"], "application/pdf")


if __name__ == "__main__":
    unittest.main()
