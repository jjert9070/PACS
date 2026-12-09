"""#82: plugin ON/OFF, API checks, inference adapter and storage, on synthetic DICOM through real Core storage."""

from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.config import ApiSettings, load_settings
from api.main import create_app
import dental_finding_store as finding_store
from firebase_client import FirebaseRequestError, Session
from plugins.contracts import volume_snapshot_id
from plugins.dental_measurement.detector import DetectorUnavailable, MockDetector, PrecomputedDetector, build_detector
from plugins.dental_panorama import plugin as panorama_plugin
from plugins.manager import PluginManager
from tests import dental_fixtures as fx
from tests.test_dicom_storage_flow import JsonFirestore
from tests.test_mpr_volume import HIGH, series as make_series

BOTH = ("dental-measurement", "dental-panorama")
AXES = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
BOX = {"center_mm": [0.0, 0.0, 0.0], "size_mm": [4.0, 3.0, 5.0], "axes_lps": AXES}
CURVE = {"control_points": [[-8, 4, 0], [-4, -4, 0], [4, -4, 0], [8, 4, 0]], "above_mm": 4, "below_mm": 4,
         "step_mm": 0.5}
ROI = {"markups": [{"type": "ROI", "roiType": "Box", "coordinateSystem": "RAS", "coordinateUnits": "mm",
                    "center": [-1, -2, 1], "size": [4, 3, 5], "orientation": [1, 0, 0, 0, 1, 0, 0, 0, 1]}]}


class PluginApiCase(unittest.TestCase):
    registered = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = JsonFirestore(self.root / "firestore.json")
        self._tick = 0
        self.fail_commit = None
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in ("patient_study_store", "series_store", "study_image_store", "dicom_instance_store",
                       "viewer_overlay_store", "dental_finding_store"):
            stack.enter_context(patch(module + "._request", side_effect=self._request))
        stack.enter_context(patch("storage_query.request_json", side_effect=self._query))
        self.auth = {"Authorization": "Bearer owner"}
        self.client = self.app(BOTH)
        if PluginApiCase.registered is None:        # register once, then copy: uploading takes seconds
            self._register()
            template = tempfile.TemporaryDirectory()
            unittest.addModuleCleanup(template.cleanup)
            shutil.copytree(self.root, template.name, dirs_exist_ok=True)
            PluginApiCase.registered = (template.name, self.ids, self._tick)
        folder, self.ids, self._tick = PluginApiCase.registered
        shutil.copytree(folder, self.root, dirs_exist_ok=True)

    def app(self, plugins, **changes):
        settings = ApiSettings("pacs-test", "key", self.root, plugins=plugins, **changes)

        def verify(_key, token):
            if token in ("owner", "other"):
                return Session(token, token + "@example.com", token, time.monotonic() + 3600)
            raise FirebaseRequestError(401)

        return TestClient(create_app(settings=settings, token_verifier=verify))

    def _query(self, _request, **_kwargs):
        docs = [deepcopy(d) for n, d in self.store._load().items() if "/dicom_instances/" in n]
        return [{"document": d} for d in sorted(docs, key=lambda d: d["name"])]

    def _request(self, path, session, payload=None):
        if payload is None:
            return self.store(path, session, None)
        docs = self.store._load()
        for write in payload["writes"]:
            old, cond = docs.get(write["update"]["name"]), write.get("currentDocument", {})
            if cond.get("exists") is False and old is not None:
                raise FirebaseRequestError(409)
            if "updateTime" in cond and (old is None or old.get("updateTime") != cond["updateTime"]):
                raise FirebaseRequestError(409)
        if self.fail_commit == "before":
            raise FirebaseRequestError(503)
        self._tick += 1
        stamp = f"2026-11-30T00:{self._tick // 60:02d}:{self._tick % 60:02d}Z"
        for write in payload["writes"]:
            doc = deepcopy(write["update"])
            doc["updateTime"] = stamp
            for transform in write.get("updateTransforms", []):
                doc["fields"][transform["fieldPath"]] = {"timestampValue": stamp}
            docs[doc["name"]] = doc
        self.store.path.write_text(json.dumps(docs), encoding="utf-8")
        if self.fail_commit == "after":
            raise FirebaseRequestError(504)
        return {}

    def _register(self):
        # 24 slices of 48x48, 0.5 mm, centred near the LPS origin; one bright voxel at a known place.
        slices, _ = make_series(count=24, rows=48, columns=48, spacing=(0.5, 0.5), origin=(-12.0, -12.0, -6.0),
                                step=0.5, markers={(12, 24, 24): HIGH})
        first = slices[0]
        self.ids = {"study_id": first.study_uid, "series_uid": first.series_uid, "issuer": first.patient_issuer,
                    "patient_id": first.patient_id, "request_id": "r1"}
        who = {"issuer": first.patient_issuer, "patient_id": first.patient_id}
        self.client.post("/api/v1/patients", headers=self.auth, json=who)
        self.client.post("/api/v1/studies", headers=self.auth, json={"study_id": first.study_uid, **who})
        for n, item in enumerate(slices):
            answer = self.client.post(
                f"/api/v1/studies/{first.study_uid}/series/{first.series_uid}/instances", headers=self.auth,
                data={**who, "allow_multiframe": "false"},
                files={"file": (f"s{n}.dcm", item.original_bytes, "application/dicom")})
            self.assertTrue(answer.json()["completed"])

    def post(self, path, body=None, client=None, headers=None, status=200):
        answer = (client or self.client).post("/api/v1/plugins/" + path, headers=headers or self.auth,
                                              json={**self.ids, **(body or {})})
        self.assertEqual(answer.status_code, status, answer.text[:400])
        return answer.json()

    def code(self, *args, **kwargs):
        return self.post(*args, **kwargs)["detail"]["code"]

    def save(self, client=None, status=200, **changes):
        body = {"source_snapshot_id": self.post("source")["source_snapshot_id"], "findings": [], "arch": None,
                "reason": "첫 저장", "expected_version": None, "operation_id": "1" * 32, **changes}
        return self.post("findings/save", body, client=client, status=status)

    def manual(self, **changes):
        return self.post("dental-measurement/analyze", {"mode": "manual", "boxes": [{**BOX, **changes}]})["cards"]


