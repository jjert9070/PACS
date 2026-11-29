"""Service-level failure, conflict and isolation checks for save_review and load_review (#39 C22-C29).

Same fixture as test_review_store: real temporary originals and result files, real B reader, mocked
Firestore HTTP only. Component tests already cover the transport and file layers; these tests check
that the public service turns each situation into the right SaveResult or LoadResult.
"""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import importlib.util
import json
import unittest
from unittest.mock import patch

from local_storage import LocalStorageError
from review_store import load_review, save_review
import tests.test_review_store as base

# Checked before any test patches sys.modules with a compatibility adapter.
HAS_B_COMPAT = importlib.util.find_spec("processing_compat") is not None


def tree_digest(root):
    """Hashes of originals and result files (not the mock DB file or the retry database)."""
    return {str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file() and path.suffix in (".dcm", ".png", ".jpg")}


class ReviewRecoveryTests(unittest.TestCase):
    setUp = base.ReviewStoreTests.setUp
    history = base.ReviewStoreTests.history

    def save(self, draft=None, version=None, operation="b" * 32):
        return save_review(*self.args, self.draft if draft is None else draft, version, operation)

    def result_files(self):
        return sorted((self.args[2] / "results").rglob("*.png")) if (self.args[2] / "results").exists() else []

    # C22: two writers from the same base version
    def test_second_writer_from_same_base_gets_conflict_and_first_is_kept(self):
        first = self.save()
        self.assertEqual(first["status"], "saved", first)
        other = dict(self.draft, roi=None, roi_statistics=None,
                     processing=replace(self.draft["processing"], roi=None, statistics={}))
        second = self.save(other, None, "c" * 32)
        self.assertEqual((second["status"], second["code"]), ("conflict", "stale_version"))
        self.assertEqual(second["current_version"], first["snapshot"]["version_token"])
        self.assertIsNone(second["snapshot"])
        latest = load_review(*self.args, self.ref, self.key)
        self.assertEqual(latest["snapshot"]["operation_id"], "b" * 32)
        self.assertEqual(latest["snapshot"]["roi"], self.draft["roi"])
        self.assertEqual(self.store.serial, 1)

    # C23: HTTP errors are not conflicts without evidence
    def test_http_errors_without_evidence_stay_failures(self):
        for status, code in ((400, "remote_failure"), (403, "permission_denied"),
                             (409, "remote_failure"), (412, "remote_failure"), (503, "remote_failure")):
            with self.subTest(status=status):
                self.store.error = status
                result = self.save(operation=f"{status:032x}")
                self.assertEqual((result["status"], result["code"]), ("failed", code), result)
                self.assertNotEqual(result["code"], "stale_version")
                self.assertIsNone(result["snapshot"])
        self.store.error = None
        self.assertEqual(self.store.docs, {})

    def test_http_error_after_another_writer_changed_the_head_is_a_real_conflict(self):
        first = self.save()
        token = first["snapshot"]["version_token"]
        edited = dict(self.draft, annotations=[])
        # Another session saves first; this request still carries the older token.
        self.assertEqual(self.save(edited, token, "c" * 32)["status"], "saved")
        stale = self.save(dict(self.draft), token, "d" * 32)
        self.assertEqual((stale["status"], stale["code"]), ("conflict", "stale_version"))
        self.assertNotEqual(stale["current_version"], token)

    def test_failed_follow_up_read_is_not_turned_into_success_or_conflict(self):
        self.store.after_commit_error = 503   # commit lands, response is lost
        commit = self.store.__call__

        def refuse_reads_after_commit(path, session, payload=None):
            if payload is not None:
                try:
                    return commit(path, session, payload)
                finally:
                    self.store.read_error = 403   # the evidence read after the commit is refused
            return commit(path, session, payload)

        with patch("review_commit_transport._request", side_effect=refuse_reads_after_commit):
            result = self.save()
        self.assertEqual(result["status"], "failed", result)
        self.assertNotIn(result["code"], ("ok", "stale_version", "operation_payload_mismatch"))
        self.assertTrue(result["retryable"])

    # C24: each failure stage reports exactly what was saved
    def test_result_file_write_failure_reports_no_saved_file_and_no_metadata(self):
        for error in (LocalStorageError("disk"), OSError("disk full")):
            with self.subTest(error=type(error).__name__), \
                    patch("review_storage.save_original", side_effect=error):
                result = self.save(operation=("e" if isinstance(error, OSError) else "f") * 32)
                self.assertEqual((result["status"], result["code"], result["stage"]),
                                 ("failed", "local_storage_failure", "result_file"), result)
                self.assertFalse(result["file_saved"])
                self.assertIsNone(result["snapshot"])
        self.assertEqual(self.store.docs, {})
        self.assertEqual(self.result_files(), [])

    def test_database_failure_after_file_reports_file_saved_and_metadata_stage(self):
        self.store.error = 503
        result = self.save()
        self.assertEqual((result["status"], result["stage"], result["file_saved"]), ("failed", "metadata", True))
        self.assertEqual(len(self.result_files()), 1)
        self.assertEqual(self.store.docs, {})

    # C26: another user, project, study, object, frame or hash is refused before any write
    def test_requests_for_other_scopes_are_refused_without_writes(self):
        before = tree_digest(self.args[2])
        changes = (({"owner_uid": "someone-else"}, "source_mismatch"),
                   ({"project_id": "other-project"}, "source_mismatch"),
                   ({"study_id": "2.25.999"}, None), ({"object_id": "2.25.998"}, None),
                   ({"frame_index": 1}, "unsupported_frame"),
                   ({"source_id": "0" * 64}, None))
        for change, code in changes:
            with self.subTest(change=change):
                ref = dict(self.ref, **change)
                draft = dict(deepcopy(self.draft), source_ref=ref)
                result = self.save(draft)
                self.assertIn(result["status"], ("rejected", "failed"), result)
                self.assertIsNone(result["snapshot"])
                if code:
                    self.assertEqual(result["code"], code)
        self.assertEqual(self.store.serial, 0)
        self.assertEqual(self.result_files(), [])
        self.assertEqual(tree_digest(self.args[2]), before)

    def test_load_with_another_reference_is_refused(self):
        self.assertEqual(self.save()["status"], "saved")
        for change in ({"owner_uid": "someone-else"}, {"source_id": "0" * 64}, {"object_id": "2.25.998"}):
            with self.subTest(change=change):
                result = load_review(*self.args, dict(self.ref, **change), self.key)
                self.assertNotEqual(result["status"], "ok")
                self.assertIsNone(result["source"])
                self.assertIsNone(result["processing_record"])

    # C27: lost or changed files and unknown stored schema are never shown
    def test_tampered_or_lost_result_and_lost_original_are_not_shown(self):
        self.assertEqual(self.save()["status"], "saved")
        (result_file,) = self.result_files()
        original_bytes = result_file.read_bytes()
        result_file.write_bytes(original_bytes[:-10] + b"0123456789")
        tampered = load_review(*self.args, self.ref, self.key)
        self.assertEqual(tampered["status"], "failed", tampered)
        self.assertIsNone(tampered["processing_record"])
        result_file.unlink()
        lost = load_review(*self.args, self.ref, self.key)
        self.assertEqual((lost["status"], lost["code"]), ("failed", "result_unavailable"))
        result_file.write_bytes(original_bytes)
        self.assertEqual(load_review(*self.args, self.ref, self.key)["status"], "ok")
        (original,) = sorted(self.args[2].rglob(self.ref["source_id"] + ".dcm"))
        original.rename(original.with_suffix(".moved"))
        missing = load_review(*self.args, self.ref, self.key)
        self.assertEqual((missing["status"], missing["code"]), ("failed", "original_unavailable"), missing)
        self.assertIsNone(missing["source"])

    def test_not_found_is_distinct_from_failure(self):
        result = load_review(*self.args, self.ref, "9" * 32)
        self.assertEqual((result["status"], result["code"]), ("not_found", "not_found"))
        self.assertEqual(load_review(*self.args, self.ref, self.key, revision=1)["status"], "not_found")

    def test_unknown_or_incomplete_stored_schema_is_refused(self):
        self.assertEqual(self.save()["status"], "saved")
        head = next(path for path in self.store.docs if "/versions/" not in path)
        snapshot = json.loads(self.store.docs[head]["fields"]["snapshot_json"]["stringValue"])
        for changed in (dict(snapshot, schema="pacs_review_v2"),
                        {key: value for key, value in snapshot.items() if key != "roi_statistics"}):
            with self.subTest(keys=sorted(changed)):
                self.store.docs[head]["fields"]["snapshot_json"]["stringValue"] = json.dumps(changed)
                result = load_review(*self.args, self.ref, self.key)
                self.assertEqual(result["status"], "failed", result)
                self.assertIsNone(result["snapshot"])

    # C28: stored environment is read back as saved, never replaced by the current one
    def test_missing_and_changed_environment_are_read_back_as_saved(self):
        for operation, environment in (("b" * 32, None),
                                       ("c" * 32, {"schema": "b_processing_environment_v1",
                                                   "libraries": {"numpy": "1.0.0", "pillow": "1.0.0"}})):
            with self.subTest(environment=environment):
                draft = dict(self.draft, processing=replace(self.draft["processing"], environment=environment))
                previous = load_review(*self.args, self.ref, self.key)
                token = previous["snapshot"]["version_token"] if previous["status"] == "ok" else None
                saved = self.save(draft, token, operation)
                self.assertEqual(saved["status"], "saved", saved)
                loaded = load_review(*self.args, self.ref, self.key)
                self.assertEqual(loaded["processing_record"].environment, environment)

    @unittest.skipUnless(HAS_B_COMPAT, "B processing_compat is required (run with B's branch merged)")
    def test_new_processing_with_unsupported_version_is_refused(self):
        draft = dict(self.draft, processing=replace(self.draft["processing"], algorithm_version="1.0.0"))
        result = self.save(draft)
        self.assertEqual(result["status"], "rejected", result)
        self.assertEqual(self.store.docs, {})

    # C29: originals and earlier results are never modified or removed
    def test_failures_and_new_versions_do_not_change_originals_or_earlier_results(self):
        before = tree_digest(self.args[2])
        first = self.save()
        after_first = tree_digest(self.args[2])
        self.assertTrue(set(before.items()) <= set(after_first.items()))
        self.store.error = 503
        self.save(dict(self.draft, annotations=[]), first["snapshot"]["version_token"], "c" * 32)
        self.store.error = None
        cleared = dict(self.draft, processing=None, roi=None, roi_statistics=None)
        self.assertEqual(self.save(cleared, first["snapshot"]["version_token"], "d" * 32)["status"], "saved")
        final = tree_digest(self.args[2])
        self.assertTrue(set(after_first.items()) <= set(final.items()))
        earlier = load_review(*self.args, self.ref, self.key, revision=1)
        self.assertEqual(earlier["processing_record"].result.tobytes(), self.draft["processing"].result.tobytes())


if __name__ == "__main__":
    unittest.main()
