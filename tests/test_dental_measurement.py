"""Dental contract, Slicer ROI conversion and box measurement against known answers (#81)."""

import itertools
import json
import math
import unittest

import numpy as np

from experiments import dental_examples
from mpr_volume import build_volume
from plugins.contracts import (
    ContractError, OrientedBox, SpatialFinding, placement, require_same_source, volume_snapshot_id,
)
from plugins.dental_measurement.measurement import compare, measure
from plugins.dental_measurement.roi_json import read_slicer_rois
from tests.dental_fixtures import BONE, BOX, IDENTITY, finding, paint, rotation, volume
from tests.test_mpr_volume import series


class Coded(unittest.TestCase):
    def rejects(self, code, call, *args, **kwargs):
        with self.assertRaises(ContractError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)


class BoxTests(Coded):
    def test_corners_of_a_plain_box(self):
        got = sorted(map(tuple, OrientedBox((1, 2, 3), (2, 4, 6), IDENTITY).corners()))
        self.assertEqual(got, sorted(itertools.product((0, 2), (0, 4), (0, 6))))

    def test_rotated_corners_keep_the_edge_lengths(self):
        corners = BOX.corners()
        for n, edge in ((4, 8.0), (2, 6.0), (1, 10.0)):     # corner 0 to its neighbour along each axis
            self.assertAlmostEqual(math.dist(corners[0], corners[n]), edge, places=9)

    def test_bad_values_are_rejected(self):
        for size in ((0, 1, 1), (-1, 1, 1)):
            self.rejects("invalid_value", OrientedBox, (0, 0, 0), size, IDENTITY)
        for bad in (math.nan, math.inf, -math.inf, 10 ** 400, 10_001):
            self.rejects("invalid_value", OrientedBox, (0, 0, bad), (1, 1, 1), IDENTITY)
            self.rejects("invalid_value", OrientedBox, (0, 0, 0), (1, 1, bad), IDENTITY)
            self.rejects("invalid_value", OrientedBox, (0, 0, 0), (1, 1, 1), ((1, 0, 0), (0, 1, 0), (0, 0, bad)))
        for bad in (True, "1", None):
            self.rejects("invalid_type", OrientedBox, (0, 0, bad), (1, 1, 1), IDENTITY)
        self.rejects("invalid_type", OrientedBox, (0, 0), (1, 1, 1), IDENTITY)
        for axes in (((2, 0, 0), (0, 1, 0), (0, 0, 1)), ((1, 0, 0), (1, 0, 0), (0, 0, 1)),
                     ((1, 0, 0), (0.1, 1, 0), (0, 0, 1)), ((0, 0, 0), (0, 1, 0), (0, 0, 1))):
            self.rejects("invalid_axes", OrientedBox, (0, 0, 0), (1, 1, 1), axes)


class FindingTests(Coded):
    def test_json_round_trip(self):
        for item in (finding(BOX), finding(BOX, source="expert_label", region=None),
                     finding(BOX, source="ai_prediction", model_version="m1", detector_score=0.5)):
            self.assertEqual(SpatialFinding.from_dict(json.loads(json.dumps(item.to_dict()))), item)

    def test_fields_are_strict(self):
        data = finding(BOX).to_dict()
        self.rejects("invalid_fields", SpatialFinding.from_dict, {**data, "extra": 1})
        self.rejects("invalid_fields", SpatialFinding.from_dict, {k: v for k, v in data.items() if k != "region"})
        self.rejects("invalid_fields", SpatialFinding.from_dict, [])
        for changes, code in (({"schema_version": 2}, "unsupported_schema"), ({"schema_version": True}, "unsupported_schema"),
                              ({"coordinate_system": "RAS"}, "unsupported_coordinates"), ({"series_uid": "1..2"}, "invalid_value"),
                              ({"series_uid": "1.02"}, "invalid_value"), ({"finding_id": " "}, "invalid_value"),
                              ({"region": "R05"}, "invalid_value"), ({"source": "ai"}, "invalid_source")):
            with self.subTest(changes):
                self.rejects(code, SpatialFinding.from_dict, {**data, **changes})

    def test_expert_or_manual_boxes_cannot_carry_ai_fields(self):
        for source in ("expert_label", "manual"):
            self.rejects("invalid_source", finding, BOX, source=source, model_version="m1")
            self.rejects("invalid_source", finding, BOX, source=source, detector_score=0.9)
        for score in (None, -0.1, 1.1, math.nan, True):
            self.rejects("invalid_value", finding, BOX, source="ai_prediction", model_version="m1", detector_score=score)
        self.rejects("invalid_value", finding, BOX, source="ai_prediction", detector_score=0.9)

    def test_another_original_is_rejected(self):
        base = volume()
        require_same_source(finding(BOX, base), base)
        other = volume(shape=(61, 70, 80))      # one more slice: same UIDs, different originals
        self.assertNotEqual(volume_snapshot_id(base), volume_snapshot_id(other))
        self.rejects("source_mismatch", require_same_source, finding(BOX, base), other)
        self.rejects("source_mismatch", require_same_source, finding(BOX, base, series_uid="2.25.9"), base)
        self.rejects("source_mismatch", require_same_source, finding(BOX, base, frame_of_reference_uid="2.25.9"), base)

    def test_snapshot_of_a_real_dicom_volume_ignores_upload_order(self):
        slices = series(count=4, markers={}, shuffle=False)[0]
        forward, backward = build_volume(slices), build_volume(slices[::-1])
        self.assertEqual(volume_snapshot_id(forward), volume_snapshot_id(backward))
        self.assertNotEqual(volume_snapshot_id(forward), volume_snapshot_id(build_volume(slices[:3])))
        require_same_source(finding(BOX, forward), backward)

    def test_placement(self):
        base = volume(shape=(10, 10, 10), spacing=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.0))

        def box(center, size):
            return OrientedBox(center, size, IDENTITY)

        self.assertEqual(placement(box((4.5, 4.5, 4.5), (10, 10, 10)), base), "inside")   # exactly the voxel edges
        self.assertEqual(placement(box((4.5, 4.5, 4.5), (10.01, 10, 10)), base), "partial")
        self.assertEqual(placement(box((4.5, 4.5, 4.5), (99, 99, 99)), base), "partial")
        self.rejects("outside_volume", placement, box((20, 4.5, 4.5), (2, 2, 2)), base)


