"""CPR panorama and 2D-3D mapping against analytic answers (#81)."""

import json
import math
import unittest

import numpy as np

from mpr_volume import oblique_slice
from plugins.contracts import ContractError
from plugins.dental_panorama.cpr import ArchSpec, build_panorama
from tests.dental_fixtures import IDENTITY, rotation, volume

RADIUS, ARC = 20.0, math.radians(140)
GRADIENT, OFFSET = np.array((3.0, -2.0, 5.0)), 100.0


def arc_point(angle, radius=RADIUS, z=0.0):
    """An arch opening backwards: angle 0 is the midline front (-y), positive towards the patient's left (+x)."""
    return (radius * math.sin(angle), -radius * math.cos(angle), z)


def arch(count=15, **changes):
    angles = np.linspace(-ARC / 2, ARC / 2, count)
    return ArchSpec(**{"control_points": tuple(arc_point(a) for a in angles), "above_mm": 6.0, "below_mm": 4.0,
                       "step_mm": 0.25, **changes})


def linear(target):
    """Voxels = GRADIENT . position + OFFSET. Trilinear sampling is exact, so every pixel has a known value."""
    grid = np.stack(np.meshgrid(*(np.arange(n) for n in target.voxels.shape), indexing="ij"), -1)
    points = grid @ target.affine()[:3, :3].T + target.affine()[:3, 3]
    return volume(target.voxels.shape, target.spacing_mm, target.origin_mm,
                  (target.row_direction, target.column_direction, target.normal), points @ GRADIENT + OFFSET)


def centred(shape, spacing, axes=IDENTITY, center=(0.0, -5.0, 0.0)):
    half = sum(np.array(axes[a]) * (shape[n] - 1) / 2 * spacing[n] for n, a in enumerate((2, 1, 0)))
    return volume(shape, spacing, tuple(float(v) for v in np.array(center) - half), axes)


VOLUMES = (centred((40, 120, 140), (0.6, 0.5, 0.45)), centred((60, 130, 130), (0.9, 0.6, 0.6), rotation((1, 2, 3), 15)))


class Coded(unittest.TestCase):
    def rejects(self, code, call, *args, **kwargs):
        with self.assertRaises(ContractError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)


class SpecTests(Coded):
    def test_bad_curves_are_rejected(self):
        a, b, c = (0, 0, 0), (10, 0, 0), (20, 5, 0)
        for points in ((a, b), (a, a, b), (a, b, b), (a, (0.5, 0, 0), b), (a, b, (20, 5, 0.1)), [a] * 65, None):
            with self.subTest(points):
                self.rejects("invalid_curve", arch, control_points=points)
        self.rejects("invalid_value", arch, control_points=(a, b, (math.nan, 0, 0)))
        self.rejects("invalid_type", arch, control_points=(a, b, "c"))
        self.rejects("invalid_curve", build_panorama, VOLUMES[0],
                     arch(control_points=((-10, -10, 0), (10, 10, 0), (10, -10, 0), (-10, 10, 0))))
        for points in (((0, 0, 0), (10, 0, 0), (0, 0, 0)), ((0, 0, 0), (10, 0, 0), (2, 0, 0))):     # straight back
            self.rejects("invalid_curve", build_panorama, VOLUMES[0], arch(control_points=points))
        self.assertEqual(len(arch(control_points=(a, b, c)).control_points), 3)

    def test_bad_settings_are_rejected(self):
        for changes, code in (({"step_mm": 0}, "invalid_value"), ({"step_mm": math.nan}, "invalid_value"), ({"step_mm": True}, "invalid_type"),
                              ({"above_mm": -1}, "invalid_value"), ({"below_mm": math.inf}, "invalid_value"),
                              ({"up": (0, 0, 2)}, "invalid_axes"), ({"up": (0, 0, 0)}, "invalid_axes"), ({"mode": "min"}, "invalid_value"),
                              ({"mode": "mean"}, "invalid_value"), ({"thickness_mm": 5}, "invalid_value"),
                              ({"mode": "max", "thickness_mm": 0.4}, "invalid_value")):
            with self.subTest(changes):
                self.rejects(code, arch, **changes)

    def test_limits(self):
        self.rejects("too_large", build_panorama, VOLUMES[0],
                     arch(step_mm=0.05, above_mm=200.0, below_mm=200.0, mode="mean", thickness_mm=10.0))
        self.rejects("invalid_curve", build_panorama, VOLUMES[0],
                     arch(control_points=((-10, 0, 0), (0, -1, 0), (-10, -2, 0)), mode="mean", thickness_mm=20.0))
        far = arch(control_points=tuple((x + 500, y, z) for x, y, z in arch().control_points))
        self.rejects("outside_volume", build_panorama, VOLUMES[0], far)


