"""Correspondence tests for BCv3IntegrationRules.lean and CommercialApiDicomWebRules.lean."""

from pathlib import Path
import re
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from api.config import ApiSettings
from api.main import create_app
from firebase_client import FirebaseRequestError, Session
from line_profile import line_samples
from viewer import MAX_FILE_BYTES

LEAN_DIR = Path(__file__).resolve().parents[1] / "verification" / "lean"


class LeanBCv3CorrespondenceTests(unittest.TestCase):
    def test_all_lean_modules_registered_and_zero_sorry(self):
        lakefile = (LEAN_DIR / "lakefile.toml").read_text(encoding="utf-8")
        lean_files = sorted(LEAN_DIR.glob("*.lean"))
        self.assertGreaterEqual(len(lean_files), 16)
        for lf in lean_files:
            self.assertIn(f'"{lf.stem}"', lakefile, f"{lf.name} missing from lakefile.toml")
            text = lf.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\bsorry\b", text), f"sorry found in {lf.name}")

    def test_line_samples_count_matches_lean_symmetry_theorem(self):
        for x1, y1, x2, y2 in ((0, 0, 5, 3), (4, 9, 1, 2), (7, 7, 7, 7), (10, 2, 10, 8)):
            fwd = line_samples(x1, y1, x2, y2)
            rev = line_samples(x2, y2, x1, y1)
            expected_len = max(abs(x2 - x1), abs(y2 - y1)) + 1
            self.assertEqual(len(fwd), expected_len)
            self.assertEqual(len(rev), expected_len)
            self.assertEqual(fwd, rev[::-1])

    def test_fastapi_oversized_upload_rejected_with_413(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(
                settings=ApiSettings("pacs-test", "key", Path(tmp), orthanc_dicomweb_url="http://127.0.0.1:8042/dicom-web"),
                token_verifier=lambda _k, t: Session("owner", "o@e.com", t, time.monotonic() + 3600),
            )
            tc = TestClient(app)
            oversized = b"\x00" * (MAX_FILE_BYTES + 1)
            r1 = tc.post(
                "/api/v1/studies/1.2.3/series/1.2.4/instances",
                headers={"Authorization": "Bearer ok"},
                data={"issuer": "H", "patient_id": "P1"},
                files={"file": ("big.dcm", oversized, "application/dicom")},
            )
            self.assertEqual(r1.status_code, 413)
            r2 = tc.post(
                "/api/v1/dicomweb/studies",
                headers={"Authorization": "Bearer ok"},
                files={"file": ("big.dcm", oversized, "application/dicom")},
            )
            self.assertEqual(r2.status_code, 413)


if __name__ == "__main__":
    unittest.main()
