"""#105 B1.4, B1.5: runtime inference through a real separate process (the API wiring is a separate PR).

The torch step is replaced by a small script that writes known rows, so no model or torch is needed.
Everything else is the service path: process launch, C's preprocessing and 3D merge, strict checks.
"""

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import time
import unittest

from plugins.dental_measurement.detector import DetectorUnavailable
from plugins.dental_measurement.runtime import PREPROCESSING_VERSION
from plugins.dental_measurement.worker import WorkerSettings, build_runtime
from tests import dental_fixtures as fx

VERSION = "frcnn-r18fpn-scratch-0123456789ab"

ROWS = textwrap.dedent('''
    import json, sys, time
    from pathlib import Path
    import numpy as np
    voxels_path, _weights, out = sys.argv[1:4]
    log = Path(__file__).with_suffix(".calls")
    log.write_text(str(int(log.read_text() or 0) + 1) if log.exists() else "1")
    behaviour = Path(__file__).with_suffix(".mode").read_text().strip()
    if behaviour == "sleep":
        time.sleep(60)
    if behaviour == "fail":
        sys.exit(3)
    if behaviour == "memory":
        block = bytearray(600 * 1024 * 1024)
    depth, rows, cols = np.load(voxels_path)["voxels"].shape
    k0 = depth // 2 - 2
    answer = [[k, rows / 2 - 3, cols / 2 - 3, rows / 2 + 3, cols / 2 + 3, 0.8] for k in range(k0, k0 + 5)]
    Path(out).write_text(json.dumps({"rows": answer}))
''')


class Harness:
    """A model folder (run.json + stand-in weights) and a stand-in torch step whose behaviour can be switched."""

    def __init__(self, test: unittest.TestCase):
        temp = tempfile.TemporaryDirectory()
        test.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.model_dir = self.root / "model"
        self.model_dir.mkdir()
        (self.model_dir / "model.pt").write_bytes(b"stand-in weights")
        digest = hashlib.sha256(b"stand-in weights")
        (self.model_dir / "run.json").write_text(json.dumps({
            "model_version": VERSION, "weights_sha256": digest.hexdigest(), "preprocessing": PREPROCESSING_VERSION}))
        self.script = self.root / "rows.py"
        self.script.write_text(ROWS, encoding="utf-8")
        self.behave("ok")

    def behave(self, mode: str):
        self.script.with_suffix(".mode").write_text(mode)

    def calls(self) -> int:
        path = self.script.with_suffix(".calls")
        return int(path.read_text()) if path.exists() else 0

    def settings(self, **changes) -> WorkerSettings:
        base = WorkerSettings(self.model_dir, Path(sys.executable), factor=2, min_score=0.3, timeout_s=60,
                              rows_script=self.script)
        return replace(base, **changes)


class ProcessWorkerTests(unittest.TestCase):
    """B1.4 and B1.5 with a real separate process."""

    def setUp(self):
        self.harness = Harness(self)
        self.volume = fx.volume((20, 30, 40), (0.5, 0.4, 0.3))

    def code(self, detector):
        with self.assertRaises(DetectorUnavailable) as caught:
            detector.detect(self.volume)
        return caught.exception.code

    def test_a_process_answer_becomes_checked_findings_and_is_reused(self):
        detector = build_runtime(self.harness.settings())
        found = detector.detect(self.volume)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].source, found[0].model_version), ("ai_prediction", VERSION))
        self.assertEqual(detector.detect(self.volume), found)           # cached: the process ran once
        self.assertEqual(self.harness.calls(), 1)

    def test_a_slow_process_tree_is_stopped_and_reported_as_a_timeout(self):
        self.harness.behave("sleep")
        detector = build_runtime(self.harness.settings(timeout_s=3))
        began = time.monotonic()
        self.assertEqual(self.code(detector), "inference_timeout")
        self.assertLess(time.monotonic() - began, 30)
        self.harness.behave("ok")
        self.assertEqual(len(detector.detect(self.volume)), 1)          # the slot was given back

    def test_a_failing_process_is_a_failure_not_an_empty_result(self):
        self.harness.behave("fail")
        self.assertEqual(self.code(build_runtime(self.harness.settings())), "inference_failed")

    @unittest.skipUnless(os.name == "posix", "memory limits are enforced on Linux servers only")
    def test_memory_limit_stops_a_greedy_process(self):
        self.harness.behave("memory")
        self.assertEqual(self.code(build_runtime(self.harness.settings(memory_mb=400))), "inference_failed")

    def test_missing_model_or_environment_is_reported_before_running(self):
        with self.assertRaises(DetectorUnavailable) as caught:
            build_runtime(self.harness.settings(model_dir=self.harness.root / "none"))
        self.assertEqual(caught.exception.code, "model_missing")
        with self.assertRaises(DetectorUnavailable) as caught:
            build_runtime(self.harness.settings(torch_python=self.harness.root / "python.exe"))
        self.assertEqual(caught.exception.code, "worker_missing")
        (self.harness.model_dir / "model.pt").write_bytes(b"changed")
        self.assertEqual(self.code(build_runtime(self.harness.settings())), "model_mismatch")
        self.assertEqual(self.harness.calls(), 0)


if __name__ == "__main__":
    unittest.main()
