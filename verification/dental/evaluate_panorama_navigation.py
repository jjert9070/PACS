"""Compare automated navigation paths on one synthetic two-jaw volume (#104 A4.3).

This measures machine time and picked jaw on two known markers. It provides no
human task timing or clinical interpretation, and records CPR setup separately.
"""

import json
from time import perf_counter

import numpy as np

from plugins.dental_panorama import plugin
from src.pacs.domains.imaging.mpr_volume import orthogonal_slice
from tests.dental_fixtures import IDENTITY, volume
from tests.test_dental_auto_arch import make_arch_volume


REPEATS = 15
MARKERS = (("inferior", 5000.0), ("superior", 10000.0))


def build_case():
    lower, lower_truth = make_arch_volume(radius_mm=17)
    upper, upper_truth = make_arch_volume(radius_mm=26)
    separation = len(lower.voxels) + 8
    anatomy = np.concatenate((lower.voxels, np.zeros_like(lower.voxels[:8]), upper.voxels))
    source = volume(anatomy.shape, lower.spacing_mm, lower.origin_mm, IDENTITY, anatomy)
    stride = lower.spacing_mm[0]
    centers = (lower_truth[len(lower_truth) // 2], upper_truth[len(upper_truth) // 2] + [0, 0, separation * stride])
    marker_data = anatomy.copy()
    inverse = np.linalg.inv(source.affine())
    for center, (_, intensity) in zip(centers, MARKERS):
        z, y, x = (inverse @ np.r_[center, 1])[:3]
        locations = np.ogrid[:anatomy.shape[0], :anatomy.shape[1], :anatomy.shape[2]]
        distance = sum(((axis - index) * spacing) ** 2
                       for axis, index, spacing in zip(locations, (z, y, x), source.spacing_mm))
        marker_data[distance <= 1.8**2] = intensity
    marked = volume(anatomy.shape, lower.spacing_mm, lower.origin_mm, IDENTITY, marker_data)
    indices = (len(lower.voxels) // 2, separation + len(upper.voxels) // 2)
    return source, marked, indices


def build_panoramas(source, marked, indices):
    panoramas = []
    for index in indices:
        arch = plugin.auto_curve(source, index, 8)
        panoramas.append(plugin.reconstruct(marked, {
            "control_points": arch["control_points"], "above_mm": 6, "below_mm": 6,
            "step_mm": 0.4, "thickness_mm": 6, "mode": "max",
        }))
    return panoramas


def find_axial(marked, signature, starting_plane):
    order = sorted(range(marked.voxels.shape[0]), key=lambda index: (abs(index - starting_plane), index))
    for count, index in enumerate(order, 1):
        pixels = orthogonal_slice(marked, "axial", index)["pixels"]
        if np.any(pixels == signature):
            return ("inferior" if index < starting_plane else "superior"), count
    return "missing", len(order)


def find_panorama(panoramas, signature):
    for count, (panorama, (jaw, _)) in enumerate(zip(panoramas, MARKERS), 1):
        # A peak resampled within 5% of its known phantom signature identifies the target.
        peak = np.nanmax(panorama.pixels)
        if abs(peak - signature) <= signature * 0.05:
            return jaw, count
    return "missing", len(panoramas)


def evaluate():
    source, marked, indices = build_case()
    start = perf_counter()
    ready = build_panoramas(source, marked, indices)
    setup_ms = 1000 * (perf_counter() - start)
    mid = int(np.mean(indices))
    methods = {
        "axial": lambda signature: find_axial(marked, signature, mid),
        "cpr_ready": lambda signature: find_panorama(ready, signature),
        "cpr_with_setup": lambda signature: find_panorama(build_panoramas(source, marked, indices), signature),
    }
    samples = {name: [] for name in methods}
    for repeat in range(REPEATS):
        for expected, signature in MARKERS:
            order = tuple(methods) if repeat % 2 == 0 else tuple(reversed(methods))
            for name in order:
                start = perf_counter()
                found, count = methods[name](signature)
                samples[name].append((1000 * (perf_counter() - start), found, expected, count))
    results = {}
    for name, rows in samples.items():
        elapsed = [ms for ms, _, _, _ in rows]
        results[name] = {
            "attempts": len(rows),
            "missing": sum(found == "missing" for _, found, _, _ in rows),
            "wrong_jaw": sum(found not in (expected, "missing") for _, found, expected, _ in rows),
            "median_ms": round(float(np.median(elapsed)), 3),
            "p95_ms": round(float(np.percentile(elapsed, 95)), 3),
            "median_views_examined": float(np.median([count for _, _, _, count in rows])),
        }
    return {
        "scope": "automated search in a single two-jaw synthetic volume; two visible markers; no human timing",
        "repeats_per_marker": REPEATS,
        "cpr_initial_setup_ms": round(setup_ms, 3),
        "results": results,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
