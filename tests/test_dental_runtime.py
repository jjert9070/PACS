"""#105 B1/B4: live inference adapter with fake workers. No model, no torch, synthetic volumes only."""

import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest

from ml_training.predictions import write_predictions
from plugins.contracts import OrientedBox, volume_snapshot_id
from plugins.dental_measurement import plugin
from plugins.dental_measurement.detector import DetectorUnavailable, MockDetector, PrecomputedDetector
from plugins.dental_measurement.runtime import PREPROCESSING_VERSION, ModelCard, RuntimeDetector, file_sha256
from tests import dental_fixtures as fx

VERSION = "frcnn-r18fpn-scratch-0123456789ab"
DIGEST = "ab" * 32
CARD = ModelCard(VERSION, DIGEST)


def prediction(volume, n=0, **changes):
    box = OrientedBox((float(n), 0.0, 0.0), (4.0, 3.0, 5.0), fx.IDENTITY)
    values = {"source": "ai_prediction", "model_version": VERSION, "detector_score": 0.8, "finding_id": f"ai-{n}",
              "region": None}
    return fx.finding(box, volume, **{**values, **changes})


def envelope(volume, findings, **changes):
    return {"schema": "dental_predictions_v1", "model_version": VERSION, "preprocessing_version": PREPROCESSING_VERSION,
            "source_snapshot_id": volume_snapshot_id(volume), "findings": [f.to_dict() for f in findings], **changes}


class Worker:
    """Fake worker: returns or raises what it was given, optionally after waiting for a gate."""

    def __init__(self, answer=None, error=None, gate=None):
        self.answer, self.error, self.gate, self.calls = answer, error, gate, 0

    def infer(self, volume, model):
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(5)
        if self.error is not None:
            raise self.error
        return self.answer(volume) if callable(self.answer) else self.answer


def code_of(detector, volume):
    with unittest.TestCase().assertRaises(DetectorUnavailable) as caught:
        detector.detect(volume)
    return caught.exception.code


class ContractTests(unittest.TestCase):
    """B1.1: every detector keeps detect(volume) -> list[SpatialFinding] and reads the same JSON contract."""

    def test_file_writer_precomputed_reader_and_runtime_agree(self):
        volume = fx.volume()
        found = [prediction(volume, 0), prediction(volume, 3, detector_score=0.4)]
        with tempfile.TemporaryDirectory() as folder:
            path = write_predictions(Path(folder), volume, found, VERSION)
            from_file = PrecomputedDetector(Path(folder)).detect(volume)
            data = json.loads(path.read_text(encoding="utf-8"))
        live = RuntimeDetector(Worker(data), CARD).detect(volume)
        self.assertEqual(from_file, live)
        self.assertEqual({f.finding_id for f in live}, {"ai-0", "ai-3"})
        self.assertEqual(data["preprocessing_version"], PREPROCESSING_VERSION)

    def test_a_mock_file_is_refused_even_when_it_found_nothing(self):
        volume = fx.volume()
        with tempfile.TemporaryDirectory() as folder:
            name = volume_snapshot_id(volume).removeprefix("sha256:") + ".json"
            (Path(folder) / name).write_text(json.dumps(envelope(volume, [], model_version="mock-v1")), encoding="utf-8")
            self.assertEqual(code_of(PrecomputedDetector(Path(folder)), volume), "prediction_invalid")

    def test_mock_detector_keeps_the_contract_and_is_marked(self):
        volume = fx.volume()
        (mock,) = MockDetector().detect(volume)
        self.assertEqual((mock.source, mock.source_snapshot_id), ("ai_prediction", volume_snapshot_id(volume)))
        self.assertTrue(plugin.describe(volume, [mock])[0]["simulated"])
        self.assertFalse(plugin.describe(volume, [prediction(volume)])[0]["simulated"])

    def test_a_model_card_must_be_real(self):
        for version, digest in (("", DIGEST), ("mock-v1", DIGEST), (VERSION, "AB" * 32), (VERSION, "ab")):
            with self.subTest(version=version, digest=digest[:4]), self.assertRaises(ValueError):
                ModelCard(version, digest)