class OnOffTests(PluginApiCase):
    def test_every_on_off_combination_matches_the_list_and_core_keeps_working(self):
        for enabled in ((), BOTH[:1], BOTH[1:], BOTH):
            with self.subTest(enabled=enabled):
                client = self.app(enabled)
                listed = client.get("/api/v1/plugins", headers=self.auth).json()["plugins"]
                self.assertEqual({p["id"] for p in listed if p["enabled"]}, set(enabled))
                self.assertEqual(client.get("/api/v1/health").status_code, 200)
                volume = client.post(
                    f"/api/v1/studies/{self.ids['study_id']}/series/{self.ids['series_uid']}/vtk-bundle",
                    headers=self.auth, json={"issuer": self.ids["issuer"], "patient_id": self.ids["patient_id"]})
                self.assertEqual(volume.status_code, 200)
                measure = {"mode": "manual", "boxes": [BOX]}
                self.post("dental-measurement/analyze", measure, client, status=200 if BOTH[0] in enabled else 404)
                for path, body in (("guide", {}), ("reconstruct", {"curve": CURVE})):
                    self.post("dental-panorama/" + path, body, client, status=200 if BOTH[1] in enabled else 404)
                self.post("source", client=client, status=200 if enabled else 404)
                self.post("findings/load", client=client, status=200 if enabled else 404)

    def test_direct_call_to_a_disabled_plugin_is_blocked(self):
        off = self.app(())
        self.assertEqual(self.code("dental-measurement/analyze", {"mode": "ai"}, off, status=404), "plugin_disabled")
        self.assertEqual(self.code("dental-panorama/locate", {"artifact_id": "0" * 32, "row": 0, "col": 0}, off,
                                   status=404), "plugin_disabled")

    def test_settings_default_to_off_and_unknown_names_are_ignored(self):
        with patch.dict("os.environ", {"PACS_PLUGINS": "", "PACS_DENTAL_AI_MODE": ""}):
            self.assertEqual((load_settings().plugins, load_settings().dental_ai_mode), ((), "off"))
        with patch.dict("os.environ", {"PACS_PLUGINS": " dental-panorama, os "}), self.assertLogs("plugins.manager"):
            manager = PluginManager(load_settings().plugins)
        self.assertEqual([s.id for s in manager.statuses() if s.enabled], ["dental-panorama"])

    def test_a_plugin_that_fails_to_load_turns_only_itself_off(self):
        with patch.dict(sys.modules, {"plugins.dental_measurement.plugin": None}), self.assertLogs("plugins.manager"):
            manager = PluginManager(BOTH)
        self.assertEqual([(s.enabled, s.reason) for s in manager.statuses()], [(False, "load_failed"), (True, "")])
        with patch.object(panorama_plugin, "API_VERSION", 99):
            self.assertEqual(PluginManager(BOTH).statuses()[1].reason, "version_mismatch")

    def test_starting_core_does_not_import_the_plugins(self):
        code = ("import sys, api.main; print(sorted(m for m in sys.modules if m.startswith('plugins.dental')))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PACS_PLUGINS": ""})
        self.assertEqual(out.stdout.strip(), "[]", out.stderr[-400:])