def markup(**changes):
    return {"type": "ROI", "roiType": "Box", "coordinateSystem": "RAS", "coordinateUnits": "mm",
            "center": [10, 20, 30], "size": [8, 12, 16], "orientation": [0, -1, 0, 1, 0, 0, 0, 0, 1], **changes}


def read(*markups, **kwargs):
    return read_slicer_rois(json.dumps({"markups": list(markups)}), **kwargs)


class SlicerRoiTests(Coded):
    def test_ras_and_lps_descriptions_of_one_box_agree(self):
        # Same numbers as A's synthetic examples in #80 / PR #85.
        ras = read(markup())[0]
        lps = read(markup(coordinateSystem="LPS", center=[-10, -20, 30], orientation=[0, 1, 0, -1, 0, 0, 0, 0, 1]))[0]
        expected = sorted(itertools.product((-16.0, -4.0), (-24.0, -16.0), (22.0, 38.0)))
        for box in (ras, lps):
            np.testing.assert_allclose(sorted(map(tuple, box.corners())), expected, atol=1e-9)
        self.assertEqual(ras.center_mm, (-10.0, -20.0, 30.0))
        self.assertEqual(ras.size_mm, (8.0, 12.0, 16.0))

    def test_orientation_columns_are_the_axes(self):
        # A non-symmetric rotation, so reading rows instead of columns would fail.
        axes = np.array(rotation((1, 2, 3), 40))
        box = read(markup(coordinateSystem="LPS", orientation=[float(v) for v in axes.T.ravel()]))[0]
        np.testing.assert_allclose(box.axes_lps, axes, atol=1e-12)

    def test_tilted_ras_axes_are_flipped(self):
        # A 90 degree turn about z looks the same with unflipped axes; a tilted box does not.
        columns = np.array(rotation((1, 2, 3), 40)).T
        box = read(markup(orientation=[float(v) for v in columns.ravel()]))[0]
        signs = np.array(list(itertools.product((-1, 1), repeat=3)))
        ras = np.array([10, 20, 30]) + (signs * np.array([8, 12, 16]) / 2) @ columns.T
        expected = ras * (-1, -1, 1)
        np.testing.assert_allclose(sorted(map(tuple, box.corners())), sorted(map(tuple, expected)), atol=1e-9)

    def test_units_must_be_mm(self):
        read(markup(coordinateUnits=["mm", "UCUM", "millimeter"]))
        missing = markup()
        del missing["coordinateUnits"]
        self.rejects("unsupported_units", read, missing)
        self.assertEqual(len(read(missing, assume_mm=True)), 1)
        for units in ("um", "", None, [], ["um"]):
            self.rejects("unsupported_units", read, markup(coordinateUnits=units), assume_mm=True)

    def test_unsupported_files_are_rejected_whole(self):
        self.rejects("invalid_json", read_slicer_rois, "{")
        self.rejects("invalid_json", read_slicer_rois, b"\xff\xfe\x00")
        for text in ("[]", "{}", '{"markups": []}', '{"markups": {}}'):
            self.rejects("not_roi", read_slicer_rois, text)
        for changes, code in (({"type": "Line"}, "not_roi"), ({"roiType": "BoundingBox"}, "not_roi"),
                              ({"coordinateSystem": None}, "unsupported_coordinates"), ({"coordinateSystem": "0"}, "unsupported_coordinates"),
                              ({"center": None}, "invalid_type"), ({"size": [8, 12]}, "invalid_type"), ({"size": [8, 12, 0]}, "invalid_value"),
                              ({"orientation": [1] * 8}, "invalid_type"), ({"orientation": [1] * 9}, "invalid_axes"),
                              ({"center": [math.nan, 0, 0]}, "invalid_value")):
            with self.subTest(changes):
                self.rejects(code, read, markup(), markup(**changes))