class WorkerAnswerTests(unittest.TestCase):
    """BT-01 and BT-02."""

    def setUp(self):
        self.volume = fx.volume()

    def run_with(self, answer):
        return RuntimeDetector(Worker(answer), CARD).detect(self.volume)

    def test_one_many_and_none_found(self):
        self.assertEqual([f.finding_id for f in self.run_with(envelope(self.volume, [prediction(self.volume)]))],
                         ["ai-0"])
        many = [prediction(self.volume, n) for n in range(5)]
        self.assertEqual(len(self.run_with(envelope(self.volume, many))), 5)
        self.assertEqual(self.run_with(envelope(self.volume, [])), [])     # a normal "nothing found"

    def test_wrong_answers_are_unavailable_never_empty(self):
        good = prediction(self.volume)
        bad = {
            "other model": envelope(self.volume, [good], model_version="other"),
            "other model, consistent": envelope(self.volume, [prediction(self.volume, model_version="other")],
                                                model_version="other"),
            "mock version, nothing found": envelope(self.volume, [], model_version="mock-v1"),
            "other preprocessing": envelope(self.volume, [good], preprocessing_version="raw"),
            "other originals": envelope(self.volume, [good], source_snapshot_id="sha256:" + "0" * 64),
            "finding of another series": envelope(self.volume, [prediction(self.volume, series_uid="1.2.3")]),
            "mock version": envelope(self.volume, [prediction(self.volume, model_version="mock-v1")],
                                     model_version="mock-v1"),
            "manual source": envelope(self.volume, [prediction(self.volume, source="manual", model_version=None,
                                                               detector_score=None)]),
            "duplicate id": envelope(self.volume, [good, good]),
            "too many": envelope(self.volume, [prediction(self.volume, n % 3, finding_id=f"x{n}") for n in range(65)]),
            "outside": envelope(self.volume, [prediction(self.volume, 900)]),
            "extra key": {**envelope(self.volume, [good]), "note": 1},
            "not a dict": [1, 2],
            "nothing": None,
        }
        for name, answer in bad.items():
            with self.subTest(name):
                self.assertEqual(code_of(RuntimeDetector(Worker(answer), CARD), self.volume), "prediction_invalid")
        item = good.to_dict()
        for name, change in (("nan", {"center_mm": [math.nan, 0, 0]}), ("bad axes", {"axes_lps": [[1, 0, 0]] * 3}),
                             ("negative size", {"size_mm": [-1, 2, 3]}), ("score", {"detector_score": 1.5})):
            with self.subTest(name):
                answer = {**envelope(self.volume, []), "findings": [{**item, **change}]}
                self.assertEqual(code_of(RuntimeDetector(Worker(answer), CARD), self.volume), "prediction_invalid")


class ModelFileTests(unittest.TestCase):
    """BT-02: the weights the worker uses must be the recorded ones."""

    def test_missing_and_changed_weights_are_refused_before_running(self):
        volume = fx.volume()
        with tempfile.TemporaryDirectory() as folder:
            weights = Path(folder) / "model.pt"
            worker = Worker(envelope(volume, []))
            missing = RuntimeDetector(worker, ModelCard(VERSION, DIGEST, weights_path=weights))
            self.assertEqual(code_of(missing, volume), "model_missing")
            weights.write_bytes(b"synthetic weights")
            right = ModelCard(VERSION, file_sha256(weights), weights_path=weights)
            self.assertEqual(RuntimeDetector(worker, right).detect(volume), [])
            weights.write_bytes(b"changed")
            self.assertEqual(code_of(RuntimeDetector(worker, right), volume), "model_mismatch")
        self.assertEqual(worker.calls, 1)


class FailureAndLimitTests(unittest.TestCase):
    """BT-03 and B1.4/B1.5: failures are reported, late answers dropped, work never piles up."""

    def setUp(self):
        self.volume = fx.volume()

    def test_worker_error_is_a_failure_and_manual_measurement_still_works(self):
        detector = RuntimeDetector(Worker(error=RuntimeError("CUDA out of memory")), CARD)
        self.assertEqual(code_of(detector, self.volume), "inference_failed")
        box = {"center_mm": [0.0, 0.0, 0.0], "size_mm": [4.0, 3.0, 5.0], "axes_lps": [list(r) for r in fx.IDENTITY]}
        cards = plugin.describe(self.volume, plugin.manual_findings(self.volume, [box]))
        self.assertEqual(cards[0]["measurement"]["axis_lengths_mm"], [4.0, 3.0, 5.0])

    def test_timeout_drops_the_late_answer_and_keeps_the_slot_until_the_worker_ends(self):
        gate = threading.Event()
        worker = Worker(lambda v: envelope(v, [prediction(v)]), gate=gate)
        detector = RuntimeDetector(worker, CARD, timeout_s=0.2)
        self.assertEqual(code_of(detector, self.volume), "inference_timeout")
        self.assertEqual(code_of(detector, self.volume), "inference_running")     # same originals, still running
        self.assertEqual(code_of(detector, fx.volume(shape=(20, 30, 40))), "inference_busy")
        gate.set()
        deadline = time.monotonic() + 5
        while worker.calls == 1 and time.monotonic() < deadline:
            try:
                found = detector.detect(self.volume)        # a fresh request after the worker finished
                break
            except DetectorUnavailable:
                time.sleep(0.02)
        self.assertEqual([f.finding_id for f in found], ["ai-0"])
        self.assertEqual(worker.calls, 2)

    def test_two_slots_allow_two_different_originals(self):
        gate = threading.Event()
        worker = Worker(lambda v: envelope(v, []), gate=gate)
        detector = RuntimeDetector(worker, CARD, max_running=2, timeout_s=2)
        results = []
        threads = [threading.Thread(target=lambda v=v: results.append(detector.detect(v)))
                   for v in (fx.volume(), fx.volume(shape=(20, 30, 40)))]
        for t in threads:
            t.start()
        time.sleep(0.1)
        gate.set()
        for t in threads:
            t.join(5)
        self.assertEqual(results, [[], []])

    def test_volume_over_the_limit_is_refused_without_running(self):
        worker = Worker(envelope(self.volume, []))
        self.assertEqual(code_of(RuntimeDetector(worker, CARD, max_voxels=1000), self.volume), "volume_too_large")
        self.assertEqual(worker.calls, 0)

    def test_bad_limits_are_rejected(self):
        for limits in ({"timeout_s": 0}, {"max_running": 0}, {"max_voxels": 0}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                RuntimeDetector(Worker(), CARD, **limits)


if __name__ == "__main__":
    unittest.main()
