"""Model slice detections -> the prediction file the PACS adapter reads (#81 output, #82 input).

Input/output contract agreed for B and C:
- the model sees axial slices (k-1, k, k+1) of a block-averaged volume, uint8, preprocessing `PREPROCESSING`;
- it returns rows [k, row0, col0, row1, col1, score] in that reduced volume's index units;
- `write_predictions` merges them in LPS and binds the boxes to the exact originals the PACS opened.
"""

from dataclasses import replace
import json
from pathlib import Path
from typing import Sequence

import numpy as np

from ml_training.dental_data import SliceDetection, merge_slices
from mpr_volume import Volume
from plugins.contracts import ContractError, SpatialFinding, placement, volume_snapshot_id
from plugins.dental_measurement.detector import MAX_FINDINGS, MOCK_PREFIX, PREDICTION_SCHEMA

PREPROCESSING = "axial_mean2_p1_p99.9_u8_v1"


def to_u8(voxels: np.ndarray) -> np.ndarray:
    low, high = np.percentile(voxels[::2, ::2, ::2], (1, 99.9))
    return np.uint8(np.clip((voxels - low) / max(high - low, 1e-6), 0, 1) * 255 + 0.5)


def reduce_volume(volume: Volume, factor: int) -> Volume:
    """Block average with the origin moved to the first block's centre. Trailing odd voxels are dropped."""
    if factor == 1:
        return volume
    k, i, j = (n // factor for n in volume.voxels.shape)
    if min(k, i, j) < 2:
        raise ContractError("invalid_value", "축소 배율이 너무 큽니다.")
    voxels = volume.voxels[:k * factor, :i * factor, :j * factor].reshape(k, factor, i, factor, j, factor).mean((1, 3, 5))
    x, y, z = (float(v) for v in volume.affine()[:3] @ [*[(factor - 1) / 2] * 3, 1])
    dk, di, dj = volume.spacing_mm
    return replace(volume, voxels=voxels, spacing_mm=(dk * factor, di * factor, dj * factor), origin_mm=(x, y, z),
                   source_ids=volume.source_ids[:k * factor:factor])


def findings_from_rows(rows: Sequence[Sequence[float]], volume: Volume, factor: int, model_version: str,
                       min_score: float) -> list[SpatialFinding]:
    """Boxes of `volume` (what PACS opened) from rows measured on its reduced copy."""
    detections = [SliceDetection(int(r[0]), (float(r[1]), float(r[2]), float(r[3]), float(r[4])), float(r[5]))
                  for r in rows if r[5] >= min_score]
    snapshot = volume_snapshot_id(volume)
    found = []
    for item in merge_slices(detections, reduce_volume(volume, factor), model_version):
        bound = replace(item, source_snapshot_id=snapshot)
        placement(bound.box, volume)
        found.append(bound)
    return found


def write_predictions(folder: Path, volume: Volume, findings: Sequence[SpatialFinding], model_version: str) -> Path:
    if model_version.startswith(MOCK_PREFIX):
        raise ContractError("invalid_source", "모의 버전은 예측 파일로 쓸 수 없습니다.")
    snapshot = volume_snapshot_id(volume)
    if any(f.source_snapshot_id != snapshot or f.model_version != model_version for f in findings):
        raise ContractError("source_mismatch", "다른 원본이나 모델의 예측입니다.")
    kept = sorted(findings, key=lambda f: -(f.detector_score or 0))[:MAX_FINDINGS]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (snapshot.removeprefix("sha256:") + ".json")
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        "schema": PREDICTION_SCHEMA, "model_version": model_version, "preprocessing_version": PREPROCESSING,
        "source_snapshot_id": snapshot, "findings": [f.to_dict() for f in kept]}), encoding="utf-8")
    temporary.replace(path)
    return path