class AccessTests(PluginApiCase):
    def test_missing_or_bad_token_is_rejected_everywhere(self):
        for path in ("source", "dental-measurement/analyze", "dental-panorama/guide", "dental-panorama/reconstruct",
                     "dental-panorama/locate", "findings/load", "findings/save"):
            with self.subTest(path=path):
                for headers in ({}, {"Authorization": "Bearer nobody"}):
                    answer = self.client.post("/api/v1/plugins/" + path, headers=headers, json=self.ids)
                    self.assertEqual(answer.status_code, 401)
        self.assertEqual(self.client.get("/api/v1/plugins").status_code, 401)

    def test_another_user_or_patient_cannot_open_the_originals(self):
        other = {"Authorization": "Bearer other"}
        self.assertNotEqual(self.client.post("/api/v1/plugins/source", headers=other, json=self.ids).status_code, 200)
        wrong = self.client.post("/api/v1/plugins/source", headers=self.auth, json={**self.ids, "patient_id": "X"})
        self.assertIn(wrong.status_code, (403, 404, 409, 422))

    def test_unknown_request_fields_are_rejected(self):
        self.post("source", {"owner_uid": "other"}, status=422)

    def test_a_second_heavy_request_is_told_to_wait(self):
        entered, release = threading.Event(), threading.Event()

        def slow(*_args, **_kwargs):
            entered.set()
            release.wait(10)
            raise ValueError("stop")

        with patch("api.plugins_router.BUSY_WAIT_SEC", 0.05), \
                patch("api.plugins_router.load_series_volume_with_meta", side_effect=slow):
            first = threading.Thread(target=lambda: self.client.post(
                "/api/v1/plugins/source", headers=self.auth, json=self.ids))
            first.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.code("source", status=429), "busy")
                self.assertEqual(self.client.get("/api/v1/health").status_code, 200)
            finally:
                release.set()
                first.join()
        self.post("source")


class MeasurementApiTests(PluginApiCase):
    def test_expert_label_is_converted_once_and_keeps_its_source(self):
        answer = self.post("dental-measurement/analyze", {"mode": "expert_label", "label_json": json.dumps(ROI)})
        card = answer["cards"][0]
        self.assertEqual(card["finding"]["center_mm"], [1, 2, 1])       # RAS -> LPS flips x and y
        self.assertEqual(card["measurement"]["axis_lengths_mm"], [4, 3, 5])     # not multiplied by 0.5 mm spacing
        self.assertEqual((card["finding"]["source"], card["simulated"], card["placement"]),
                         ("expert_label", False, "inside"))
        self.assertEqual(answer["source"]["request_id"], "r1")
        self.assertEqual(card["finding"]["source_snapshot_id"], answer["source"]["source_snapshot_id"])

    def test_bad_boxes_are_rejected_with_a_stable_code(self):
        cases = (({"size_mm": [0, 1, 1]}, "invalid_value"), ({"axes_lps": [[1, 0, 0]] * 3}, "invalid_axes"),
                 ({"center_mm": [500, 0, 0]}, "outside_volume"), ({"extra": 1}, "invalid_fields"))
        for change, code in cases:
            with self.subTest(code=code):
                self.assertEqual(self.code("dental-measurement/analyze", {"mode": "manual", "boxes": [{**BOX, **change}]},
                                           status=422), code)
        unitless = deepcopy(ROI)
        del unitless["markups"][0]["coordinateUnits"]
        body = {"mode": "expert_label", "label_json": json.dumps(unitless)}
        self.assertEqual(self.code("dental-measurement/analyze", body, status=422), "unsupported_units")
        self.post("dental-measurement/analyze", {**body, "assume_mm": True})

    def test_ai_off_falls_back_to_manual(self):
        answer = self.post("dental-measurement/analyze", {"mode": "ai"})
        self.assertEqual((answer["status"], answer["fallback"]["code"], answer["fallback"]["use"], answer["cards"]),
                         ("unavailable", "detector_off", "manual", []))

    def test_mock_prediction_is_marked_and_score_is_not_an_error_range(self):
        card = self.post("dental-measurement/analyze", {"mode": "ai"}, self.app(BOTH, dental_ai_mode="mock"))["cards"][0]
        self.assertTrue(card["simulated"])
        self.assertEqual(card["finding"]["detector_score"], 0.5)
        self.assertIsNone(card["measurement"]["error_mm"])
        self.assertEqual(card["measurement"]["reliability"], "not_computed")


