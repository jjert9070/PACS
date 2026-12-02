"""Unit tests for MIP-based automatic dental arch extraction and fallback (#78 Phase 4)."""

import math
import unittest

import numpy as np

from plugins.contracts import ContractError
from plugins.dental_panorama.auto_arch import AutoArchUnavailable, METHOD_VERSION, extract_arch_curve
from plugins.dental_panorama.cpr import ArchSpec, build_panorama
from tests.dental_fixtures import IDENTITY, rotation, volume


def make_arch_volume(
    shape=(24, 120, 120),
    spacing=(0.8, 0.5, 0.5),
    radius_mm=22.0,
    arc_deg=140.0,
    tube_radius_mm=2.4,
    gaps_deg=(),
    noise_sigma=0.0,
    artifact=None,
    axes=IDENTITY,
    center=(0.0, -5.0, 0.0),
    seed=0,
):
    """Build a synthetic CBCT-like volume containing a bright U-shaped dental arch in LPS mm."""
    half = sum(np.array(axes[a]) * (shape[n] - 1) / 2 * spacing[n] for n, a in enumerate((2, 1, 0)))
    origin = tuple(float(v) for v in np.array(center) - half)
    base = volume(shape, spacing, origin, axes)

    grid = np.stack(np.meshgrid(*(np.arange(n) for n in shape), indexing="ij"), -1)
    pts = grid @ base.affine()[:3, :3].T + base.affine()[:3, 3]
    # Express points in the volume's local arch frame (x: right->left, y: ant->post, z: inf->sup)
    rot_mat = np.array(axes, dtype=float)
    local = (pts - np.array(center)) @ rot_mat.T

    # Ground-truth arch curve in local coordinates: x = R*sin(a), y = -R*cos(a) + 5, z = 0
    angles = np.linspace(-math.radians(arc_deg) / 2, math.radians(arc_deg) / 2, 180)
    keep = np.ones(len(angles), dtype=bool)
    for lo_deg, hi_deg in gaps_deg:
        keep &= ~((np.degrees(angles) >= lo_deg) & (np.degrees(angles) <= hi_deg))

    gt_local = np.column_stack((radius_mm * np.sin(angles), -radius_mm * np.cos(angles) + 5.0, np.zeros_like(angles)))
    gt_lps = gt_local @ rot_mat + np.array(center)

    # Evaluate distance from each voxel to the populated arch segments
    active = gt_local[keep]
    # Fast distance to active arch polyline points (coarse stride is plenty for 2.4mm tube)
    sub = active[::2]
    diff = local[..., None, :] - sub[None, None, None, :, :]
    dist = np.linalg.norm(diff, axis=-1).min(axis=-1)
    voxels = np.where(dist <= tube_radius_mm, 1400.0 * np.exp(-0.5 * (dist / (0.65 * tube_radius_mm)) ** 2), 0.0)
    # Faint jawbone halo
    voxels += np.where(dist <= 2.2 * tube_radius_mm, 220.0, 0.0)

    if artifact is not None:
        ax, ay, az, ar, aval = artifact
        adist = np.linalg.norm(local - np.array([ax, ay, az]), axis=-1)
        voxels = np.where(adist <= ar, aval, voxels)

    if noise_sigma > 0:
        rng = np.random.default_rng(seed)
        voxels = voxels + rng.normal(0.0, noise_sigma, size=voxels.shape)

    vol = volume(shape, spacing, origin, axes, voxels)
    return vol, gt_lps


