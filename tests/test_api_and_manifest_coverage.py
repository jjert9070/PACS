"""Additional coverage tests for API config, patient router error paths, and import manifest."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.config import ApiSettings, load_settings
from api.main import create_app
from src.pacs.infra.dicom_import_manifest import (
    ImportManifestConflict,
    MAX_IMPORT_FILES,
    import_manifest,
)
from src.pacs.infra.firebase_client import Session


class ConfigCoverageTests(unittest.TestCase):
    def test_load_settings_parses_custom_origins_admins_and_invalid_numbers(self) -> None:
        env = {
            "PACS_FIREBASE_PROJECT_ID": "proj-x",
            "PACS_FIREBASE_API_KEY": "key-x",
            "PACS_CORS_ORIGINS": "https://a.example, https://b.example , ",
            "PACS_ADMIN_UIDS": "u1, u2 ",
            "PACS_ADMIN_EMAILS": "admin@example.com",
            "PACS_DENTAL_RUNTIME_FACTOR": "not-an-int",
            "PACS_DENTAL_RUNTIME_MIN_SCORE": "not-a-float",
            "PACS_DENTAL_RUNTIME_TIMEOUT_S": "bad",
            "PACS_DENTAL_RUNTIME_MEMORY_MB": "bad",
        }
        with patch.dict(os.environ, env, clear=False):
            cfg = load_settings()
        self.assertEqual(cfg.cors_origins, ("https://a.example", "https://b.example"))
        self.assertEqual(cfg.admin_uids, ("u1", "u2"))
        self.assertEqual(cfg.admin_emails, ("admin@example.com",))
        self.assertEqual(cfg.dental_runtime_factor, 2)
        self.assertAlmostEqual(cfg.dental_runtime_min_score, 0.3)
        self.assertAlmostEqual(cfg.dental_runtime_timeout_s, 300.0)
        self.assertEqual(cfg.dental_runtime_memory_mb, 8192)


class ImportManifestCoverageTests(unittest.TestCase):
    def test_missing_db_returns_empty_and_conflict_and_limit_raise(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ("uid-1", "HOSP", "P1", "S1", "SER1")
            self.assertEqual(import_manifest(root, scope, None), {})
            stored = import_manifest(root, scope, {"1.2.3": "aaa"})
            self.assertEqual(stored, {"1.2.3": "aaa"})

            with self.assertRaises(ImportManifestConflict):
                import_manifest(root, scope, {"1.2.3": "bbb"})

            too_many = {f"1.2.3.{i}": "ccc" for i in range(MAX_IMPORT_FILES + 1)}
            with self.assertRaises(ValueError):
                import_manifest(root, ("uid-1", "HOSP", "P1", "S1", "SER2"), too_many)


class PatientRouterErrorCoverageTests(unittest.TestCase):
    def test_patient_study_series_endpoints_propagate_errors_cleanly(self) -> None:
        with TemporaryDirectory() as tmp:
            cfg = ApiSettings(
                firebase_project_id="demo-proj",
                firebase_api_key="demo-key",
                local_storage_dir=Path(tmp),
            )
            session = Session(uid="u1", email="u1@example.com", id_token="tok-1", expires_at=9999999999.0)
            app = create_app(settings=cfg, token_verifier=lambda _key, _tok: session)
            headers = {"Authorization": "Bearer tok-1"}
            client = TestClient(app)

            with (
                patch("api.routers.patients.list_patients", side_effect=ValueError("bad list")),
                patch("api.routers.patients.save_patient", side_effect=ValueError("bad save")),
                patch("api.routers.patients.list_studies", side_effect=ValueError("bad studies")),
                patch("api.routers.patients.save_study", side_effect=ValueError("bad study")),
                patch("api.routers.patients.list_study_series", side_effect=ValueError("bad series")),
                patch("api.routers.patients.save_series", side_effect=ValueError("bad series save")),
            ):
                self.assertEqual(client.get("/api/v1/patients", headers=headers).status_code, 422)
                self.assertEqual(
                    client.post("/api/v1/patients", json={"issuer": "H", "patient_id": "P1"}, headers=headers).status_code,
                    422,
                )
                self.assertEqual(client.get("/api/v1/studies", headers=headers).status_code, 422)
                self.assertEqual(
                    client.post("/api/v1/studies", json={"study_id": "S1", "issuer": "H", "patient_id": "P1"}, headers=headers).status_code,
                    422,
                )
                self.assertEqual(client.get("/api/v1/studies/S1/series", headers=headers).status_code, 422)
                self.assertEqual(
                    client.post(
                        "/api/v1/studies/S1/series",
                        json={"series_id": "SER1", "modality": "CT", "body_region": "HEAD"},
                        headers=headers,
                    ).status_code,
                    422,
                )


if __name__ == "__main__":
    unittest.main()