class RealPredictionPathTests(PluginApiCase):
    def test_prediction_file_reaches_the_card_and_can_be_saved_but_is_not_called_simulated(self):
        from dicom_input import read_dicom
        from ml_training.dental_data import slice_labels
        from ml_training.predictions import findings_from_rows, write_predictions
        from mpr_volume import build_volume
        from plugins.contracts import OrientedBox

        volume = build_volume([read_dicom("x.dcm", p.read_bytes()) for p in self.root.rglob("*.dcm")])
        box = OrientedBox((2.0, -3.0, 1.0), (6.0, 5.0, 4.0), fx.IDENTITY)
        rows = [[k, *rect, 0.6] for k, rect in slice_labels(box, volume).items()]
        folder = self.root / "predictions"
        write_predictions(folder, volume, findings_from_rows(rows, volume, 1, "frcnn-test", 0.3), "frcnn-test")
        client = self.app(BOTH, dental_ai_mode="precomputed", dental_prediction_dir=folder)
        answer = self.post("dental-measurement/analyze", {"mode": "ai"}, client)
        card = answer["cards"][0]
        self.assertEqual((answer["status"], card["simulated"], card["finding"]["model_version"]),
                         ("ok", False, "frcnn-test"))
        self.assertEqual((card["measurement"]["reliability"], card["measurement"]["error_mm"]), ("not_computed", None))
        for value, known in zip(card["finding"]["center_mm"], box.center_mm):
            self.assertAlmostEqual(value, known, delta=0.3)
        self.assertEqual(self.save(client, findings=[card["finding"]])["revision"], 1)
        missing = self.app(BOTH, dental_ai_mode="precomputed", dental_prediction_dir=self.root / "none")
        answer = self.post("dental-measurement/analyze", {"mode": "ai"}, missing)
        self.assertEqual((answer["status"], answer["fallback"]["code"]), ("unavailable", "prediction_missing"))
        self.post("dental-measurement/analyze", {"mode": "manual", "boxes": [BOX]}, missing)


class DetectorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.volume = fx.volume()
        self.snapshot = volume_snapshot_id(self.volume)

    def write(self, **changes):
        item = fx.finding(fx.BOX, self.volume, source="ai_prediction", model_version="m1", detector_score=0.7)
        data = {"schema": "dental_predictions_v1", "model_version": "m1", "preprocessing_version": "p1",
                "source_snapshot_id": self.snapshot, "findings": [item.to_dict()], **changes}
        (self.folder / (self.snapshot[7:] + ".json")).write_text(json.dumps(data), encoding="utf-8")

    def reason(self):
        with self.assertRaises(DetectorUnavailable) as caught:
            PrecomputedDetector(self.folder).detect(self.volume)
        return caught.exception.code

    def test_prediction_file_is_read_for_its_own_original(self):
        self.write()
        found = PrecomputedDetector(self.folder).detect(self.volume)
        self.assertEqual((found[0].model_version, found[0].detector_score), ("m1", 0.7))

    def test_missing_wrong_or_broken_files_are_unavailable(self):
        self.assertEqual(self.reason(), "prediction_missing")
        good = fx.finding(fx.BOX, self.volume, source="ai_prediction", model_version="m1", detector_score=0.7).to_dict()
        for changes in ({"schema": "v0"}, {"source_snapshot_id": "sha256:0"}, {"findings": {}}, {"extra": 1},
                        {"preprocessing_version": ""}, {"model_version": "m2"}, {"findings": [good, good]},
                        {"findings": [{**good, "source": "manual", "model_version": None, "detector_score": None}]},
                        {"findings": [{**good, "center_mm": [900, 0, 0]}]},
                        {"findings": [{**good, "series_uid": "1.2"}]}, {"findings": [good] * 65}):
            with self.subTest(changes=str(changes)[:60]):
                self.write(**changes)
                self.assertEqual(self.reason(), "prediction_invalid")
        (self.folder / (self.snapshot[7:] + ".json")).write_bytes(b"{" * 2000)
        self.assertEqual(self.reason(), "prediction_invalid")

    def test_mock_cannot_pass_as_a_real_prediction(self):
        mock = MockDetector().detect(self.volume)[0]
        self.assertTrue((mock.model_version or "").startswith("mock-"))
        self.write(model_version=mock.model_version, findings=[mock.to_dict()])
        self.assertEqual(self.reason(), "prediction_invalid")

    def test_unknown_or_incomplete_mode_is_off(self):
        for mode, folder in (("off", None), ("precomputed", None), ("yolo", self.folder)):
            with self.assertRaises(DetectorUnavailable):
                build_detector(mode, folder)


