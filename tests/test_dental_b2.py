"""#105 B2: error ranges only from a matching calibration file, anatomical names only with known directions."""

import copy
import json
from pathlib import Path
import unittest

from plugins.contracts import ContractError, OrientedBox
from plugins.dental_measurement.anatomy import GENERIC, axis_names
from plugins.dental_measurement.calibration import calibrate, read_calibration, review_order
from plugins.dental_measurement.measurement import measure
from tests import dental_fixtures as fx

FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "docs/handoff/b-mock-calibration.json").read_text("utf-8"))
MODEL, PREPROCESSING = FIXTURE["model_version"], FIXTURE["preprocessing_version"]


def ai(score, model=MODEL, box=fx.BOX):
    return fx.finding(box, source="ai_prediction", model_version=model, detector_score=score)


def real(data=None, **changes):
    item = copy.deepcopy(data or FIXTURE)
    item["calibration_version"] = "cal-2026-12-v1"
    item.update(changes)
    return item


class CalibrationTests(unittest.TestCase):
    def test_without_a_file_nothing_is_invented(self):
        result = calibrate(measure(ai(0.9)), ai(0.9), None, PREPROCESSING)
        self.assertEqual((result.error_mm, result.reliability, result.calibration_samples), (None, "not_computed", None))

    def test_a_matching_group_gives_its_range_and_low_groups_are_marked(self):
        cal = read_calibration(real())
        high = calibrate(measure(ai(0.8)), ai(0.8), cal, PREPROCESSING)
        self.assertEqual((high.error_mm, high.reliability, high.calibration_samples, high.calibration_version),
                         ((1.2, 1.1, 1.6), "calibrated", 41, "cal-2026-12-v1"))
        low = calibrate(measure(ai(0.45)), ai(0.45), cal, PREPROCESSING)
        self.assertEqual((low.error_mm, low.reliability), ((2.4, 2.1, 3.0), "low"))
        self.assertEqual(calibrate(measure(ai(1.0)), ai(1.0), cal, PREPROCESSING).reliability, "calibrated")

    def test_other_conditions_stay_not_computed(self):
        cal = read_calibration(real())
        cases = {
            "too few patients": (ai(0.1), PREPROCESSING),
            "other model": (ai(0.8, model="frcnn-other"), PREPROCESSING),
            "other preprocessing": (ai(0.8), "raw"),
            "manual box": (fx.finding(fx.BOX, source="manual"), PREPROCESSING),
            "expert box": (fx.finding(fx.BOX, source="expert_label"), PREPROCESSING),
        }
        for name, (finding, preprocessing) in cases.items():
            with self.subTest(name):
                result = calibrate(measure(finding), finding, cal, preprocessing)
                self.assertEqual((result.error_mm, result.reliability), (None, "not_computed"))
        other_method = read_calibration(real(method_version="box_measure_v2"))
        self.assertEqual(calibrate(measure(ai(0.8)), ai(0.8), other_method, PREPROCESSING).reliability, "not_computed")

    def test_mock_file_is_only_for_the_screen_and_says_so(self):
        with self.assertRaises(ContractError):
            read_calibration(FIXTURE)
        cal = read_calibration(FIXTURE, allow_mock=True)
        self.assertEqual(calibrate(measure(ai(0.8)), ai(0.8), cal, PREPROCESSING).reliability, "mock")

    def test_bad_files_are_refused(self):
        group = FIXTURE["groups"][0]
        bad = [
            {**real(), "extra": 1}, real(schema="v0"), real(model_version=""), real(min_samples=0),
            real(min_samples=True), real(groups=[]),
            real(groups=[{**group, "abs_error_q90_mm": [1, 2]}]),
            real(groups=[{**group, "abs_error_q90_mm": [-1, 2, 3]}]),
            real(groups=[{**group, "abs_error_q90_mm": [float("nan"), 2, 3]}]),
            real(groups=[{**group, "score_min": 0.7, "score_max": 0.6}]),
            real(groups=[group, {**group, "name": "overlap", "score_min": 0.5, "score_max": 0.9}]),
            real(groups=[{**group, "samples": -1}]), real(groups=[{**group, "note": ""}]), [], None,
        ]
        for n, data in enumerate(bad):
            with self.subTest(n), self.assertRaises(ContractError):
                read_calibration(data)

    def test_low_reliability_cards_come_first_and_others_keep_their_order(self):
        cards = [{"id": i, "measurement": {"reliability": r}}
                 for i, r in enumerate(["calibrated", "not_computed", "low", "mock", "low"])]
        self.assertEqual([c["id"] for c in review_order(cards)], [2, 4, 0, 1, 3])


class AxisNameTests(unittest.TestCase):
    STRAIGHT = OrientedBox((0.0, 0.0, 0.0), (8.0, 6.0, 10.0), fx.IDENTITY)

    def test_names_need_both_directions(self):
        box = fx.finding(self.STRAIGHT)
        self.assertEqual(axis_names(box), (GENERIC, False))
        self.assertEqual(axis_names(box, arch_tangent=(1, 0, 0)), (GENERIC, False))

    def test_aligned_box_gets_anatomical_names_whatever_the_sign(self):
        box = fx.finding(self.STRAIGHT)
        self.assertEqual(axis_names(box, (1, 0, 0), (0, 0, 1)), (("근원심", "협설", "높이"), True))
        self.assertEqual(axis_names(box, (0, -1, 0), (0, 0, -1)), (("협설", "근원심", "높이"), True))

    def test_a_tilted_box_keeps_generic_names(self):
        for degrees, expected in ((15, True), (30, False)):
            box = fx.finding(OrientedBox((0.0, 0.0, 0.0), (8.0, 6.0, 10.0), fx.rotation((0, 0, 1), degrees)))
            with self.subTest(degrees=degrees):
                self.assertEqual(axis_names(box, (1, 0, 0), (0, 0, 1))[1], expected)

    def test_bad_references_are_rejected(self):
        box = fx.finding(self.STRAIGHT)
        for tangent, height in (((0, 0, 0), (0, 0, 1)), ((1, 0, 0), (1, 0.1, 0)), ((float("nan"), 0, 0), (0, 0, 1))):
            with self.subTest(tangent=tangent), self.assertRaises(ContractError):
                axis_names(box, tangent, height)


if __name__ == "__main__":
    unittest.main()
