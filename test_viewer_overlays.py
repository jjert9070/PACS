"""Unit tests for owner-scoped Firestore viewer overlay synchronization."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from firebase_client import FirebaseRequestError, Session
import viewer_overlay_store as store


def _session(uid: str = "user-a") -> Session:
    return Session(uid=uid, email=f"{uid}@example.com", id_token="tok", expires_at=9_999_999_999)


def _ref(uid: str = "user-a", frame: int = 0) -> dict:
    return {
        "schema": "pacs_source_ref_v1",
        "owner_uid": uid,
        "project_id": "pacs-3f4f6",
        "patient_issuer": "HOSP",
        "patient_id": "P1",
        "study_id": "1.2.3",
        "series_id": "1.2.3.4",
        "object_id": "1.2.3.4.5",
        "source_id": "a" * 64,
        "file_format": "DICOM",
        "frame_index": frame,
        "width": 512,
        "height": 512,
        "coordinate_space": "exif_transposed_original_pixels_v1",
    }


class ViewerOverlayStoreTests(unittest.TestCase):
    def test_save_and_load_roundtrip_and_owner_check(self):
        sess = _session("user-a")
        ref = _ref("user-a", frame=2)
        drawings = [
            {"id": "d1", "kind": "pen", "points": [[10, 10], [20, 20]], "color": "#22d3ee", "label": "펜"},
            {"id": "d2", "kind": "note", "point": [30, 40], "text": "결절", "color": "#fde047"},
        ]
        stored: dict[str, dict] = {}

        def fake_request(resource, session, payload=None):
            if resource.endswith(":commit"):
                w = payload["writes"][0]["update"]
                fields = dict(w["fields"])
                fields["updated_at"] = {"timestampValue": "2026-11-25T03:00:00Z"}
                stored[w["name"]] = {"name": w["name"], "fields": fields}
                return {"writeResults": [{"updateTime": "2026-11-25T03:00:00Z"}]}
            if resource not in stored:
                raise FirebaseRequestError(404)
            return stored[resource]

        with patch.object(store, "_request", side_effect=fake_request):
            empty = store.load_viewer_overlays("pacs-3f4f6", sess, ref)
            self.assertFalse(empty["exists"])
            self.assertEqual(empty["drawings"], [])
            self.assertFalse(empty["key_image"])

            saved = store.save_viewer_overlays("pacs-3f4f6", sess, ref, drawings, key_image=True)
            self.assertEqual(saved["status"], "saved")
            self.assertTrue(saved["key_image"])

            loaded = store.load_viewer_overlays("pacs-3f4f6", sess, ref)
            self.assertTrue(loaded["exists"])
            self.assertEqual(loaded["drawings"], drawings)
            self.assertTrue(loaded["key_image"])

            with self.assertRaises(PermissionError):
                store.save_viewer_overlays("pacs-3f4f6", _session("user-b"), ref, drawings)

            with self.assertRaises(ValueError):
                store.save_viewer_overlays(
                    "pacs-3f4f6", sess, ref, [{"id": "bad", "kind": "script"}]
                )


if __name__ == "__main__":
    unittest.main()
