"""C-T01: Unit tests for audit_log.py (UC12, 16.2)."""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from audit_log import (
    AuditPermissionError,
    change_user_role,
    delete_audit_events,
    query_audit_events,
    record_audit_event,
)
from firebase_client import FirebaseRequestError, Session


class AuditLogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner = Session("owner", "owner@test", "token", time.monotonic() + 3600)
        self.other = Session("other", "other@test", "token", time.monotonic() + 3600)

    def test_record_query_filters_and_owner_isolation(self):
        e1 = record_audit_event(
            self.root, self.owner, "view", "study", "study-1", "success",
            reason="opened", occurred_at="2026-11-24T01:00:00Z", event_id="1" * 32,
        )
        e2 = record_audit_event(
            self.root, self.owner, "report_save", "report", "rep-1", "success",
            reason="saved_rev_1", occurred_at="2026-11-24T05:00:00Z", event_id="2" * 32,
        )
        record_audit_event(
            self.root, self.other, "view", "study", "study-1", "success",
            reason="other_user", occurred_at="2026-11-24T03:00:00Z", event_id="3" * 32,
        )
        # Idempotent replay with same event_id succeeds; conflicting overwrite rejected
        self.assertEqual(
            record_audit_event(
                self.root, self.owner, "view", "study", "study-1", "success",
                reason="opened", occurred_at="2026-11-24T01:00:00Z", event_id="1" * 32,
            ),
            e1,
        )
        with self.assertRaises(ValueError):
            record_audit_event(
                self.root, self.owner, "view", "study", "study-1", "denied",
                reason="tampered", occurred_at="2026-11-24T01:00:00Z", event_id="1" * 32,
            )

        all_owner = query_audit_events(self.root, self.owner)
        self.assertEqual([e.event_id for e in all_owner], [e2.event_id, e1.event_id])
        by_target = query_audit_events(self.root, self.owner, target_id="rep-1")
        self.assertEqual([e.event_id for e in by_target], [e2.event_id])
        by_window = query_audit_events(
            self.root, self.owner, start_at="2026-11-24T00:00:00Z", end_at="2026-11-24T02:00:00Z",
        )
        self.assertEqual([e.event_id for e in by_window], [e1.event_id])
        # Owner cannot see other user's events
        self.assertEqual(len(query_audit_events(self.root, self.other)), 1)

    def test_sensitive_secrets_pixels_and_patient_text_are_rejected(self):
        forbidden_payloads = (
            {"password": "pw"},
            {"id_token": "abc"},
            {"patient_name": "홍길동"},
            {"raw": b"DICM-bytes"},
            {"pixels": list(range(300))},
            {"note": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signature12345"},
        )
        for details in forbidden_payloads:
            with self.subTest(details=details), self.assertRaises(ValueError):
                record_audit_event(self.root, self.owner, "view", "study", "s1", "success", details=details)
        with self.assertRaises(ValueError):
            record_audit_event(
                self.root, self.owner, "view", "study", "s1", "success", reason="Bearer secret-token-value",
            )
        self.assertEqual(query_audit_events(self.root, self.owner), [])

    def test_delete_blocked_and_role_change_prevents_escalation(self):
        with self.assertRaises(AuditPermissionError):
            delete_audit_events(self.root, self.owner)

        # Non-admin blocked and audited as access_denied
        with self.assertRaises(AuditPermissionError):
            change_user_role(self.root, self.owner, "reviewer", "target-1", "admin", "self promote")
        # Admin self-escalation blocked and audited as access_denied
        with self.assertRaises(AuditPermissionError):
            change_user_role(self.root, self.owner, "admin", "owner", "admin", "self change")

        denied = query_audit_events(self.root, self.owner, action="access_denied")
        self.assertEqual(len(denied), 2)

        # Admin changing another user succeeds and is audited
        res = change_user_role(self.root, self.owner, "admin", "target-1", "reviewer", "팀 역할 배정")
        self.assertEqual((res["previous_role"], res["new_role"]), ("viewer", "reviewer"))
        changes = query_audit_events(self.root, self.owner, action="role_change")
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].target_id, "target-1")

    def test_remote_mirror_uses_immutable_create_and_expired_session_fails(self):
        with patch("audit_log._request") as req:
            ev = record_audit_event(
                self.root, self.owner, "register", "dicom", "1.2.3", "success",
                project_id="p", mirror_remote=True,
            )
            self.assertEqual(req.call_count, 1)
            write = req.call_args.args[2]["writes"][0]
            self.assertEqual(write["currentDocument"], {"exists": False})
            self.assertIn("/audit_logs/" + ev.event_id, write["update"]["name"])
        with self.assertRaises(FirebaseRequestError):
            record_audit_event(self.root, Session("owner", "e", "t", 0), "view", "study", "s", "success")


if __name__ == "__main__":
    unittest.main()
