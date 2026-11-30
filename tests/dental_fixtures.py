"""Synthetic dental fixtures with known answers (#81). No patient data; B and C can both use them."""

import math

import numpy as np

from mpr_volume import Volume
from plugins.contracts import OrientedBox, SpatialFinding, volume_snapshot_id

SERIES_UID, FRAME_UID = "2.25.8101", "2.25.8102"
BACKGROUND, BONE = 0.0, 1000.0
IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def rotation(axis, degrees):
    """Rows are the rotated x, y, z axes."""
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    angle = math.radians(degrees)
    skew = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    matrix = np.eye(3) + math.sin(angle) * skew + (1 - math.cos(angle)) * skew @ skew
    return tuple(tuple(float(v) for v in row) for row in matrix.T)


def volume(shape=(60, 70, 80), spacing=(0.5, 0.4, 0.3), origin=(-12.0, -14.0, -15.0), axes=IDENTITY, voxels=None):
    """axes = (row direction, column direction, normal) like mpr_volume; spacing = (k, i, j) mm."""
    data = np.full(shape, BACKGROUND) if voxels is None else voxels
    return Volume(data, spacing, origin, axes[0], axes[1], axes[2],
                  tuple(f"{k:064x}" for k in range(data.shape[0])), SERIES_UID, FRAME_UID)


def paint(target, box):
    """A volume like `target` whose voxels inside `box` are bone. The painted size is the known answer."""
    grid = np.stack(np.meshgrid(*(np.arange(n) for n in target.voxels.shape), indexing="ij"), -1)
    points = grid @ target.affine()[:3, :3].T + target.affine()[:3, 3]
    local = np.abs((points - np.array(box.center_mm)) @ np.array(box.axes_lps).T)
    voxels = np.where((local <= np.array(box.size_mm) / 2).all(-1), BONE, BACKGROUND)
    return volume(voxels.shape, target.spacing_mm, target.origin_mm,
                  (target.row_direction, target.column_direction, target.normal), voxels)


def finding(box, source_volume=None, **changes):
    base = source_volume if source_volume is not None else volume()
    values = {"finding_id": "syn-1", "series_uid": base.series_uid,
              "frame_of_reference_uid": base.frame_of_reference_uid,
              "source_snapshot_id": volume_snapshot_id(base), "center_mm": box.center_mm, "size_mm": box.size_mm,
              "axes_lps": box.axes_lps, "source": "manual", "region": "R04"}
    return SpatialFinding(**{**values, **changes})


BOX = OrientedBox((0.0, 0.0, 0.0), (8.0, 6.0, 10.0), rotation((1, 2, 3), 25))