class CurveTests(Coded):
    def test_columns_follow_the_known_arc_at_equal_length(self):
        pano = build_panorama(VOLUMES[0], arch())
        radius = np.linalg.norm(pano.curve[:, :2], axis=1)
        segment = math.ceil(RADIUS * ARC / 14 / 0.25)
        np.testing.assert_allclose(radius[segment:-segment], RADIUS, atol=0.001)
        np.testing.assert_allclose(radius, RADIUS, atol=0.05)   # the two end segments have no outer neighbour
        gaps = np.linalg.norm(np.diff(pano.curve, axis=0), axis=1)
        np.testing.assert_allclose(gaps, 0.25, atol=1e-3)
        self.assertEqual(pano.pixels.shape, (24 + 16 + 1, len(pano.curve)))
        self.assertLess(abs((len(pano.curve) - 1) * 0.25 - RADIUS * ARC), 0.3)

    def test_the_curve_passes_through_every_control_point(self):
        spec = arch(control_points=((-20, 5, 0), (-12, -9, 0), (3, -14, 0), (14, -6, 0), (20, 6, 0)), step_mm=0.05)
        pano = build_panorama(VOLUMES[0], spec)
        for point in spec.control_points:
            self.assertLess(np.linalg.norm(pano.curve - np.array(point), axis=1).min(), 0.05)

    def test_right_to_left_drawing_shows_buccal_outwards_and_superior_on_top(self):
        pano = build_panorama(VOLUMES[0], arch())
        self.assertLess(pano.curve[0, 0], 0)                    # patient right (-x in LPS) is column 0
        middle = len(pano.curve) // 2
        np.testing.assert_allclose(pano.outward[middle], (0, -1, 0), atol=0.02)     # anterior
        self.assertGreater(pano.locate(0, middle, 0.0).point_lps[2], pano.locate(10, middle, 0.0).point_lps[2])

    def test_a_tilted_up_direction(self):
        axes = np.array(rotation((1, 1, 0), 20))
        spec = arch(control_points=tuple(tuple(float(v) for v in np.array(p) @ axes) for p in arch().control_points),
                    up=tuple(float(v) for v in axes[2]))
        pano = build_panorama(VOLUMES[0], spec)
        np.testing.assert_allclose(pano.outward @ axes[2], 0, atol=1e-9)
        np.testing.assert_allclose(pano.curve @ axes[2], 0, atol=1e-9)


class SamplingTests(Coded):
    def test_every_pixel_has_the_analytic_value(self):
        for target in map(linear, VOLUMES):
            pano = build_panorama(target, arch())
            self.assertGreater(pano.mask.mean(), 0.9)
            rows, cols = np.nonzero(pano.mask)
            for row, col in list(zip(rows, cols))[::97]:
                expected = np.array(pano.locate(int(row), int(col), 0.0).point_lps) @ GRADIENT + OFFSET
                self.assertAlmostEqual(pano.pixels[row, col], expected, places=6)

    def test_mean_slab_of_a_linear_volume_equals_the_middle_sheet(self):
        target = linear(VOLUMES[0])
        single, mean = build_panorama(target, arch()), build_panorama(target, arch(mode="mean", thickness_mm=4.0))
        both = single.mask & mean.mask
        np.testing.assert_allclose(mean.pixels[both], single.pixels[both], atol=1e-6)
        self.assertEqual(mean.half_thickness_mm, 2.0)

    def test_max_slab_reports_the_depth_it_used(self):
        # A bright bead 2 mm buccal of the curve at a known angle and height.
        base = centred((60, 160, 160), (0.4, 0.4, 0.4), center=(0.0, -8.0, 0.0))
        bead = np.array(arc_point(0.4, RADIUS + 2.0, 1.5))
        grid = np.stack(np.meshgrid(*(np.arange(n) for n in base.voxels.shape), indexing="ij"), -1)
        away = np.linalg.norm(grid @ base.affine()[:3, :3].T + base.affine()[:3, 3] - bead, axis=-1)
        target = volume(base.voxels.shape, base.spacing_mm, base.origin_mm, IDENTITY, np.maximum(0, 3 - away))
        pano = build_panorama(target, arch(mode="max", thickness_mm=6.0))
        row, col = np.unravel_index(np.nanargmax(pano.pixels), pano.pixels.shape)
        self.assertAlmostEqual(col * 0.25, RADIUS * (0.4 + ARC / 2), delta=0.3)
        self.assertAlmostEqual((pano.rows_above - row) * 0.25, 1.5, delta=0.25)
        self.assertGreater(pano.pixels[row, col], 2.5)          # the bead peaks at 3; a mean would be far lower
        self.assertLess(np.nanmax(build_panorama(target, arch(mode="mean", thickness_mm=6.0)).pixels), 2.0)
        place = pano.locate(int(row), int(col))
        self.assertEqual(place.depth_source, "max_sample")
        self.assertLess(math.dist(place.point_lps, bead), 0.45)
        on_curve = pano.locate(int(row), int(col), 0.0)         # ignoring depth would be 2 mm wrong
        self.assertGreater(math.dist(on_curve.point_lps, bead), 1.5)

    def test_pixels_outside_the_volume_are_nan_and_masked(self):
        pano = build_panorama(VOLUMES[0], arch(above_mm=30.0))
        self.assertFalse(pano.mask.all())
        np.testing.assert_array_equal(np.isnan(pano.pixels), ~pano.mask)
        row, col = np.argwhere(~pano.mask)[0]
        self.rejects("outside_volume", pano.locate, int(row), int(col))
        # A slab pixel is valid only when all of its depths are inside.
        tight = centred((40, 60, 110), (0.6, 0.5, 0.45), center=(0.0, -10.0, 0.0))      # ends 5 mm in front of the arch
        thin, thick = build_panorama(tight, arch()), build_panorama(tight, arch(mode="mean", thickness_mm=16.0))
        middle = len(thin.curve) // 2
        self.assertTrue(thin.mask[24, middle])
        self.assertFalse(thick.mask[24, middle])


