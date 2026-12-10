"""Actual A/B/C application flow. Only auth/Firestore transport is simulated."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from streamlit.testing.v1 import AppTest

from annotation_ui import consume_event
from comparison_state import accept_load, dirty, draft, freeze_request, set_roi

try:
    from verification.comparison_fixture import ComparisonFixture
    import measurement_tools
    import review_store
    import processing_compat
except ModuleNotFoundError as error:
    if error.name not in {"review_sources", "review_store", "tests.test_review_commit_transport", "measurement_tools", "processing_compat"}:
        raise
    ComparisonFixture = None


@unittest.skipUnless(ComparisonFixture, "Actual B measurement + latest C review branch required")
class ComparisonIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = ComparisonFixture(Path(self.temp.name))
        self.env.__enter__()
        self.addCleanup(self.env.__exit__, None, None, None)

    def app(self, panes=None):
        app = AppTest.from_file("../app.py", default_timeout=20)
        app.session_state["pacs_session"] = self.env.session
        app.session_state["case_owner"] = self.env.session.uid
        app.session_state["cmp_owner"] = ("p", self.env.session.uid)
        app.session_state["cmp_state"] = panes or self.env.panes()
        app.session_state["pacs_screen_mode"] = "두 검사 비교"
        app.run()
        self.assertFalse(app.exception)
        return app

    def line(self, pane):
        pane["tool"] = "line"
        w, h = pane["source"].image.size
        event = dict(event_id=uuid4().hex, pane_id="left", source_id=pane["ref"]["source_id"],
                     view_revision=pane["view_revision"], tool="line", image_rect=[0, 0, w, h],
                     start=[10.5, 20.5], end=[13.5, 24.5])
        consume_event("left", pane, event, measurement_tools)

    def test_actual_app_ct_mr_measure_save_restart_restore_and_versions(self):
        app = self.app()
        pane = app.session_state["cmp_state"]["left"]
        self.line(pane)
        self.assertEqual(pane["annotations"][0]["measurement"]["pixel_value"], 5)
        # Repository phantoms have no PixelSpacing. Never invent millimetres.
        self.assertIsNone(pane["annotations"][0]["measurement"]["physical_value"])
        self.assertEqual(pane["annotations"][0]["measurement"]["calibration_reason"], "pixel_spacing_absent")
        app.run()
        app.button(key="cmp_apply_processing").click().run()
        self.assertFalse(app.exception)
        pane = app.session_state["cmp_state"]["left"]
        set_roi(pane, [10, 20, 30, 50])
        app.run()
        app.button(key="cmp_save").click().run()
        self.assertFalse(app.exception)
        pane = app.session_state["cmp_state"]["left"]
        self.assertEqual(pane["save_result"]["status"], "saved", pane["save_result"])
        self.assertFalse(dirty(pane))
        review_id = pane["review_id"]
        pixels = pane["processing"].result.tobytes()
        # A fresh Streamlit session reopens C's real result file and stored record.
        fresh = self.app()
        fresh.text_input(key="cmp_left_history_id").set_value(review_id).run()
        fresh.button(key="cmp_load").click().run()
        self.assertFalse(fresh.exception)
        restored = fresh.session_state["cmp_state"]["left"]
        self.assertEqual(restored["annotations"], pane["annotations"])
        self.assertEqual(restored["roi"], pane["roi"])
        self.assertEqual(restored["processing"].result.tobytes(), pixels)
        self.assertEqual(restored["processing"].environment, pane["processing"].environment)
        self.assertFalse(dirty(restored))
        self.assertEqual(fresh.session_state["cmp_state"]["right"]["context"]["modality"], "MR")
        fresh.button(key="cmp_versions").click().run()
        self.assertEqual(len(fresh.session_state["cmp_state"]["left"]["versions"]["versions"]), 1)

    def test_actual_failure_retry_immutable_and_conflict_latest_comparison(self):
        app = self.app()
        pane = app.session_state["cmp_state"]["left"]
        self.line(pane)
        app.run()
        self.env.cloud.reviews.error = 503
        app.button(key="cmp_save").click().run()
        pane = app.session_state["cmp_state"]["left"]
        self.assertEqual(pane["save_result"]["status"], "failed")
        original = deepcopy(pane["pending"])
        pane["annotations"][0]["label"] = "new edit after failed request"
        self.env.cloud.reviews.error = None
        app.button(key="cmp_retry").click().run()
        pane = app.session_state["cmp_state"]["left"]
        self.assertTrue(dirty(pane))
        loaded = review_store.load_review("p", self.env.session, self.env.root, pane["ref"], pane["review_id"])
        self.assertEqual(loaded["snapshot"]["annotations"], original["draft"]["annotations"])
        remote = deepcopy(draft(pane))
        remote["annotations"][0]["label"] = "other writer"
        saved = review_store.save_review("p", self.env.session, self.env.root, remote, pane["expected_version"], uuid4().hex)
        self.assertEqual(saved["status"], "saved", saved)
        old_version = pane["expected_version"]
        app.button(key="cmp_save").click().run()
        self.assertEqual(pane["save_result"]["status"], "conflict")
        app.button(key="cmp_compare_latest").click().run()
        self.assertEqual(pane["latest"]["snapshot"]["annotations"][0]["label"], "other writer")
        self.assertEqual(pane["annotations"][0]["label"], "new edit after failed request")
        self.assertEqual(pane["expected_version"], old_version)
        self.assertFalse(app.exception)

    def test_restart_disk_retry_and_missing_source_preserve_other_pane(self):
        app = self.app()
        pane = app.session_state["cmp_state"]["left"]
        self.line(pane)
        app.run()
        self.env.cloud.reviews.error = 503
        app.button(key="cmp_save").click().run()
        pane = app.session_state["cmp_state"]["left"]
        operation, review_id = pane["pending"]["operation_id"], pane["review_id"]
        self.env.cloud.reviews.error = None
        fresh = self.app()
        fresh.text_input(key="cmp_left_restart_operation").set_value(operation).run()
        fresh.button(key="cmp_restart_retry").click().run()
        self.assertFalse(fresh.exception)
        loaded = review_store.load_review("p", self.env.session, self.env.root, pane["ref"], review_id)
        self.assertEqual(loaded["status"], "ok", loaded)
        # Quarantine the test's original bytes; no other original is touched.
        original = next(self.env.root.rglob(pane["ref"]["source_id"] + ".dcm"))
        original.rename(original.with_suffix(".missing"))
        fresh.text_input(key="cmp_left_history_id").set_value(review_id).run()
        fresh.button(key="cmp_load").click().run()
        self.assertIsNotNone(fresh.session_state["cmp_state"]["left"]["load_error"])
        self.assertIsNone(fresh.session_state["cmp_state"]["right"]["load_error"])
        self.assertEqual(len(fresh.get("component_instance")), 1)
        self.assertFalse(fresh.exception)
