"""#81: patient split, ROI -> slice labels -> 3D round trip and scoring, all on synthetic data with known answers."""

import math
import random
import unittest

import numpy as np

from ml_training.dental_data import (
    SPLITS,
    SliceDetection,
    box_iou,
    leaked_patients,
    merge_slices,
    rect_iou,
    score_case,
    slice_labels,
    split_patients,
    summarize,
)
from plugins.contracts import ContractError, OrientedBox
from tests import dental_fixtures as fx

FLAT = OrientedBox((0.0, 0.0, 0.0), (6.0, 4.0, 5.0), fx.IDENTITY)


def detections(labels, score=0.8):
    return [SliceDetection(k, rect, score) for k, rect in labels.items()]


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.groups = {f"p{n:03d}": ("Meyer" if n < 62 else "Kavo" if n < 76 else "Newtom") for n in range(85)}

    def test_every_patient_gets_one_split_whatever_the_order(self):
        split = split_patients(self.groups)
        self.assertEqual(set(split), set(self.groups))
        items = list(self.groups.items())
        random.Random(3).shuffle(items)
        self.assertEqual(split_patients(dict(items)), split)
        self.assertNotEqual(split_patients(self.groups, seed="other"), split)

    def test_each_scanner_is_in_every_split_in_about_the_asked_share(self):
        split = split_patients(self.groups)
        for group, total in (("Meyer", 62), ("Kavo", 14), ("Newtom", 9)):
            for name, share in zip(SPLITS, (0.6, 0.15, 0.1, 0.15)):
                count = sum(split[p] == name for p, g in self.groups.items() if g == group)
                self.assertGreaterEqual(count, 1, (group, name))
                self.assertLessEqual(abs(count - share * total), 1.0)

    def test_bad_fractions_and_leaks_are_found(self):
        for bad in ((1.0,), (0.5, 0.5, 0.5, 0.5), (-0.2, 0.6, 0.3, 0.3)):
            with self.assertRaises(ValueError):
                split_patients(self.groups, bad)
        self.assertEqual(leaked_patients({"train": ["a", "a", "b"], "test": ["c", "b"]}), ["b"])
        self.assertEqual(leaked_patients({"train": ["a", "a"], "test": ["c"]}), [])


class SliceLabelTests(unittest.TestCase):
    def test_flat_box_gives_the_same_known_rectangle_on_each_slice(self):
        volume = fx.volume()
        labels = slice_labels(FLAT, volume)
        # spacing (0.5, 0.4, 0.3), origin (-12, -14, -15): row = (y+14)/0.4, col = (x+12)/0.3, k = (z+15)/0.5
        self.assertEqual((min(labels), max(labels)), (25, 35))
        for rect in labels.values():
            np.testing.assert_allclose(rect, (30, 30, 40, 50), atol=1e-9)

    def test_tilted_box_labels_bound_the_painted_voxels(self):
        box = OrientedBox((0.5, -0.4, 0.3), (8.0, 6.0, 10.0), fx.rotation((1, 2, 3), 25))
        axes = fx.rotation((0, 0, 1), 20)
        for volume in (fx.volume((60, 80, 110)), fx.volume((60, 80, 110), origin=(-9.0, -18.0, -15.0), axes=axes)):
            painted = fx.paint(volume, box).voxels > 0
            labels = slice_labels(box, volume)
            self.assertTrue({int(k) for k in np.flatnonzero(painted.any((1, 2)))} <= set(labels))
            for k, (r0, c0, r1, c1) in labels.items():
                rows, cols = np.nonzero(painted[k])
                if len(rows) > 50:
                    self.assertTrue(r0 - 1e-6 <= rows.min() < r0 + 2 and c0 - 1e-6 <= cols.min() < c0 + 2)
                    self.assertTrue(r1 - 2 < rows.max() <= r1 + 1e-6 and c1 - 2 < cols.max() <= c1 + 1e-6)

    def test_partly_outside_is_clipped_and_outside_gives_nothing(self):
        volume = fx.volume()
        edge = slice_labels(OrientedBox((-12.0, -14.0, 0.0), (4.0, 4.0, 2.0), fx.IDENTITY), volume)
        self.assertTrue(all(r[0] == r[1] == -0.5 for r in edge.values()))
        for center in ((900.0, 0.0, 0.0), (0.0, 0.0, 900.0)):
            self.assertEqual(slice_labels(OrientedBox(center, (2.0, 2.0, 2.0), fx.IDENTITY), volume), {})