class MappingTests(Coded):
    def setUp(self):
        self.pano = build_panorama(VOLUMES[0], arch(mode="mean", thickness_mm=6.0))

    def test_2d_3d_2d_round_trip(self):
        rows, cols = self.pano.pixels.shape
        for row in (0.0, 3.3, rows - 1.0):
            for col in (0.0, 0.4, 57.25, 100.0, cols - 1.0):
                for depth in (-9.0, -2.9, 0.0, 1.7, 9.0):
                    with self.subTest((row, col, depth)):
                        place = self.pano.locate(row, col, depth)
                        back = self.pano.project(place.point_lps)
                        np.testing.assert_allclose((back.row, back.col, back.depth_mm), (row, col, depth), atol=1e-6)
                        self.assertEqual(back.in_slab, abs(depth) <= 3.0)
                        self.assertEqual(place.in_slab, abs(depth) <= 3.0)

    def test_known_point_lands_on_the_known_place(self):
        place = self.pano.project(arc_point(-0.5, RADIUS - 1.5, 2.0))
        self.assertAlmostEqual(place.col * 0.25, RADIUS * (ARC / 2 - 0.5), delta=0.05)
        self.assertAlmostEqual(place.row, 24 - 8, places=6)
        self.assertAlmostEqual(place.depth_mm, -1.5, delta=0.02)

    def test_points_off_the_panorama_are_rejected(self):
        for point in (arc_point(0, z=6.2), arc_point(0, z=-4.2), arc_point(ARC / 2 + 0.1), arc_point(0, RADIUS + 10.5), (0, 200, 0)):
            self.rejects("outside_panorama", self.pano.project, point)
        self.rejects("invalid_value", self.pano.project, (math.nan, 0, 0))
        rows, cols = self.pano.pixels.shape
        for row, col in ((-0.1, 0), (rows, 0), (0, -0.1), (0, cols), (math.nan, 0)):
            self.rejects("invalid_value", self.pano.locate, row, col, 0.0)
        self.rejects("invalid_value", self.pano.locate, 0, 0, 10.5)

    def test_a_point_between_two_arms_is_ambiguous(self):
        u_shape = ((-4, 10, 0), (-4, 0, 0), (-4, -10, 0), (0, -14, 0), (4, -10, 0), (4, 0, 0), (4, 10, 0))
        pano = build_panorama(VOLUMES[0], arch(control_points=u_shape))
        self.rejects("ambiguous_position", pano.project, (0, 4, 0))
        self.assertAlmostEqual(abs(pano.project((-13, 4, 0)).depth_mm), 9.0, delta=0.1)

    def test_depth_is_always_named(self):
        self.assertEqual(self.pano.locate(20, 60).depth_source, "curve")
        self.assertEqual(self.pano.locate(20, 60, 1.0).depth_source, "given")

    def test_cross_section_feeds_core_oblique_slice(self):
        target = linear(VOLUMES[0])
        pano = build_panorama(target, arch())
        section = pano.cross_section(20, 80)
        image = oblique_slice(target, size=(21, 21), step_mm=0.5, **section)
        expected = np.array(pano.locate(20, 80, 0.0).point_lps) @ GRADIENT + OFFSET
        self.assertAlmostEqual(image["pixels"][10, 10], expected, places=6)
        self.assertAlmostEqual(abs(np.dot(image["column_direction"], pano.outward[80])), 1.0, places=6)

    def test_the_sampling_id_follows_source_and_settings(self):
        same = build_panorama(VOLUMES[0], arch(mode="mean", thickness_mm=6.0))
        self.assertEqual(self.pano.sampling_id, same.sampling_id)
        others = {build_panorama(VOLUMES[0], arch()).sampling_id, build_panorama(VOLUMES[0], arch(above_mm=5.0)).sampling_id,
                  build_panorama(VOLUMES[0], arch(count=16)).sampling_id, build_panorama(VOLUMES[1], arch()).sampling_id}
        self.assertEqual(len(others | {same.sampling_id}), 5)
        self.assertEqual(json.loads(json.dumps(same.derivation))["shape"], list(same.pixels.shape))


if __name__ == "__main__":
    unittest.main()
