"""A's app and review state tests. Explicit adapters never enter production."""

from copy import deepcopy
from contextlib import ExitStack
import os
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from annotation_ui import add_geometry, consume_event
from comparison_state import (accept_load, accept_save, change_view, dirty, draft, freeze_request,
                              make_source_ref, new_pane, processing_record, set_roi)
from firebase_client import FirebaseRequestError, Session
from image_processing import GAUSSIAN_ALGORITHM_ID, GAUSSIAN_ALGORITHM_VERSION
from review_ui import submit
from study_filters import matches, valid_date
from tests.test_patient_study_ui import make_api
from viewer import load_image, sample_image_bytes


def pane_fixture():
    source = load_image("source.png", sample_image_bytes())
    session = Session("owner", "test", "token", float("inf"))
    context = dict(issuer="issuer", patient_id="patient", study_id="study1", series_id="series1",
                   object_id="object1", frame_index=0, source_id=source.source_id)
    return new_pane(source, make_source_ref("p", session, source, context), context)


def saved_result(pane, request, revision=1):
    saved = dict(request["draft"], revision=revision, version_token="v" + str(revision))
    return dict(status="saved", code="ok", snapshot=saved, operation_id=request["operation_id"],
                file_saved=False, stage="complete", current_version=saved["version_token"], retryable=False)


class PaneStateTests(unittest.TestCase):
    def test_failed_save_then_edit_retry_sends_same_immutable_request(self):
        pane = pane_fixture()
        set_roi(pane, [0, 0, 10, 12])
        api = NS(save_review=Mock(return_value=dict(status="failed", snapshot=None)))
        submit(pane, api, "p", NS(uid="owner"))
        first = deepcopy(pane["pending"])
        set_roi(pane, [1, 1, 15, 17])
        api.save_review.return_value = saved_result(pane, first)
        submit(pane, api, "p", NS(uid="owner"), retry=True)
        one, two = api.save_review.call_args_list
        self.assertEqual(one.args[3:], two.args[3:])
        self.assertEqual(pane["roi"], [1, 1, 15, 17])
        self.assertEqual(first["draft"]["roi"], [0, 0, 10, 12])
        self.assertTrue(dirty(pane))
        self.assertEqual(pane["expected_version"], "v1")
        self.assertIsNone(pane["pending"])

    def test_conflict_keeps_draft_version_and_old_receipt_does_not_rollback(self):
        pane = pane_fixture()
        request = freeze_request(pane)
        accept_save(pane, saved_result(pane, request, 3), request)
        set_roi(pane, [0, 0, 2, 3])
        request = freeze_request(pane)
        accept_save(pane, dict(status="conflict", current_version="v4"), request)
        self.assertEqual(pane["expected_version"], "v3")
        self.assertEqual(pane["roi"], [0, 0, 2, 3])
        accept_save(pane, saved_result(pane, request, 1), request)
        self.assertEqual(pane["expected_version"], "v3")
        self.assertTrue(dirty(pane))

    def test_reset_view_keeps_annotations_roi_and_applied_record(self):
        pane = pane_fixture()
        processing_record(pane, GAUSSIAN_ALGORITHM_ID, GAUSSIAN_ALGORITHM_VERSION,
                          {"radius": 1.0}, pane["source"].image.copy(), None)
        set_roi(pane, [0, 0, 4, 5])
        pane["annotations"] = [{"draft": "unchanged"}]
        before = deepcopy(draft(pane))
        change_view(pane, zoom=2.5, turns=3, flip_horizontal=True)
        from comparison_state import VIEW, fingerprint
        change_view(pane, **VIEW)
        self.assertEqual(fingerprint(draft(pane)), fingerprint(before))

    def test_old_events_and_mismatched_load_are_rejected(self):
        pane = pane_fixture()
        event = dict(event_id="old", pane_id="left", source_id=pane["ref"]["source_id"],
                     view_revision=0, tool="select", start=[1, 1], end=[2, 2], image_rect=[0, 0, 10, 10])
        change_view(pane, turns=1)
        with self.assertRaises(ValueError):
            consume_event("left", pane, event, None)
        self.assertFalse(consume_event("left", pane, event, None))
        result = dict(status="ok", source=pane["source"], snapshot=dict(source_ref={}))
        with self.assertRaises(ValueError):
            accept_load(pane, result)

    def test_b_is_called_with_original_geometry_and_calibration(self):
        pane = pane_fixture()
        calibration = {"test": "B calibration"}
        api = NS(calibration_from_metadata=Mock(return_value=calibration),
                 measure_annotation=Mock(return_value={"test": "B result"}))
        geometry = {"kind": "line", "points": [[10, 20], [13, 24]]}
        item = add_geometry(pane, geometry, api)
        api.measure_annotation.assert_called_once_with(pane["ref"], geometry, calibration)
        self.assertEqual(item["measurement"], {"test": "B result"})
        with self.assertRaises(ValueError):
            add_geometry(pane, geometry, None)

    def test_filters_distinguish_unknown_failure_and_loaded_scope(self):
        unknown = {"acquired_on": "", "modalities": ["CT"]}
        known = {"acquired_on": "2026-11-21", "modalities": ["MR"]}
        failed = dict(unknown, error="permission_denied")
        self.assertTrue(matches(unknown, start="2026-11-01"))
        self.assertFalse(matches(unknown, include_unknown=False))
        self.assertFalse(matches(failed, modality="CT"))
        self.assertFalse(matches(None, modality="CT"))
        self.assertTrue(matches(known, start="2026-11-01", end="2026-11-23", modality="mr"))
        self.assertFalse(matches(known, end="2026-11-20"))
        with self.assertRaises(ValueError):
            valid_date("2026-02-30")


