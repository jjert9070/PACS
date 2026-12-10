"""Evaluate automatic dental arch extraction success rate and coordinate projection error (#78 Phase 4).

Uses deterministic synthetic CBCT volumes (standard arches, missing-tooth gaps,
noise, metal artifacts, tilted axial planes, and negative fallback cases) to
report extraction success rate and 3D/2D coordinate projection errors in mm.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.contracts import ContractError
from plugins.dental_panorama.auto_arch import AutoArchUnavailable, METHOD_VERSION, extract_arch_curve
from plugins.dental_panorama.cpr import ArchSpec, build_panorama
from tests.dental_fixtures import IDENTITY, rotation, volume
from tests.test_dental_auto_arch import make_arch_volume


def _evaluate_positive(name: str, vol, gt_lps: np.ndarray) -> dict:
    index = vol.voxels.shape[0] // 2
    try:
        cand = extract_arch_curve(vol, index=index, slab_mm=8.0, num_points=9)
    except (AutoArchUnavailable, ContractError) as err:
        return {"case": name, "expected": "success", "succeeded": False, "error_code": err.code}

    up = np.array(vol.normal, dtype=float)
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

    # Interior ground-truth points (excluding extreme 8% ends)
    eval_pts = gt_lps[15:-15:3]
    depth_errors: list[float] = []
    roundtrip_errors: list[float] = []
    projected = 0
    for pt in eval_pts:
        try:
            loc = pano.project(pt.tolist())
        except ContractError:
            continue
        projected += 1
        depth_errors.append(abs(loc.depth_mm))
        back = pano.locate(loc.row, loc.col, loc.depth_mm)
        roundtrip_errors.append(float(np.linalg.norm(np.array(back.point_lps) - pt)))

    curve_dists = [float(np.linalg.norm(pano.curve - pt, axis=1).min()) for pt in eval_pts]
    return {
        "case": name,
        "expected": "success",
        "succeeded": True,
        "projected_fraction": round(projected / len(eval_pts), 4),
        "mean_depth_error_mm": round(float(np.mean(depth_errors)), 4),
        "p95_depth_error_mm": round(float(np.percentile(depth_errors, 95)), 4),
        "max_depth_error_mm": round(float(np.max(depth_errors)), 4),
        "mean_curve_distance_mm": round(float(np.mean(curve_dists)), 4),
        "max_roundtrip_error_mm": round(float(np.max(roundtrip_errors)), 6),
        "arch_length_mm": round(cand.arch_length_mm, 2),
        "bin_coverage": round(cand.bin_coverage, 4),
    }


def _evaluate_negative(name: str, vol) -> dict:
    index = vol.voxels.shape[0] // 2
    try:
        extract_arch_curve(vol, index=index, slab_mm=8.0, num_points=9)
        return {"case": name, "expected": "fallback_manual", "fallback_triggered": False, "error_code": None}
    except (AutoArchUnavailable, ContractError) as err:
        return {"case": name, "expected": "fallback_manual", "fallback_triggered": True, "error_code": err.code}


def run_evaluation() -> dict:
    positive_specs = [
        ("standard_r22", make_arch_volume(radius_mm=22.0, arc_deg=140.0)),
        ("narrow_r17", make_arch_volume(radius_mm=17.0, arc_deg=135.0)),
        ("wide_r26", make_arch_volume(radius_mm=26.0, arc_deg=145.0)),
        ("single_missing_tooth_gap", make_arch_volume(radius_mm=22.0, gaps_deg=((-32.0, -14.0),))),
        ("double_missing_tooth_gaps", make_arch_volume(radius_mm=22.0, gaps_deg=((-35.0, -18.0), (18.0, 35.0)))),
        ("gaussian_noise_sigma65", make_arch_volume(radius_mm=22.0, noise_sigma=65.0, seed=11)),
        ("noise_and_metal_artifact", make_arch_volume(radius_mm=22.0, noise_sigma=65.0, artifact=(-18.0, 18.0, 0.0, 2.5, 2500.0), seed=19)),
        ("tilted_axial_12deg", make_arch_volume(radius_mm=22.0, axes=rotation((1, 0, 0), 12.0))),
    ]
    positive_results = [_evaluate_positive(name, vol, gt) for name, (vol, gt) in positive_specs]

    rng = np.random.default_rng(123)
    spot = np.zeros((16, 80, 80))
    spot[7:9, 39:42, 39:42] = 1500.0
    negative_specs = [
        ("empty_volume", volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), IDENTITY, np.zeros((16, 80, 80)))),
        ("pure_gaussian_noise", volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), IDENTITY, rng.normal(0.0, 50.0, (16, 80, 80)))),
        ("tiny_isolated_spot", volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), IDENTITY, spot)),
        ("non_axial_coronal", volume((16, 80, 80), (0.8, 0.5, 0.5), (-20.0, -20.0, -6.0), ((1, 0, 0), (0, 0, 1), (0, -1, 0)))),
    ]
    negative_results = [_evaluate_negative(name, vol) for name, vol in negative_specs]

    ok = [r for r in positive_results if r["succeeded"]]
    fallback_ok = [r for r in negative_results if r["fallback_triggered"]]
    return {
        "date": str(date.today()),
        "method": METHOD_VERSION,
        "dataset_note": "Deterministic synthetic CBCT benchmark (not clinical CBCT performance).",
        "summary": {
            "positive_cases": len(positive_results),
            "positive_succeeded": len(ok),
            "extraction_success_rate": round(len(ok) / len(positive_results), 4),
            "negative_cases": len(negative_results),
            "negative_fallback_rate": round(len(fallback_ok) / len(negative_results), 4),
            "overall_mean_depth_error_mm": round(float(np.mean([r["mean_depth_error_mm"] for r in ok])), 4) if ok else None,
            "overall_max_depth_error_mm": round(float(np.max([r["max_depth_error_mm"] for r in ok])), 4) if ok else None,
            "overall_max_roundtrip_error_mm": round(float(np.max([r["max_roundtrip_error_mm"] for r in ok])), 6) if ok else None,
        },
        "positive_results": positive_results,
        "negative_results": negative_results,
    }


def main() -> None:
    report = run_evaluation()
    out = ROOT / "docs" / "dental" / "results" / "auto-arch-eval-2026-12-02.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
