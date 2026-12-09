"""Regression checks for typed I/O boundaries and missing UI state."""

from io import BytesIO
import unittest
from unittest.mock import patch
from urllib.request import Request

import case_ui
import local_storage_ui
import review_ui
import viewer
from firebase_client import FirebaseRequestError, Session, request_json
from dicom_input import DicomInvalidValueError, _number
from measurement_tools import _is_positive_finite
from vtk_handoff import _is_finite_real


class BoundaryTypeRegressions(unittest.TestCase):
    def test_unrepresentable_numbers_are_rejected_without_overflow(self):
        for value in (10**1000, -(10**1000), float("inf"), float("nan")):
            with self.subTest(value_type=type(value).__name__):
                self.assertFalse(_is_positive_finite(value))
                self.assertFalse(_is_finite_real(value))
                with self.assertRaises(DicomInvalidValueError):
                    _number({"RescaleSlope": value}, "RescaleSlope", 1.0)

    @patch("firebase_client.urlopen")
    def test_non_web_schemes_never_reach_the_transport(self, urlopen):
        for url in (
            "file:///etc/passwd",
            "ftp://example.invalid/private",
            "data:application/json,{}",
        ):
            with self.subTest(url=url), self.assertRaises(FirebaseRequestError):
                request_json(Request(url))
        urlopen.assert_not_called()

    @patch("firebase_client.urlopen")
    def test_response_shape_matches_the_requested_contract(self, urlopen):
        urlopen.side_effect = [
            BytesIO(b"{}"),
            BytesIO(b"[]"),
            BytesIO(b"[]"),
            BytesIO(b"{}"),
        ]
        request = Request("https://example.invalid")
        self.assertEqual(request_json(request), {})
        self.assertEqual(request_json(request, array_response=True), [])
        with self.assertRaises(FirebaseRequestError):
            request_json(request)
        with self.assertRaises(FirebaseRequestError):
            request_json(request, array_response=True)

    @patch("firebase_client.urlopen")
    def test_upstream_failure_reason_is_kept_and_logged_without_secrets(self, urlopen):
        from email.message import Message
        from urllib.error import HTTPError, URLError

        body = b'{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded."}}'
        urlopen.side_effect = [
            HTTPError("https://firestore.googleapis.com/v1/x?key=SECRET", 429, "Too Many", Message(), BytesIO(body)),
            HTTPError("https://firestore.googleapis.com/v1/x?key=SECRET", 500, "ISE", Message(), BytesIO(b"<html>")),
            URLError("timed out"),
            TimeoutError(),
        ]
        request = Request(
            "https://firestore.googleapis.com/v1/projects/p/documents/studies?key=SECRET",
            headers={"Authorization": "Bearer TOKEN"},
        )
        with self.assertLogs("uvicorn.error", "WARNING") as logs:
            with self.assertRaises(FirebaseRequestError) as quota:
                request_json(request)
            with self.assertRaises(FirebaseRequestError) as server:
                request_json(request)
            with self.assertRaises(FirebaseRequestError) as network:
                request_json(request)
            with self.assertRaises(FirebaseRequestError) as timeout:
                request_json(request)
        self.assertEqual((quota.exception.status, quota.exception.reason), (429, "RESOURCE_EXHAUSTED"))
        self.assertEqual((server.exception.status, server.exception.reason), (500, None))
        self.assertEqual((network.exception.status, network.exception.reason), (None, "network"))
        self.assertEqual(timeout.exception.reason, "network")
        joined = " | ".join(logs.output)
        self.assertIn("RESOURCE_EXHAUSTED", joined)
        self.assertIn("firestore.googleapis.com/v1/projects/p/documents/studies", joined)
        self.assertNotIn("SECRET", joined)
        self.assertNotIn("TOKEN", joined)

    def test_logout_cleanup_accepts_integer_widget_keys(self):
        state = {123: "unrelated", "viewer_source": "image", "case_title": "draft"}
        with patch.object(viewer.st, "session_state", state):
            viewer.clear_viewer()
            case_ui.clear_cases()
        self.assertEqual(state, {123: "unrelated"})

    @patch("review_ui.get_review_api", return_value=None)
    @patch("review_ui.st.info")
    def test_unavailable_review_backend_preserves_the_draft(self, info, get_api):
        pane = {"pending": {"operation_id": "pending-operation"}}
        review_ui.render_review_history("left", pane, "project", None)
        self.assertEqual(pane, {"pending": {"operation_id": "pending-operation"}})
        info.assert_called_once()

    @patch("local_storage_ui.st.caption")
    @patch("local_storage_ui.st.checkbox", return_value=True)
    @patch("local_storage_ui.st.button", side_effect=[True, False])
    @patch("local_storage_ui.save_original")
    def test_save_event_without_a_source_does_not_write(
        self, save_original, button, checkbox, caption
    ):
        with patch.object(local_storage_ui.st, "session_state", {}):
            local_storage_ui.render_local_storage(
                Session("uid", "qa@example.invalid", "test", 0), None
            )
        save_original.assert_not_called()


if __name__ == "__main__":
    unittest.main()