class MergeTests(unittest.TestCase):
    def test_labels_merge_back_to_the_same_place_in_lps(self):
        for axes in (fx.IDENTITY, fx.rotation((0, 0, 1), 15)):
            volume = fx.volume((60, 80, 100), axes=axes)
            center = volume.affine() @ [30, 40, 50, 1]
            box = OrientedBox(tuple(float(v) for v in center[:3]), (6.0, 4.0, 5.0), axes)
            found = merge_slices(detections(slice_labels(box, volume)), volume, "m1")
            self.assertEqual(len(found), 1)
            self.assertLess(math.dist(found[0].center_mm, box.center_mm), 1e-6)
            np.testing.assert_allclose(found[0].size_mm, (6.0, 4.0, 5.5), atol=1e-6)    # slice thickness adds one step
            self.assertEqual((found[0].source, found[0].model_version), ("ai_prediction", "m1"))
            self.assertAlmostEqual(found[0].detector_score, 0.8)

    def test_gaps_short_chains_duplicates_and_neighbours(self):
        volume, rect = fx.volume(), (30.0, 30.0, 40.0, 50.0)
        make = lambda ks, r=rect, s=0.8: [SliceDetection(k, r, s) for k in ks]   # noqa: E731
        self.assertEqual(len(merge_slices(make([10, 11, 14, 15]), volume, "m")), 1)      # two missing slices bridged
        self.assertEqual(len(merge_slices(make([10, 11, 12, 16, 17, 18]), volume, "m")), 2)
        self.assertEqual(merge_slices(make([10, 11]), volume, "m"), [])
        doubled = merge_slices(make([10, 11, 12]) + make([10, 11, 12], (31.0, 31.0, 41.0, 51.0), 0.3), volume, "m")
        self.assertEqual(len(doubled), 1)
        far = make([10, 11, 12], (30.0, 60.0, 40.0, 70.0), 0.9)
        pair = merge_slices(make([10, 11, 12]) + far, volume, "m")
        self.assertEqual([round(f.detector_score, 6) for f in pair], [0.9, 0.8])

    def test_bad_detections_are_rejected(self):
        for bad in (SliceDetection(60, (0, 0, 1, 1), 0.5), SliceDetection(-1, (0, 0, 1, 1), 0.5),
                    SliceDetection(1, (1, 0, 1, 1), 0.5), SliceDetection(1, (0, 0, 1, math.nan), 0.5),
                    SliceDetection(1, (0, 0, 1, 1), 1.5)):
            with self.assertRaises(ContractError):
                merge_slices([bad], fx.volume(), "m")