class PanoramaApiTests(PluginApiCase):
    def test_large_panorama_preserves_physical_geometry_without_running_ai(self):
        native = self.post("source")
        with patch("src.pacs.domains.imaging.mpr_volume.MAX_VOLUME_VOXELS", 20_000):
            source = self.post("findings/load")["source"]
            self.assertEqual(source["source_dimensions"], [48, 48, 24])
            self.assertEqual(source["shape"], [24, 24, 24])
            self.assertEqual(source["source_snapshot_id"], native["source_snapshot_id"])
            for actual, expected in zip(source["center_lps"], native["center_lps"]):
                self.assertAlmostEqual(actual, expected)
            guide = self.post("dental-panorama/guide")
            self.assertEqual((guide["width"], guide["height"], guide["slice_count"]), (24, 24, 24))
            self.post("dental-panorama/auto-curve")
            made = self.post("dental-panorama/reconstruct", {"curve": CURVE})
            place = self.post("dental-panorama/locate", {"artifact_id": made["artifact_id"], "row": 8, "col": 0})
            self.assertEqual(place["cross_section"]["center_mm"], [-8, 4, 0])
            section = self.client.post(
                f"/api/v1/studies/{self.ids['study_id']}/series/{self.ids['series_uid']}/mpr-fallback",
                headers=self.auth, json={"issuer": self.ids["issuer"], "patient_id": self.ids["patient_id"],
                                         "mode": "oblique", "size": [24, 24], "step_mm": 0.5,
                                         "allow_reduced": True, **place["cross_section"]})
            self.assertEqual(section.status_code, 200, section.text[:400])
            self.assertEqual(section.json()["derivation"]["source_dimensions"], [48, 48, 24])
            self.assertEqual(self.save(arch=CURVE)["status"], "saved")
            self.post("dental-measurement/analyze", {"mode": "ai"}, status=422)

    def test_guide_maps_pixels_to_the_drawing_plane(self):
        answer = self.post("dental-panorama/guide", {"index": 12, "slab_mm": 0})
        point = [o + 24 * r + 10 * c for o, r, c in
                 zip(answer["origin_lps"], answer["row_step_lps"], answer["column_step_lps"])]
        self.assertEqual((point, answer["up"]), ([-7, 0, 0], [0, 0, 1]))
        self.assertEqual((answer["width"], answer["height"], answer["slice_count"]), (48, 48, 24))
        for body in ({"index": 24}, {"index": -1}, {"slab_mm": 31}):
            self.assertEqual(self.code("dental-panorama/guide", body, status=422), "invalid_value")

    def test_guide_slab_is_a_maximum_over_the_named_slices(self):
        volume = fx.volume((5, 3, 4))
        volume.voxels[3, 1, 2] = 7
        self.assertEqual(panorama_plugin.guide(volume, 2, 0)["pixels"].max(), 0)
        wide = panorama_plugin.guide(volume, 2, 1.0)
        self.assertEqual((wide["pixels"][1, 2], wide["derivation"]["slab_slices"]), (7, [1, 3]))

    def test_head_direction_follows_the_patient_and_non_axial_is_refused(self):
        down = fx.volume((5, 6, 7), axes=((1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, -1.0)))
        self.assertEqual(panorama_plugin.head_direction(down).tolist(), [0, 0, 1])
        side = fx.volume((5, 6, 7), axes=((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)))
        with self.assertRaises(ValueError) as caught:
            panorama_plugin.head_direction(side)
        self.assertEqual(getattr(caught.exception, "code"), "unsupported_orientation")

    def test_drawing_direction_does_not_mirror_the_panorama(self):
        forward = self.post("dental-panorama/reconstruct", {"curve": CURVE})
        backward = self.post("dental-panorama/reconstruct",
                             {"curve": {**CURVE, "control_points": CURVE["control_points"][::-1]}})
        self.assertEqual(forward["sampling_id"], backward["sampling_id"])
        self.assertEqual(forward["spec"]["control_points"][0], [-8, 4, 0])

    def test_click_returns_the_point_depth_and_plane(self):
        made = self.post("dental-panorama/reconstruct", {"curve": CURVE})
        body = {"artifact_id": made["artifact_id"], "row": 8, "col": 0}
        place = self.post("dental-panorama/locate", body)
        self.assertEqual((place["point_lps"], place["depth_source"], place["sampling_id"]),
                         ([-8, 4, 0], "curve", made["sampling_id"]))
        self.assertEqual(place["cross_section"]["center_mm"], [-8, 4, 0])
        self.assertEqual(self.post("dental-panorama/locate", {**body, "depth_mm": 1.5})["depth_source"], "given")
        self.assertEqual(self.code("dental-panorama/locate", {**body, "row": 99}, status=422), "invalid_value")

    def test_artifact_is_private_to_its_user_and_series(self):
        body = {"artifact_id": self.post("dental-panorama/reconstruct", {"curve": CURVE})["artifact_id"],
                "row": 0, "col": 0}
        self.assertEqual(self.code("dental-panorama/locate", body, headers={"Authorization": "Bearer other"},
                                   status=404), "artifact_expired")
        self.assertEqual(self.code("dental-panorama/locate", {**body, "series_uid": "1.2"}, status=404),
                         "artifact_expired")

    def test_changed_originals_invalidate_the_artifact(self):
        body = {"artifact_id": self.post("dental-panorama/reconstruct", {"curve": CURVE})["artifact_id"],
                "row": 0, "col": 0}
        docs = self.store._load()
        docs.pop(next(n for n in docs if "/dicom_instances/" in n))
        self.store.path.write_text(json.dumps(docs), encoding="utf-8")
        self.assertEqual(self.code("dental-panorama/locate", body, status=409), "source_changed")
        self.assertEqual(self.code("dental-panorama/locate", body, status=404), "artifact_expired")

    def test_cache_drops_the_oldest_artifact(self):
        with patch("api.plugins_router.MAX_CACHE_BYTES", 1):
            old = self.post("dental-panorama/reconstruct", {"curve": CURVE})["artifact_id"]
            new = self.post("dental-panorama/reconstruct", {"curve": CURVE})["artifact_id"]
            self.assertEqual(self.code("dental-panorama/locate", {"artifact_id": old, "row": 0, "col": 0}, status=404),
                             "artifact_expired")
            self.post("dental-panorama/locate", {"artifact_id": new, "row": 0, "col": 0})

    def test_findings_are_drawn_only_for_the_same_original(self):
        near = self.manual(center_mm=[0.0, -5.5, 0.0], size_mm=[2, 2, 2])[0]["finding"]
        far = self.manual(center_mm=[0.0, 8.0, 0.0], size_mm=[2, 2, 2])[0]["finding"]
        made = self.post("dental-panorama/reconstruct", {"curve": CURVE, "findings": [near, far]})
        seen, hidden = made["overlay"]
        self.assertTrue(seen["visible"])
        self.assertAlmostEqual(seen["center"][0], 8)
        self.assertAlmostEqual(seen["center"][1], (made["width"] - 1) / 2, delta=1)
        self.assertEqual((hidden["visible"], "bounds" in hidden), (False, False))
        self.assertEqual(self.code("dental-panorama/reconstruct", {"curve": CURVE, "findings": [
            {**near, "source_snapshot_id": "sha256:0"}]}, status=409), "source_mismatch")

    def test_panorama_works_without_the_measurement_plugin(self):
        self.post("dental-panorama/reconstruct", {"curve": CURVE}, self.app(BOTH[1:]))

    def test_bad_curves_are_rejected(self):
        for change, code in (({"control_points": CURVE["control_points"][:2]}, "invalid_curve"),
                             ({"up": [0, 1, 0]}, "invalid_axes"), ({"zoom": 1}, "invalid_fields"),
                             ({"control_points": [[-100, 4, 0], [-90, 0, 0], [-80, 4, 0]]}, "outside_volume")):
            with self.subTest(code=code):
                self.assertEqual(self.code("dental-panorama/reconstruct", {"curve": {**CURVE, **change}}, status=422),
                                 code)

    def test_auto_curve_falls_back_to_manual_on_low_signal_volume(self):
        answer = self.post("dental-panorama/auto-curve", {"slab_mm": 6.0})
        self.assertEqual(answer["status"], "unavailable")
        self.assertEqual(answer["control_points"], [])
        self.assertEqual(answer["fallback"]["use"], "manual")
        self.assertEqual(self.code("dental-panorama/auto-curve", {}, self.app(BOTH[:1]), status=404), "plugin_disabled")

    def test_auto_curve_extracts_arch_and_feeds_reconstruct(self):
        from tests.test_dental_auto_arch import make_arch_volume

        arch_vol, _ = make_arch_volume()
        with unittest.mock.patch("api.plugins_router.load_series_volume_with_meta",
                                 return_value=(arch_vol, [], {"z_spacing_verified": True})):
            answer = self.post("dental-panorama/auto-curve", {"slab_mm": 8.0, "num_points": 9})
            self.assertEqual(answer["status"], "ok")
            self.assertIsNone(answer["fallback"])
            self.assertEqual(len(answer["control_points"]), 9)
            rebuilt = self.post("dental-panorama/reconstruct", {
                "curve": {"control_points": answer["control_points"], "above_mm": 6.0, "below_mm": 6.0,
                          "step_mm": 0.4, "thickness_mm": 4.0, "mode": "mean"},
            })
            self.assertGreater(rebuilt["valid_fraction"], 0.5)


