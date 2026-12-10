"""Exhaustive correspondence tests between ReviewRecoveryRules.lean and C review storage."""

from copy import deepcopy
from itertools import product
import unittest
from unittest.mock import patch

from firebase_client import FirebaseRequestError, Session
import review_commit_transport as transport
from review_commit import review_commit
from review_pending import get_pending_review
from review_store import save_review
from local_storage import LocalStorageError
import tests.test_review_store as store_tests


RECOVERABLE_STATUSES = (None, 400, 403, 409, 412, 500, 502, 503, 504)
WRITE_STATUSES = (None, 400, 401, 403, 404, 409, 412, 429, 500, 502, 503, 504)
RECEIPT_READS = (
    ("found", True, True),
    ("found", True, False),
    ("found", False, True),
    ("failed", 404, None),
    ("failed", 403, None),
    ("failed", 500, None),
    ("failed", None, None),
)
HEAD_READS = (
    ("found", "v1"),
    ("found", "v2"),
    ("failed", 404),
    ("failed", 403),
    ("failed", 503),
    ("failed", None),
)


def lean_recover_commit(write_status, expected, receipt, head):
    """Direct mirror of PacsRules.ReviewRecovery.recoverCommit."""
    if write_status not in RECOVERABLE_STATUSES:
        return ("requestError", write_status)
    r_kind, r_a, r_b = receipt
    if r_kind == "found":
        identity_ok, payload_ok = r_a, r_b
        if not identity_ok:
            return ("requestError", None)
        if not payload_ok:
            return ("conflict", "operation_payload_mismatch")
        return ("reused", "ok")
    read_status = r_a
    if read_status != 404:
        return ("requestError", read_status)
    h_kind, h_val = head
    if h_kind == "failed":
        if h_val == 404:
            return ("requestError", write_status)
        return ("requestError", h_val)
    latest_token = h_val
    if expected is None or latest_token != expected:
        return ("conflict", "stale_version")
    return ("requestError", write_status)


def _doc(name, fields, token):
    out = deepcopy(fields)
    out["saved_at"] = {"timestampValue": "2026-11-23T00:00:00Z"}
    return {"name": name, "fields": out, "updateTime": token}


class LeanReviewRecoveryTests(unittest.TestCase):
    def test_commit_review_recovery_matches_lean_model_exhaustively(self):
        session = Session("user-1", "user-1@example.com", "tok-1", 10**12)
        snapshot = {"schema": "pacs_review_v1", "review_id": "a" * 32, "note": "checked"}
        op_id = "b" * 32
        count = 0

        for write_status, expected, receipt, head in product(
            WRITE_STATUSES, (None, "v1"), RECEIPT_READS, HEAD_READS
        ):
            revision = 1 if expected is None else 2
            payload = review_commit("proj-1", session, snapshot, expected, op_id, revision)
            head_path = payload["writes"][0]["update"]["name"]
            version_path = payload["writes"][1]["update"]["name"]
            fields = payload["writes"][1]["update"]["fields"]

            def fake_request(path, req_session, body=None):
                if body is not None:
                    raise FirebaseRequestError(write_status)
                if path == version_path:
                    r_kind, r_a, r_b = receipt
                    if r_kind == "failed":
                        raise FirebaseRequestError(r_a)
                    rec_fields = deepcopy(fields)
                    if not r_a:
                        rec_fields["operation_id"] = {"stringValue": "f" * 32}
                    elif not r_b:
                        rec_fields["request_hash"] = {"stringValue": "0" * 64}
                    return _doc(version_path, rec_fields, "v-receipt")
                if path == head_path:
                    h_kind, h_val = head
                    if h_kind == "failed":
                        raise FirebaseRequestError(h_val)
                    return _doc(head_path, fields, h_val)
                raise AssertionError(f"unexpected path: {path}")

            with self.subTest(
                write_status=write_status, expected=expected, receipt=receipt, head=head
            ), patch.object(transport, "_request", side_effect=fake_request):
                try:
                    outcome = transport.commit_review(
                        "proj-1", session, snapshot, expected, op_id, revision
                    )
                    observed = (outcome.status, outcome.code)
                except FirebaseRequestError as error:
                    observed = ("requestError", error.status)
                expected_outcome = lean_recover_commit(write_status, expected, receipt, head)
                self.assertEqual(observed, expected_outcome)
                count += 1

        self.assertEqual(count, len(WRITE_STATUSES) * 2 * len(RECEIPT_READS) * len(HEAD_READS))

    def test_save_review_stages_match_lean_classify_save(self):
        fixture = store_tests.ReviewStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        args, draft = fixture.args, fixture.draft

        # 1. Validation rejected
        rejected = save_review(*args, dict(draft, schema="bad"), None, "1" * 32)
        self.assertEqual(
            (rejected["status"], rejected["stage"], rejected["file_saved"], rejected["retryable"]),
            ("rejected", "validation", False, False),
        )

        # 2. Result file write failure clears pending_reviews (pendingKept == retryable == False)
        with patch("review_storage.save_original", side_effect=LocalStorageError("disk")):
            file_failed = save_review(*args, draft, None, "2" * 32)
        self.assertEqual(
            (file_failed["status"], file_failed["stage"], file_failed["file_saved"], file_failed["retryable"]),
            ("failed", "result_file", False, False),
        )
        with self.assertRaises(ValueError):
            get_pending_review(args[2], args[0], args[1], "2" * 32)

        # 3. Metadata commit failure keeps pending_reviews (pendingKept == retryable == True)
        fixture.store.error = 503
        meta_failed = save_review(*args, draft, None, "3" * 32)
        fixture.store.error = None
        self.assertEqual(
            (meta_failed["status"], meta_failed["stage"], meta_failed["file_saved"], meta_failed["retryable"]),
            ("failed", "metadata", True, True),
        )
        self.assertEqual(get_pending_review(args[2], args[0], args[1], "3" * 32).operation_id, "3" * 32)

        # 4. Successful save and idempotent reuse clear pending_reviews
        saved = save_review(*args, draft, None, "4" * 32)
        self.assertEqual(
            (saved["status"], saved["stage"], saved["file_saved"], saved["retryable"]),
            ("saved", "complete", True, False),
        )
        with self.assertRaises(ValueError):
            get_pending_review(args[2], args[0], args[1], "4" * 32)

        # 5. Conflicting payload on same operation_id clears pending_reviews so valid retry still returns reused
        conflict = save_review(
            *args, dict(draft, processing=None, roi=None, roi_statistics=None), None, "4" * 32
        )
        self.assertEqual(
            (conflict["status"], conflict["code"], conflict["retryable"]),
            ("conflict", "operation_payload_mismatch", False),
        )
        with self.assertRaises(ValueError):
            get_pending_review(args[2], args[0], args[1], "4" * 32)

        reused = save_review(*args, draft, None, "4" * 32)
        self.assertEqual(
            (reused["status"], reused["stage"], reused["file_saved"], reused["retryable"]),
            ("reused", "complete", True, False),
        )

        # 6. Reusing create operation_id with update expected_version is conflict, not invalid_input
        parity_conflict = save_review(*args, draft, saved["snapshot"]["version_token"], "4" * 32)
        self.assertEqual(
            (parity_conflict["status"], parity_conflict["code"], parity_conflict["retryable"]),
            ("conflict", "operation_payload_mismatch", False),
        )


if __name__ == "__main__":
    unittest.main()