class ScoreTests(unittest.TestCase):
    def pair(self, **changes):
        return fx.finding(FLAT, source="ai_prediction", model_version="m", detector_score=0.8, finding_id="a", **changes)

    def test_iou_matches_hand_computed_values(self):
        self.assertAlmostEqual(rect_iou((0, 0, 2, 2), (1, 0, 3, 2)), 1 / 3)
        self.assertEqual(rect_iou((0, 0, 1, 1), (1, 1, 2, 2)), 0)
        thin = OrientedBox((0.0, 0.0, 0.0), (6.0, 4.0, 4.9), fx.IDENTITY)
        self.assertLessEqual(box_iou(FLAT, thin, samples=3), 1)
        self.assertLess(box_iou(thin, FLAT), 1)
        self.assertAlmostEqual(box_iou(FLAT, FLAT), 1)
        moved = OrientedBox((20.0, 5.0, -3.0), FLAT.size_mm, FLAT.axes_lps)
        self.assertAlmostEqual(box_iou(moved, moved), 1)
        half = OrientedBox((3.0, 0.0, 0.0), FLAT.size_mm, FLAT.axes_lps)
        self.assertAlmostEqual(box_iou(FLAT, half), 1 / 3, delta=0.02)
        swapped = OrientedBox(FLAT.center_mm, (4.0, 6.0, 5.0), (fx.IDENTITY[1], fx.IDENTITY[0], fx.IDENTITY[2]))
        self.assertAlmostEqual(box_iou(FLAT, swapped), 1)
        cube = OrientedBox((0.0, 0.0, 0.0), (2.0, 2.0, 2.0), fx.IDENTITY)
        turned = OrientedBox((0.0, 0.0, 0.0), (2.0, 2.0, 2.0), fx.rotation((0, 0, 1), 45))
        octagon = 8 * (math.sqrt(2) - 1)        # area shared by two unit-turned squares of side 2
        self.assertAlmostEqual(box_iou(cube, turned), octagon / (8 - octagon), delta=0.02)

    def test_counts_and_size_error(self):
        expert = [fx.finding(OrientedBox((0.0, 0.0, 0.0), (6.5, 4.0, 5.0), fx.IDENTITY), source="expert_label"),
                  fx.finding(OrientedBox((8.0, 8.0, 8.0), (2.0, 2.0, 2.0), fx.IDENTITY), source="expert_label", finding_id="b")]
        duplicate = fx.finding(FLAT, source="ai_prediction", model_version="m", detector_score=0.5, finding_id="c")
        score = score_case([duplicate, self.pair()], expert)
        self.assertEqual((score.true_positive, score.false_positive, score.false_negative), (1, 1, 1))
        total = summarize([score, score])
        self.assertEqual((total["precision"], total["recall"], total["f1"], total["patients"]), (0.5, 0.5, 0.5, 2))
        self.assertAlmostEqual(total["size_mae_mm"], 0.5 / 3)
        self.assertEqual(total["reliability"], "not_computed")

    def test_nothing_to_score_is_not_reported_as_zero_or_perfect(self):
        empty = summarize([score_case([], [])])
        self.assertEqual([empty[k] for k in ("precision", "recall", "f1", "mean_iou", "size_mae_mm")], [None] * 5)

    def test_threshold_choice_prefers_f1_then_the_higher_threshold(self):
        from ml_training.evaluate import choose, interval

        rows = [{"min_score": 0.1, "f1": 0.4}, {"min_score": 0.3, "f1": 0.5}, {"min_score": 0.5, "f1": 0.5},
                {"min_score": 0.9, "f1": None}]
        self.assertEqual(choose(rows), 0.5)
        self.assertIsNone(choose(rows[3:]))
        low, high = interval([(1, 2), (0, 1), (2, 2), (1, 1)])
        self.assertTrue(0 <= low <= 4 / 6 <= high <= 1)
        self.assertIsNone(interval([(1, 1)]))

    def test_tilted_match_counts_but_its_lengths_are_not_compared(self):
        cube = OrientedBox((0.0, 0.0, 0.0), (4.0, 4.0, 4.0), fx.IDENTITY)
        turned = OrientedBox((0.0, 0.0, 0.0), (4.0, 4.0, 4.0), fx.rotation((0, 0, 1), 45))
        score = score_case([fx.finding(turned, source="ai_prediction", model_version="m", detector_score=0.5)],
                           [fx.finding(cube, source="expert_label")])
        self.assertEqual((score.true_positive, score.axes_not_comparable, score.axis_errors_mm), (1, 1, ()))


if __name__ == "__main__":
    unittest.main()