class AutoArchTests(unittest.TestCase):
    def test_extracts_standard_arch_and_projects_ground_truth_accurately(self):
        vol, gt_lps = make_arch_volume()
        cand = extract_arch_curve(vol, index=vol.voxels.shape[0] // 2, slab_mm=8.0, num_points=9)
        self.assertEqual(cand.method, METHOD_VERSION)
        self.assertEqual(len(cand.control_points), 9)
        # Right-to-left order (-X to +X)
        self.assertLess(cand.control_points[0][0], cand.control_points[-1][0])

        spec = ArchSpec(
            control_points=cand.control_points,
            above_mm=6.0,
            below_mm=6.0,
            up=tuple(float(v) for v in vol.normal),
            step_mm=0.3,
            thickness_mm=4.0,
            mode="mean",
        )
        pano = build_panorama(vol, spec)
        # Project interior ground-truth points (avoiding 5% trimmed ends)
        depths = [abs(pano.project(pt.tolist()).depth_mm) for pt in gt_lps[15:-15:5]]
        self.assertLess(float(np.mean(depths)), 1.0)
        self.assertLess(float(np.max(depths)), 2.0)

    def test_bridges_missing_tooth_gaps_smoothly(self):
        vol, gt_lps = make_arch_volume(gaps_deg=((-35.0, -15.0), (20.0, 38.0)))
        cand = extract_arch_curve(vol, index=vol.voxels.shape[0] // 2, slab_mm=8.0, num_points=9)
        spec = ArchSpec(
            control_points=cand.control_points,
            above_mm=6.0,
            below_mm=6.0,
            up=tuple(float(v) for v in vol.normal),
            step_mm=0.3,
            thickness_mm=4.0,
            mode="mean",
        )
        pano = build_panorama(vol, spec)
        depths = [abs(pano.project(pt.tolist()).depth_mm) for pt in gt_lps[15:-15:5]]
        self.assertLess(float(np.mean(depths)), 1.2)

    def test_handles_noise_and_metal_artifact(self):
        vol, gt_lps = make_arch_volume(noise_sigma=65.0, artifact=(-18.0, 18.0, 0.0, 2.5, 2500.0), seed=7)
        cand = extract_arch_curve(vol, index=vol.voxels.shape[0] // 2, slab_mm=8.0, num_points=9)
        spec = ArchSpec(
            control_points=cand.control_points,
            above_mm=6.0,
            below_mm=6.0,
            up=tuple(float(v) for v in vol.normal),
            step_mm=0.3,
            thickness_mm=4.0,
            mode="mean",
        )
        pano = build_panorama(vol, spec)
        depths = [abs(pano.project(pt.tolist()).depth_mm) for pt in gt_lps[15:-15:5]]
        self.assertLess(float(np.mean(depths)), 1.5)

    def test_handles_tilted_axial_volume(self):
        axes = rotation((1, 0, 0), 12.0)
        vol, gt_lps = make_arch_volume(axes=axes)
        cand = extract_arch_curve(vol, index=vol.voxels.shape[0] // 2, slab_mm=8.0, num_points=9)
        up = np.array(vol.normal)
        if up[2] < 0:
            up = -up
        spec = ArchSpec(
            control_points=cand.control_points,
            above_mm=6.0,
            below_mm=6.0,
            up=tuple(float(v) for v in up),
            step_mm=0.3,
            thickness_mm=4.0,
            mode="mean",
        )
        pano = build_panorama(vol, spec)
        depths = [abs(pano.project(pt.tolist()).depth_mm) for pt in gt_lps[15:-15:5]]
        self.assertLess(float(np.mean(depths)), 1.5)

    def test_falls_back_if_arch_crosses_a_distant_bright_structure(self):
        vol, _ = make_arch_volume(artifact=(28, 23, 0, 4, 2000))
        with self.assertRaises(AutoArchUnavailable) as ctx:
            extract_arch_curve(vol, vol.voxels.shape[0] // 2, 8.0)
        self.assertEqual(ctx.exception.code, "invalid_candidate")
        self.assertIn("떨어진 곡선 구간", str(ctx.exception))

    def test_tracks_selected_superior_and_inferior_jaw_planes(self):
        lower, _ = make_arch_volume(radius_mm=17)
        upper, _ = make_arch_volume(radius_mm=26)
        gap = np.zeros_like(lower.voxels[:8])
        voxels = np.concatenate((lower.voxels, gap, upper.voxels))
        both = volume(voxels.shape, lower.spacing_mm, lower.origin_mm, IDENTITY, voxels)
        indices = (lower.voxels.shape[0] // 2, len(lower.voxels) + len(gap) + len(upper.voxels) // 2)
        candidates = [extract_arch_curve(both, index, 8.0) for index in indices]
        for index, candidate in zip(indices, candidates):
            expected_z = both.origin_mm[2] + index * both.spacing_mm[0]
            points = np.asarray(candidate.control_points)
            np.testing.assert_allclose(points[:, 2], expected_z, atol=1e-9)
            self.assertLess(points[0, 0], points[-1, 0])
        self.assertGreater(candidates[1].arch_length_mm, candidates[0].arch_length_mm)

    def test_failure_cases_raise_auto_arch_unavailable(self):
        # 1. Flat / empty volume
        empty = volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), IDENTITY, np.zeros((16, 80, 80)))
        with self.assertRaises(AutoArchUnavailable) as ctx:
            extract_arch_curve(empty, 8, 6.0)
        self.assertEqual(ctx.exception.code, "empty_image")

        # 2. Pure random noise
        rng = np.random.default_rng(42)
        noisy = volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), IDENTITY, rng.normal(0.0, 50.0, (16, 80, 80)))
        with self.assertRaises(AutoArchUnavailable):
            extract_arch_curve(noisy, 8, 6.0)

        # 3. Single tiny bright spot
        spot = np.zeros((16, 80, 80))
        spot[7:9, 39:42, 39:42] = 1500.0
        tiny = volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), IDENTITY, spot)
        with self.assertRaises(AutoArchUnavailable):
            extract_arch_curve(tiny, 8, 6.0)

        # 4. Non-axial (coronal) volume rejected by guide orientation check
        coronal = volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), ((1, 0, 0), (0, 0, 1), (0, -1, 0)))
        with self.assertRaises(ContractError) as ctx:
            extract_arch_curve(coronal, 8, 6.0)
        self.assertEqual(ctx.exception.code, "unsupported_orientation")

    def test_invalid_num_points_is_rejected(self):
        vol, _ = make_arch_volume()
        for bad in (2, 30, True):
            with self.assertRaises(ContractError) as ctx:
                extract_arch_curve(vol, 12, 8.0, num_points=bad)
            self.assertEqual(ctx.exception.code, "invalid_value")


if __name__ == "__main__":
    unittest.main()