class MeasurementTests(Coded):
    def test_lengths_are_the_box_lengths_whatever_the_spacing(self):
        for spacing in ((0.5, 0.4, 0.3), (1.0, 1.0, 1.0), (0.125, 0.2, 2.0)):
            result = measure(finding(BOX, volume(spacing=spacing)))
            self.assertEqual(result.axis_lengths_mm, (8.0, 6.0, 10.0))
            self.assertAlmostEqual(result.volume_mm3, 480.0)

    def test_no_error_or_reliability_is_invented(self):
        result = measure(finding(BOX, source="ai_prediction", model_version="m1", detector_score=0.99))
        self.assertEqual((result.error_mm, result.calibration_version, result.calibration_samples, result.reliability),
                         (None, None, None, "not_computed"))
        self.assertNotIn(0.99, json.loads(json.dumps(result.to_dict())).values())

    def test_painted_phantom_agrees_with_the_box(self):
        # Independent of the box code: count bone voxels and find their centroid through Core's affine.
        for spacing, axes in (((0.5, 0.4, 0.3), IDENTITY), ((0.3, 0.5, 0.4), rotation((3, 1, 2), 20))):
            center = (1.0, -0.5, 0.5)
            origin = np.array(center) - sum(np.array(axes[a]) * (n - 1) / 2 * s
                                            for a, n, s in ((2, 70, spacing[0]), (1, 70, spacing[1]), (0, 70, spacing[2])))
            base = volume((70, 70, 70), spacing, tuple(float(v) for v in origin), axes)
            box = OrientedBox(center, (8.0, 6.0, 10.0), BOX.axes_lps)
            self.assertEqual(placement(box, base), "inside")
            painted = paint(base, box)
            bone = np.argwhere(painted.voxels == BONE)
            counted = len(bone) * math.prod(spacing)
            measured = measure(finding(box, painted)).volume_mm3
            self.assertLess(abs(counted - measured) / measured, 0.02)
            centroid = bone.mean(0) @ painted.affine()[:3, :3].T + painted.affine()[:3, 3]
            np.testing.assert_allclose(centroid, center, atol=0.05)


class ComparisonTests(Coded):
    def test_axis_order_and_direction_do_not_matter(self):
        expert = finding(BOX, source="expert_label")
        a, b, c = BOX.axes_lps
        flipped = OrientedBox(BOX.center_mm, (10.0, 8.0, 6.0), (tuple(-v for v in c), a, b))
        result = compare(finding(flipped), expert)
        np.testing.assert_allclose(result.axis_error_mm, (0, 0, 0), atol=1e-9)
        self.assertLess(result.max_axis_angle_deg, 1e-4)

    def test_signed_errors_and_center_distance(self):
        manual = OrientedBox((3.0, 4.0, 0.0), (8.5, 5.0, 10.0), BOX.axes_lps)
        result = compare(finding(manual), finding(BOX, source="expert_label"))
        np.testing.assert_allclose(result.axis_error_mm, (0.5, -1.0, 0.0), atol=1e-9)
        self.assertAlmostEqual(result.center_distance_mm, 5.0)

    def test_tilted_boxes_are_not_comparable(self):
        plain = finding(OrientedBox((0, 0, 0), (8, 6, 10), IDENTITY))

        def tilted(degrees):
            return finding(OrientedBox((0, 0, 0), (8, 6, 10), rotation((0, 0, 1), degrees)))

        self.assertAlmostEqual(compare(tilted(29), plain).max_axis_angle_deg, 29, places=6)
        self.rejects("axes_not_comparable", compare, tilted(31), plain)
        self.rejects("source_mismatch", compare, finding(BOX, series_uid="2.25.9"), finding(BOX))


class HandoffExampleTests(unittest.TestCase):
    def test_committed_file_matches_the_code(self):
        committed = dental_examples.OUTPUT.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(committed, dental_examples.render(), "run: uv run --locked python experiments/dental_examples.py")


if __name__ == "__main__":
    unittest.main()
