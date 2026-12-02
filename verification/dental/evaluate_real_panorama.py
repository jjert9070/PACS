"""Offline Phase 5 A exercise with the three public ScienceDB review samples.

Only aggregate geometry and outcomes are printed. Optional previews contain
image data and are intended for local review outside the repository.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from pydicom import dcmread

from plugins.contracts import ContractError
from plugins.dental_panorama import plugin
from plugins.dental_panorama.cpr import MAX_PROJECT_DEPTH_MM, Panorama
from src.pacs.domains.imaging.mpr_volume import Volume, oblique_slice
from verification.dental.review_local_roi import dicom_geometry, roi_lps


ALIASES = ("A-01", "A-02", "A-03")
STRIDE = 2
GUIDE_SLAB_MM = 10


def local_working_volume(folder: Path, center: np.ndarray) -> tuple[Volume, int, dict]:
    files = sorted(folder.glob("*.dcm"))
    affine, dimensions, references = dicom_geometry(files)
    spacing = np.linalg.norm(affine[:3, :3], axis=0)
    row, column, normal = (affine[:3, :3] / spacing).T
    positions = [dcmread(path, stop_before_pixels=True, specific_tags=["ImagePositionPatient"])
                 .ImagePositionPatient for path in files]
    ordered = np.argsort(np.asarray(positions, dtype=float) @ normal)
    center_index = int(np.rint(np.linalg.solve(affine, [*center, 1])[2]))
    if not 0 <= center_index < len(files):
        raise ValueError("roi_center_outside_source")
    half = max(1, int(21 / spacing[2] / STRIDE))
    indices = [k for k in range(center_index - half * STRIDE,
                                center_index + (half + 1) * STRIDE, STRIDE)
               if 0 <= k < len(files)]
    if len(indices) < 2:
        raise ValueError("insufficient_working_slices")
    first = dcmread(files[ordered[indices[0]]], stop_before_pixels=True)
    voxel_data = []
    for index in indices:
        ds = dcmread(files[ordered[index]])
        pixels = ds.pixel_array[::STRIDE, ::STRIDE].astype(np.float64)
        voxel_data.append(pixels * float(ds.get("RescaleSlope", 1)) + float(ds.get("RescaleIntercept", 0)))
    voxels = np.stack(voxel_data)
    voxels.setflags(write=False)
    volume = Volume(
        voxels, tuple(float(s) * STRIDE for s in spacing[::-1]),
        tuple(float(v) for v in positions[ordered[indices[0]]]),
        tuple(row), tuple(column), tuple(normal),
        tuple(f"offline-{index}" for index in indices), str(first.SeriesInstanceUID),
        str(first.get("FrameOfReferenceUID", "")),
    )
    return volume, indices.index(center_index), {
        "source_slices": len(files),
        "source_fov_mm_xyz": np.round(dimensions * spacing, 2).tolist(),
        "working_shape_zyx": list(volume.voxels.shape),
        "spacing_mm_zyx": [round(s, 5) for s in volume.spacing_mm],
        "source_frame_uid_present": references["FrameOfReferenceUID_present"],
    }


def grayscale(pixels: np.ndarray) -> Image.Image:
    finite = pixels[np.isfinite(pixels)]
    if finite.size == 0:
        return Image.new("RGB", (pixels.shape[1], pixels.shape[0]))
    low, high = np.percentile(finite, (2, 99.5))
    values = np.clip((np.where(np.isfinite(pixels), pixels, low) - low) / max(high - low, 1), 0, 1)
    return Image.fromarray((values * 255).astype(np.uint8)).convert("RGB")


def nearest_sampled_plane(panorama: Panorama, point: np.ndarray) -> tuple[float, int, float]:
    """Discrete CPR reference using plane distances, independent of project/locate interpolation."""
    up = np.asarray(panorama.spec.up)
    offsets = point - panorama.curve
    tangent = np.cross(panorama.outward, up)
    distance = np.abs(np.sum(offsets * tangent, axis=1))
    depth = np.sum(offsets * panorama.outward, axis=1)
    rows = panorama.rows_above - offsets @ up / panorama.spec.step_mm
    eligible = (np.abs(depth) <= MAX_PROJECT_DEPTH_MM) & (rows >= 0) & (rows <= panorama.pixels.shape[0] - 1)
    if not np.any(eligible):
        raise ValueError("outside_reference_planes")
    column = int(np.argmin(np.where(eligible, distance, np.inf)))
    return float(rows[column]), column, float(distance[column])


def forward_marker_pixel(panorama: Panorama, center: np.ndarray) -> tuple[int, int, float]:
    """Independently render a marker at the supplied LPS center into the sampled CPR slab."""
    height, width = panorama.pixels.shape
    vertical = (panorama.rows_above - np.arange(height)) * panorama.spec.step_mm
    midpoints = panorama.curve[None, :, :] + vertical[:, None, None] * np.asarray(panorama.spec.up)
    offsets = center - midpoints
    outward = panorama.outward[None, :, :]
    distances = np.sum(offsets * outward, axis=2)
    depth = np.clip(distances, -panorama.half_thickness_mm, panorama.half_thickness_mm)
    residual = np.linalg.norm(offsets - depth[..., None] * outward, axis=2)
    residual[~panorama.mask] = np.inf
    row, col = divmod(int(np.argmin(residual)), width)
    if not np.isfinite(residual[row, col]):
        raise ValueError("no_valid_marker_projection")
    return row, col, float(residual[row, col])


def evaluate_case(folder: Path, preview_dir: Path | None) -> dict:
    result = {"alias": folder.name, "status": "unavailable"}
    slab = None
    panorama = None
    try:
        markups = json.loads((folder / "roi.mrk.json").read_text(encoding="utf-8"))["markups"]
        if len(markups) != 1:
            raise ValueError("expected_one_roi_for_this_review")
        center, _, _ = roi_lps(markups[0])
        volume, index, info = local_working_volume(folder, center)
        result.update(info)
        slab = plugin.guide(volume, index, GUIDE_SLAB_MM)
        automatic = plugin.auto_curve(volume, index, GUIDE_SLAB_MM)
        result["candidate"] = automatic["metrics"]
        result["status"] = "reconstruction_failed"
        panorama = plugin.reconstruct(volume, {
            "control_points": automatic["control_points"], "above_mm": 18, "below_mm": 18,
            "step_mm": 0.5, "mode": "max", "thickness_mm": 8,
        })
        result.update(status="reconstructed", image_shape=list(panorama.pixels.shape),
                      valid_fraction=round(float(panorama.mask.mean()), 4))
        projected = panorama.project(center.tolist())
        row, column, plane_distance = nearest_sampled_plane(panorama, center)
        result["roi_projection_vs_discrete_reference_px"] = round(float(np.hypot(projected.row - row, projected.col - column)), 4)
        result["roi_reference_plane_distance_mm"] = round(plane_distance, 4)
        known = panorama.locate(projected.row, projected.col, projected.depth_mm)
        result["roi_roundtrip_mm"] = round(float(np.linalg.norm(np.asarray(known.point_lps) - center)), 5)
        result["roi_center_in_slab"] = projected.in_slab
        if projected.in_slab:
            marker_row, marker_col, marker_distance = forward_marker_pixel(panorama, center)
            result["roi_projection_vs_forward_marker_px"] = round(
                float(np.hypot(projected.row - marker_row, projected.col - marker_col)), 4,
            )
            result["roi_forward_marker_sample_distance_mm"] = round(marker_distance, 4)
        representative = panorama.locate(projected.row, projected.col)
        result["roi_to_representative_mm"] = round(float(np.linalg.norm(np.asarray(representative.point_lps) - center)), 3)
        plane = panorama.cross_section(projected.row, projected.col)
        sampled = oblique_slice(volume, plane["center_mm"], plane["normal"], plane["up"], (41, 41), 0.5)
        result["perpendicular_section_shape"] = list(sampled["pixels"].shape)
    except ContractError as error:
        result["reason"] = error.code
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        result["reason"] = type(error).__name__

    if preview_dir is not None and slab is not None:
        guide = grayscale(slab["pixels"])
        if "candidate" in result:
            points = [(col, row) for row, col in automatic["pixel_points"]]
            ImageDraw.Draw(guide).line(points, fill="#22d3ee", width=2)
        guide.save(preview_dir / f"{folder.name}-guide.png")
        if panorama is not None:
            grayscale(panorama.pixels).save(preview_dir / f"{folder.name}-cpr.png")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_root", type=Path)
    parser.add_argument("--preview-dir", type=Path)
    args = parser.parse_args()
    if args.preview_dir is not None:
        args.preview_dir.mkdir(parents=True, exist_ok=True)
    results = [evaluate_case(args.review_root / alias, args.preview_dir) for alias in ALIASES]
    print(json.dumps({
        "method": "mip_polar_v1",
        "selection": "three previously audited convenience samples, one ROI-centered axial slab per case",
        "guide_slab_mm": GUIDE_SLAB_MM,
        "candidate_count": sum("candidate" in r for r in results),
        "reconstructed_count": sum(r["status"] == "reconstructed" for r in results),
        "attempted_count": len(results),
        "results": results,
    }, indent=2))


if __name__ == "__main__":
    main()