class StorageApiTests(PluginApiCase):
    def test_save_load_and_stale_version(self):
        findings = [c["finding"] for c in self.manual()]
        saved = self.save(findings=findings, arch=CURVE)
        self.assertEqual((saved["status"], saved["revision"]), ("saved", 1))
        loaded = self.post("findings/load")
        self.assertEqual((loaded["findings"], loaded["version_token"]), (findings, saved["version_token"]))
        self.assertEqual(loaded["cards"][0]["measurement"]["axis_lengths_mm"], [4, 3, 5])
        self.assertEqual(loaded["arch"]["control_points"], CURVE["control_points"])
        self.post("dental-panorama/reconstruct", {"curve": loaded["arch"]})
        stale = self.save(findings=[], operation_id="2" * 32, status=409)["detail"]
        self.assertEqual((stale["code"], stale["current_version"]), ("stale_version", saved["version_token"]))
        self.assertEqual(self.post("findings/load")["findings"], findings)
        second = self.save(findings=[], operation_id="3" * 32, expected_version=saved["version_token"], reason="삭제")
        self.assertEqual(second["revision"], 2)
        self.assertEqual(sum("/dental_findings/" in n and "/versions/" in n for n in self.store._load()), 2)

    def test_retry_of_the_same_save_is_idempotent_and_changed_content_is_refused(self):
        findings = [c["finding"] for c in self.manual()]
        first = self.save(findings=findings)
        again = self.save(findings=findings)
        self.assertEqual((again["status"], again["version_token"]), ("reused", first["version_token"]))
        self.assertEqual(self.save(findings=[], status=409)["detail"]["code"], "operation_payload_mismatch")

    def test_lost_answer_is_recovered_and_a_real_failure_is_reported(self):
        self.fail_commit = "after"
        self.assertEqual(self.save()["status"], "reused")
        self.fail_commit = "before"
        # An upstream Firestore 503 is reported as 503 (temporarily unavailable), not a generic 502.
        self.save(operation_id="4" * 32, expected_version=self.post("findings/load")["version_token"], status=503)
        self.fail_commit = None
        self.assertEqual(self.post("findings/load")["revision"], 1)

    def test_drawings_and_dental_results_do_not_share_documents(self):
        self.save(findings=[c["finding"] for c in self.manual()])
        self.assertFalse([n for n in self.store._load() if "/viewer_overlays/" in n])

    def test_wrong_original_or_forged_prediction_is_not_saved(self):
        finding = self.manual()[0]["finding"]
        self.assertEqual(self.save(source_snapshot_id="sha256:0", status=409)["detail"]["code"], "source_mismatch")
        self.assertEqual(self.save(findings=[{**finding, "series_uid": "1.2"}], status=409)["detail"]["code"],
                         "source_mismatch")
        forged = {**finding, "source": "ai_prediction", "model_version": "m1", "detector_score": 0.9}
        self.assertEqual(self.save(findings=[forged], status=422)["detail"]["code"], "invalid_source")

    def test_server_prediction_can_be_saved_but_not_edited(self):
        mock = self.app(BOTH, dental_ai_mode="mock")
        item = self.post("dental-measurement/analyze", {"mode": "ai"}, mock)["cards"][0]["finding"]
        edited = {**item, "size_mm": [1, 1, 1]}
        self.assertEqual(self.save(mock, findings=[edited], status=422)["detail"]["code"], "invalid_source")
        saved = self.save(mock, findings=[item])
        self.save(findings=[item], operation_id="5" * 32, expected_version=saved["version_token"])  # AI off later
        self.assertTrue(self.post("findings/load")["cards"][0]["simulated"])

    def test_turning_a_plugin_off_keeps_its_saved_part(self):
        findings = [c["finding"] for c in self.manual()]
        saved = self.save(findings=findings, arch=CURVE)
        only_panorama = self.app(BOTH[1:])
        self.assertEqual(self.post("findings/load", client=only_panorama)["findings"], findings)
        second = self.save(only_panorama, findings=[], arch=None, operation_id="6" * 32,
                           expected_version=saved["version_token"])
        self.assertEqual((second["findings"], second["arch"]), (findings, None))
        only_measure = self.app(BOTH[:1])
        third = self.save(findings=findings, arch=CURVE, operation_id="7" * 32,
                          expected_version=second["version_token"])
        kept = self.save(only_measure, findings=[], arch=None, operation_id="8" * 32,
                         expected_version=third["version_token"])
        self.assertEqual((kept["findings"], kept["arch"]["control_points"]), ([], CURVE["control_points"]))

    def test_reason_is_required_and_other_users_see_nothing(self):
        self.save(reason="   ", status=422)
        self.save(findings=[c["finding"] for c in self.manual()])
        ref = {"project_id": "pacs-test", "issuer": "i", "patient_id": "p", "study_id": "1.2", "series_uid": "1.3",
               "frame_uid": "1.4", "snapshot_id": "s"}
        owner, other = (Session(u, u, u, time.monotonic() + 60) for u in ("owner", "other"))
        self.assertNotEqual(finding_store.source_ref(session=owner, **ref), finding_store.source_ref(session=other, **ref))

    def test_rules_allow_exactly_the_stored_fields(self):
        self.save(findings=[c["finding"] for c in self.manual()])
        doc = next(d for n, d in self.store._load().items() if "/dental_findings/" in n)
        rules = (Path(__file__).parents[1] / "firestore.rules").read_text(encoding="utf-8")
        block = rules[rules.index("/dental_findings/{findingKey}"):]
        listed = block[block.index("let fields = [") + 14:block.index("];")]
        self.assertEqual({f.strip().strip("'") for f in listed.split(",")}, set(doc["fields"]))
        self.assertIn(f"content_json.size() <= {finding_store.MAX_CONTENT_JSON}", block)
        self.assertIn(f"reason.size() <= {finding_store.MAX_REASON}", block)


if __name__ == "__main__":
    unittest.main()
