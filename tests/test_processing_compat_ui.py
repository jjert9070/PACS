"""P03 screen wiring (A-owned gaussian_ui.py). Delivered by B as a patch for A; needs processing_compat.py from B."""

import json
import unittest

from PIL import Image
from streamlit.testing.v1 import AppTest

from case_records import ProcessingRecord
from gaussian_ui import PREFIX
try:
    from processing_compat import ENVIRONMENT_SCHEMA, library_versions, processing_environment
except ModuleNotFoundError as error:
    if error.name != "processing_compat":
        raise
    raise unittest.SkipTest("B processing_compat branch is required for P03 integration")
from viewer import load_image, sample_image_bytes


def environment(**overrides):
    libraries = {name: version for name, version in library_versions().items()}
    libraries.update(overrides)
    return {"schema": ENVIRONMENT_SCHEMA, "libraries": libraries}



SCRIPT = '''import streamlit as st
from viewer import render_viewer
from gaussian_ui import process_gaussian, render_gaussian_controls
render_viewer(processor=process_gaussian, processing_controls=render_gaussian_controls,
              stored_source=st.session_state.get('test_stored_source'))
'''


class ProcessingCompatibilityWebTests(unittest.TestCase):
    def stored_app(self):
        source = load_image("stored.png", sample_image_bytes())
        app = AppTest.from_string(SCRIPT, default_timeout=15)
        app.session_state["test_stored_source"] = source
        app.run()
        app.radio(key="viewer_mode").set_value("로컬 저장 영상").run()
        return app, source

    def restore(self, app, source, algorithm_id, version, parameters, environment=None, via_record=False):
        restored = {"source_id": source.source_id, "algorithm_id": algorithm_id, "parameters": parameters}
        if via_record:
            # C's current restore dict has no version; B reads it from C's stored record.
            app.session_state["viewer_stored_processing"] = ProcessingRecord(
                source.source_id, algorithm_id, version, parameters, Image.new("RGB", source.image.size))
        else:
            restored["algorithm_version"] = version
            if environment is not None:
                restored["environment"] = environment
        app.session_state["viewer_restore_controls"] = restored
        app.run()

    def test_applied_result_keeps_environment_without_roi(self):
        app = AppTest.from_string(SCRIPT, default_timeout=15).run()
        app.radio(key="viewer_mode").set_value("합성 예시").run()
        for label, key, value, algorithm_id in (
            ("가우시안", "radius", 2.0, "gaussian_blur"),
            ("감마 보정", "gamma", 0.5, "gamma_correction"),
            ("임계값 분할", "threshold", 128, "threshold_segmentation"),
        ):
            with self.subTest(algorithm=label):
                app.selectbox(key=PREFIX + "algorithm").set_value(label).run()
                app.number_input(key=PREFIX + key).set_value(value).run()
                app.button(key=PREFIX + "apply").click().run()
                applied = app.session_state[PREFIX + "applied"]
                self.assertNotIn("viewer_roi_bounds", app.session_state)
                self.assertEqual(applied["environment"], processing_environment(algorithm_id))

    def test_unsupported_version_is_not_restored_and_reason_is_shown(self):
        for via_record in (False, True):
            with self.subTest(via_record=via_record):
                app, source = self.stored_app()
                self.restore(app, source, "gaussian_blur", "1.0.0", {"radius": 3.0}, via_record=via_record)
                warning = " ".join(item.value for item in app.warning)
                self.assertIn("새 설정을 선택하세요", warning)
                self.assertIn("1.0.0", warning)
                self.assertIn("2.0.0", warning)
                self.assertEqual(app.number_input(key=PREFIX + "radius").value, 1.0)
                self.assertNotIn(PREFIX + "result", app.session_state)
                self.assertNotIn(PREFIX + "applied", app.session_state)

    def test_supported_record_restores_controls_without_running(self):
        app, source = self.stored_app()
        self.restore(app, source, "threshold_segmentation", "1.0.0", {"threshold": 200},
                     environment=processing_environment("threshold_segmentation"))
        self.assertEqual(app.selectbox(key=PREFIX + "algorithm").value, "임계값 분할")
        self.assertEqual(app.number_input(key=PREFIX + "threshold").value, 200)
        self.assertNotIn(PREFIX + "result", app.session_state)
        self.assertFalse(app.warning)

    def test_old_record_without_environment_is_labelled(self):
        app, source = self.stored_app()
        self.restore(app, source, "gamma_correction", "1.0.0", {"gamma": 0.5})
        self.assertEqual(app.number_input(key=PREFIX + "gamma").value, 0.5)
        self.assertTrue(any("환경 정보 없음" in item.value for item in app.caption))

    def test_changed_environment_is_explained_and_cleared_by_new_apply(self):
        app, source = self.stored_app()
        self.restore(app, source, "gaussian_blur", "2.0.0", {"radius": 2.0},
                     environment=environment(opencv="4.11.0"))
        self.assertEqual(app.number_input(key=PREFIX + "radius").value, 2.0)
        notice = " ".join(item.value for item in app.info)
        self.assertIn("재현 조건이 달라졌습니다", notice)
        self.assertIn("opencv: 저장 당시 4.11.0", notice)
        app.button(key=PREFIX + "apply").click().run()
        self.assertNotIn(PREFIX + "stored_check", app.session_state)
        self.assertFalse(any("재현 조건이 달라졌습니다" in item.value for item in app.info))
        self.assertIn("environment", app.session_state[PREFIX + "applied"])


if __name__ == "__main__":
    unittest.main()
