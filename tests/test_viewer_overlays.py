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
            {"id": "d2", "kind": "note", "point": [30, 40], "text": "결절", "meaning": "결절", "color": "#fde047"},
            {"id": "d3", "kind": "arrow", "points": [[10, 10], [30, 30]], "text": "의심 부위", "meaning": "병변 의심", "color": "#f43f5e"},
            {"id": "d4", "kind": "probe", "point": [50, 50], "value": 42.5, "unit": "HU", "color": "#38bdf8", "label": "42.5 HU (50, 50)"},
            {"id": "d5", "kind": "bidirectional", "longAxis": [[10, 20], [50, 20]], "shortAxis": [[30, 10], [30, 30]], "longPx": 40, "shortPx": 20, "longMm": None, "shortMm": None, "color": "#f43f5e", "label": "RECIST 40 × 20 px"},
            {"id": "d6", "kind": "polygon", "points": [[10, 10], [40, 10], [40, 40]], "areaPx": 450, "perimeterPx": 102.4, "areaMm2": None, "perimeterMm": None, "color": "#34d399", "label": "다각형 ROI 450 px²"},
            {"id": "d7", "kind": "freehand_roi", "points": [[10, 10], [30, 10], [20, 30]], "areaPx": 200, "perimeterPx": 64.7, "areaMm2": None, "perimeterMm": None, "color": "#c084fc", "label": "자유 ROI 200 px²"},
            {"id": "d8", "kind": "polyline", "points": [[10, 10], [20, 10], [20, 30]], "lengthPx": 30, "lengthMm": None, "color": "#fde047", "label": "곡선 길이 30 px"},
            {"id": "d9", "kind": "stamp", "point": [15, 15], "text": "C1", "sequenceKind": "spine", "color": "#f43f5e", "label": "척추 C1"},
            {"id": "d10", "kind": "ref_line", "orientation": "horizontal", "points": [[10, 20], [50, 20]], "deltaPx": 40, "deltaMm": None, "color": "#38bdf8", "label": "수평 기준선 40 px"},
            {"id": "d11", "kind": "circle3", "points": [[10, 0], [0, 10], [-10, 0]], "center": [0, 0], "radiusPx": 10, "radiusMm": None, "color": "#34d399", "label": "3점 원 R=10 px"},
            {"id": "d12", "kind": "magic_wand", "seed": [20, 20], "tolerance": 40, "points": [[15, 15], [25, 15], [25, 25], [15, 25]], "areaPx": 100, "areaMm2": None, "color": "#f43f5e", "label": "매직완드 ROI 100 px² (±40)"},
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

    def test_save_rejects_stale_version_and_reuses_same_operation(self):
        sess = _session("user-a")
        ref = _ref("user-a", frame=3)
        drawings = [{"id": "d1", "kind": "note", "point": [1, 2], "text": "신규"}]
        stored: dict[str, dict] = {}

        def fake_request(resource, session, payload=None):
            if resource.endswith(":commit"):
                fields = dict(payload["writes"][0]["update"]["fields"])
                fields["updated_at"] = {"timestampValue": "2026-11-25T03:00:00Z"}
                head = payload["writes"][0]["update"]["name"]
                stored[head] = {
                    "name": head,
                    "updateTime": "2026-11-25T03:00:00Z",
                    "fields": fields,
                }
                version = payload["writes"][1]["update"]["name"]
                stored[version] = {
                    "name": version,
                    "updateTime": "2026-11-25T03:00:00Z",
                    "fields": dict(payload["writes"][1]["update"]["fields"]),
                }
                return {"writeResults": [{"updateTime": "2026-11-25T03:00:00Z"}]}
            if resource not in stored:
                raise FirebaseRequestError(404)
            return stored[resource]

        with patch.object(store, "_request", side_effect=fake_request):
            first = store.save_viewer_overlays(
                "pacs-3f4f6",
                sess,
                ref,
                drawings,
                key_image=False,
                expected_version=None,
                operation_id="1" * 32,
            )
            self.assertEqual(first["status"], "saved")

            stale = store.save_viewer_overlays(
                "pacs-3f4f6",
                sess,
                ref,
                [],
                key_image=True,
                expected_version=None,
                operation_id="2" * 32,
            )
            self.assertEqual(stale["status"], "conflict")
            self.assertEqual(stale["code"], "stale_version")
            self.assertEqual(stale["current_version"], "2026-11-25T03:00:00Z")

            reused = store.save_viewer_overlays(
                "pacs-3f4f6",
                sess,
                ref,
                drawings,
                key_image=False,
                expected_version="2026-11-25T03:00:00Z",
                operation_id="1" * 32,
            )
            self.assertEqual(reused["status"], "reused")

    def test_save_does_not_turn_unconfirmed_service_failure_into_conflict(self):
        def fail_commit(resource, _session, _payload=None):
            if resource.endswith(":commit"):
                raise FirebaseRequestError(503)
            raise FirebaseRequestError(404)

        with patch.object(store, "_request", side_effect=fail_commit):
            with self.assertRaises(FirebaseRequestError) as caught:
                store.save_viewer_overlays(
                    "pacs-3f4f6",
                    _session(),
                    _ref(),
                    [],
                    expected_version=None,
                    operation_id="3" * 32,
                )
        self.assertEqual(caught.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