class ComparisonScreenTests(unittest.TestCase):
    def setUp(self):
        self.api = make_api()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("patient_study_ui.get_api", return_value=self.api))
        self.stack.enter_context(patch.dict(os.environ, {"PACS_FIREBASE_API_KEY": "test", "PACS_FIREBASE_PROJECT_ID": "p"}))
        self.stack.enter_context(patch("firebase_client.urlopen", side_effect=AssertionError("unexpected external request")))
        # Explicit source-checker adapter so this A-only screen test is stable on a B+C checkout too.
        fake_sources = NS(open_review_context=self.open_context)
        self.stack.enter_context(patch.dict("sys.modules", {
            "review_sources": fake_sources,
            "src.pacs.domains.review.review_sources": fake_sources,
        }))
        self.stack.enter_context(patch("review_ui.get_review_api", return_value=None))

    def open_context(self, project, session, root, ref):
        return (self.api.source if ref["study_id"] == "1.2.3" else self.api.other), None, None

    def app(self):
        app = AppTest.from_file("../app.py", default_timeout=15)
        app.session_state["pacs_session"] = Session("owner", "test", "token", float("inf"))
        app.run()
        app.radio(key="pacs_screen_mode").set_value("두 검사 비교").run()
        app.checkbox(key="patient_ui_enabled").check().run()
        app.button(key="patient_ui_patients_choose_0").click().run()
        return app

    def select(self, app, index, pane):
        app.button(key="patient_ui_studies_choose_" + str(index)).click().run()
        app.button(key="patient_ui_series_choose_0").click().run()
        app.button(key="patient_ui_kind_sample").click().run()
        app.button(key="patient_ui_objects_choose_0").click().run()
        app.button(key="cmp_assign_" + pane).click().run()
        self.assertFalse(app.exception)

    def test_same_patient_two_studies_and_reject_different_patient(self):
        app = self.app()
        self.select(app, 0, "left")
        self.select(app, 1, "right")
        panes = app.session_state["cmp_state"]
        self.assertEqual((panes["left"]["ref"]["study_id"], panes["right"]["ref"]["study_id"]), ("1.2.3", "1.2.4"))
        # Assignment rejects a foreign patient even if a caller supplies a stale selection.
        app.session_state["patient_ui_source"] = self.api.other
        app.session_state["patient_ui_context"] = dict(panes["right"]["context"], issuer="issuer-B")
        app.button(key="cmp_assign_right").click().run()
        self.assertEqual(app.session_state["cmp_state"]["right"]["ref"]["patient_issuer"], "issuer-A")
        self.assertTrue(any("같은 환자" in element.value for element in app.error))
        set_roi(panes["left"], [0, 0, 5, 6])
        app.button(key="patient_ui_patients_choose_1").click().run()
        self.assertEqual(app.session_state["patient_ui_patient"], self.api.patients[0])
        self.assertEqual(app.session_state["cmp_state"]["left"]["roi"], [0, 0, 5, 6])
        app.button(key="patient_ui_allow_discard").click().run()
        app.button(key="patient_ui_patients_choose_1").click().run()
        self.assertEqual(app.session_state["cmp_state"], {"left": None, "right": None})

    def test_active_switch_hidden_widgets_reset_and_screen_mode_preserve_draft(self):
        app = self.app()
        self.select(app, 0, "left")
        self.select(app, 1, "right")
        app.slider(key="cmp_left_view_zoom").set_value(2.0).run()
        app.number_input(key="cmp_left_process_radius").set_value(3.0).run()
        app.button(key="cmp_apply_processing").click().run()
        self.assertFalse(app.exception)
        pane = app.session_state["cmp_state"]["left"]
        set_roi(pane, [0, 0, 10, 12])
        adapter = NS(calibration_from_metadata=lambda *args: {}, measure_annotation=lambda *args:
                     dict(pixel_value=5, pixel_unit="px", physical_value=None, physical_unit=None,
                          calibration_reason="test_unverified"))
        annotation = add_geometry(pane, {"kind": "line", "points": [[10, 20], [13, 24]]}, adapter)
        app.run()
        label_key = "cmp_left_label_" + annotation["annotation_id"]
        app.text_input(key=label_key).set_value("숨겨도 유지되는 주석 초안").run()
        app.radio(key="cmp_active").set_value("right").run()
        app.radio(key="pacs_screen_mode").set_value("단일 영상: 원본 / 처리 결과").run()
        app.radio(key="pacs_screen_mode").set_value("두 검사 비교").run()
        app.radio(key="cmp_active").set_value("left").run()
        self.assertEqual(app.slider(key="cmp_left_view_zoom").value, 2.0)
        self.assertEqual(app.number_input(key="cmp_left_process_radius").value, 3.0)
        self.assertEqual(app.session_state["cmp_state"]["left"]["roi"], [0, 0, 10, 12])
        self.assertEqual(app.text_input(key=label_key).value, "숨겨도 유지되는 주석 초안")
        app.button(key="cmp_reset").click().run()
        self.assertEqual(app.session_state["cmp_state"]["left"]["processing"].parameters, {"radius": 3.0})
        self.assertEqual(app.session_state["cmp_state"]["left"]["roi"], [0, 0, 10, 12])
        self.assertFalse(app.exception)

    def test_dirty_logout_guard_and_owner_project_change_clear_both_panes(self):
        app = self.app()
        self.select(app, 0, "left")
        set_roi(app.session_state["cmp_state"]["left"], [0, 0, 3, 4])
        app.run()
        self.assertTrue(next(button for button in app.button if button.label == "로그아웃").disabled)
        app.session_state["pacs_session"] = Session("new-owner", "other-test", "new-token", float("inf"))
        app.run()
        self.assertEqual(app.session_state["cmp_state"], {"left": None, "right": None})
        self.assertEqual(app.session_state["cmp_owner"], ("p", "new-owner"))
        pane = pane_fixture()
        pane["ref"]["owner_uid"] = "new-owner"
        app.session_state["cmp_state"] = {"left": pane, "right": None}
        with patch.dict(os.environ, {"PACS_FIREBASE_PROJECT_ID": "other-project"}):
            app.run()
            self.assertEqual(app.session_state["cmp_state"], {"left": None, "right": None})
            self.assertEqual(app.session_state["cmp_owner"], ("other-project", "new-owner"))
        self.assertFalse(app.exception)

    def test_one_pane_load_failure_and_logout_cleanup(self):
        app = self.app()
        self.select(app, 0, "left")
        self.select(app, 1, "right")
        panes = app.session_state["cmp_state"]
        accept_load(panes["left"], dict(status="failed", code="original_unavailable"))
        app.run()
        self.assertTrue(any("original_unavailable" in element.value for element in app.error))
        self.assertIsNotNone(app.session_state["cmp_state"]["right"])
        next(button for button in app.button if button.label == "로그아웃").click().run()
        self.assertNotIn("cmp_state", app.session_state)
        self.assertNotIn("pacs_session", app.session_state)

    def test_metadata_filters_failure_and_retry_do_not_invent_zero(self):
        app = self.app()
        self.api.details.get_study_details.side_effect = FirebaseRequestError(403)
        app.button(key="patient_ui_filter_load").click().run()
        app.text_input(key="patient_ui_filter_modality").set_value("CT").run()
        self.assertTrue(any("조건 조회 실패" in element.value for element in app.error))
        self.api.details.get_study_details.side_effect = lambda p, s, sid: NS(details=NS(acquired_on="2026-11-21"))
        app.button(key="patient_ui_filter_load").click().run()
        self.assertFalse(app.error)
        self.assertEqual(len([button for button in app.button if str(button.key).startswith("patient_ui_studies_choose")]), 2)
