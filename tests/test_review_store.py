from copy import deepcopy
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

from review_pending import get_pending_review
from review_store import list_review_versions, load_review, retry_review, save_review
from roi import compare_roi
from tests.test_review_commit_transport import FakeFirestore
import tests.test_review_validation as fixtures


class ReviewStoreTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ReviewDraftTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        env = self.fixture.fixture
        self.args = ("p", env.session, env.root)
        self.draft = self.fixture.draft
        self.ref = self.draft["source_ref"]
        self.key = self.draft["review_id"]
        self.store = FakeFirestore()
        try:
            import processing_compat
        except ModuleNotFoundError:
            adapter = SimpleNamespace(check_compatibility=lambda *args: SimpleNamespace(status="supported"))
            patcher = patch.dict(sys.modules, {"processing_compat": adapter})
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, side_effect in (
            ("review_store._request", self.store),
            ("review_commit_transport._request", self.store),
            ("review_store.request_json", self.history),
        ):
            patcher = patch(target, side_effect=side_effect)
            patcher.start()
            self.addCleanup(patcher.stop)

    def history(self, request):
        return {"documents": [deepcopy(doc) for path, doc in self.store.docs.items() if "/versions/" in path]}

    def test_save_reload_revision_and_stale_edit(self):
        first = save_review(*self.args, self.draft, None, "b" * 32)
        self.assertEqual(first["status"], "saved", first)
        self.assertTrue(first["file_saved"])
        token = first["snapshot"]["version_token"]
        cleared = dict(self.draft, processing=None, roi=None, roi_statistics=None)
        second = save_review(*self.args, cleared, token, "c" * 32)
        self.assertEqual(second["status"], "saved", second)
        latest = load_review(*self.args, self.ref, self.key)
        self.assertEqual(latest["snapshot"]["revision"], 2)
        self.assertIsNone(latest["processing_record"])
        earlier = load_review(*self.args, self.ref, self.key, revision=1)
        self.assertEqual(earlier["source"].source_id, self.ref["source_id"])
        self.assertEqual(earlier["processing_record"].result.tobytes(), self.draft["processing"].result.tobytes())
        self.assertEqual(earlier["processing_record"].environment, self.draft["processing"].environment)
        status = list_review_versions(*self.args[:2], self.ref, self.key)
        self.assertEqual(len(status["versions"]), 2)
        stale = save_review(*self.args, self.draft, token, "d" * 32)
        self.assertEqual(stale["code"], "stale_version")
        reused = save_review(*self.args, self.draft, None, "b" * 32)
        self.assertEqual(reused["status"], "reused", reused)
        self.assertEqual(self.store.serial, 2)

    def test_partial_failure_leaves_retryable_request_and_recovery_clears_it(self):
        self.store.error = 503
        result = save_review(*self.args, self.draft, None, "b" * 32)
        self.assertEqual((result["status"], result["stage"]), ("failed", "metadata"))
        self.assertTrue(result["file_saved"])
        self.assertTrue(result["retryable"])
        self.store.error = None
        project, session, root = self.args
        self.assertEqual(retry_review(root, project, session, "b" * 32).status, "saved")
        with self.assertRaises(ValueError):
            get_pending_review(root, project, session, "b" * 32)

    def test_roi_only_and_processing_only_are_distinct_after_reload(self):
        from dataclasses import replace

        stats = compare_roi(self.fixture.source.image, None, self.draft["roi"])
        stats["source_id"] = self.ref["source_id"]
        roi_only = dict(self.draft, processing=None, roi_statistics=stats)
        first = save_review(*self.args, roi_only, None, "b" * 32)
        self.assertEqual(first["status"], "saved", first)
        loaded = load_review(*self.args, self.ref, self.key)
        self.assertEqual(loaded["snapshot"]["roi_statistics"], stats)
        self.assertIsNone(loaded["processing_record"])
        record = replace(self.draft["processing"], roi=None, statistics={})
        result_only = dict(self.draft, processing=record, roi=None, roi_statistics=None)
        second = save_review(*self.args, result_only, first["snapshot"]["version_token"], "c" * 32)
        self.assertEqual(second["status"], "saved", second)
        loaded = load_review(*self.args, self.ref, self.key)
        self.assertIsNone(loaded["snapshot"]["roi_statistics"])
        self.assertEqual(loaded["processing_record"].result.tobytes(), record.result.tobytes())

    def test_b_annotation_survives_edit_and_removal_in_new_version(self):
        try:
            from measurement_tools import calibration_from_metadata, measure_annotation
        except ModuleNotFoundError:
            self.skipTest("B measurement branch is not installed")
        from review_sources import open_review_context

        _, _, geometry = open_review_context(*self.args, self.ref)
        self.assertIsNotNone(geometry)
        calibration = calibration_from_metadata(self.ref, geometry)
        shape = {"kind": "line", "points": [[0, 0], [3, 4]]}
        item = dict(shape, schema="pacs_annotation_v1", annotation_id="e" * 32, label="line",
                    source_ref=self.ref, calibration=calibration,
                    measurement=measure_annotation(self.ref, shape, calibration))
        draft = dict(self.draft, annotations=[item])
        first = save_review(*self.args, draft, None, "b" * 32)
        self.assertEqual(first["status"], "saved", first)
        forged = dict(item, measurement=dict(item["measurement"], pixel_value=0))
        token = first["snapshot"]["version_token"]
        refused = save_review(*self.args, dict(draft, annotations=[forged]), token, "c" * 32)
        self.assertEqual(refused["status"], "rejected", refused)
        second = save_review(*self.args, dict(draft, annotations=[]), token, "d" * 32)
        self.assertEqual(second["status"], "saved", second)
        self.assertEqual(load_review(*self.args, self.ref, self.key)["snapshot"]["annotations"], [])
        self.assertEqual(load_review(*self.args, self.ref, self.key, 1)["snapshot"]["annotations"], [item])
