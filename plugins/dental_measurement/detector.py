"""Inference adapters (#82). No AI library is imported: a trained model runs elsewhere and leaves a JSON file.

A model_version starting with "mock-" is a stand-in for integration tests, never a model result. The file
reader refuses such versions, so a stand-in cannot enter through the path of real predictions.
"""

import json
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.contracts import ContractError, SpatialFinding, placement, require_same_source, volume_snapshot_id

PREDICTION_SCHEMA = "dental_predictions_v1"
MOCK_PREFIX = "mock-"
MAX_FILE_BYTES = 1_000_000
MAX_FINDINGS = 64
_KEYS = {"schema", "model_version", "preprocessing_version", "source_snapshot_id", "findings"}


class DetectorUnavailable(Exception):
    """No prediction for this original. Manual and expert-label measurement still work."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class DefectDetector(Protocol):
    def detect(self, volume: Volume) -> list[SpatialFinding]: ...


def is_mock(finding: SpatialFinding) -> bool:
    return (finding.model_version or "").startswith(MOCK_PREFIX)


class MockDetector:
    """One fixed box in the middle of the volume, for UI and API tests only."""

    def detect(self, volume: Volume) -> list[SpatialFinding]:
        snapshot = volume_snapshot_id(volume)
        affine = volume.affine()
        middle = (np.array(volume.voxels.shape) - 1) / 2
        x, y, z = (float(v) for v in affine[:3, :3] @ middle + affine[:3, 3])
        dk, di, dj = (float(0.25 * n * s) for n, s in zip(volume.voxels.shape, volume.spacing_mm))
        return [SpatialFinding(
            "mock-" + snapshot[-12:], volume.series_uid, volume.frame_of_reference_uid, snapshot,
            (x, y, z), (dj, di, dk), (volume.row_direction, volume.column_direction, volume.normal),
            "ai_prediction", None, MOCK_PREFIX + "v1", 0.5)]


class PrecomputedDetector:
    """Reads <snapshot hex>.json written by the separate training environment."""

    def __init__(self, directory: Path):
        self._directory = directory

    def detect(self, volume: Volume) -> list[SpatialFinding]:
        snapshot = volume_snapshot_id(volume)
        path = self._directory / (snapshot.removeprefix("sha256:") + ".json")
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
        except OSError:
            raise DetectorUnavailable("prediction_missing", "이 원본의 AI 예측 파일이 없습니다.") from None
        if len(raw) > MAX_FILE_BYTES:
            raise DetectorUnavailable("prediction_invalid", INVALID_MESSAGE)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            raise DetectorUnavailable("prediction_invalid", INVALID_MESSAGE) from None
        return read_predictions(data, volume)


INVALID_MESSAGE = "AI 예측이 형식이나 원본 검사를 통과하지 못했습니다."


def _parse(data: Any, volume: Volume, model_version: str | None, preprocessing: str | None) -> list[SpatialFinding]:
    if not isinstance(data, dict) or set(data) != _KEYS or data["schema"] != PREDICTION_SCHEMA:
        raise ValueError
    if data["source_snapshot_id"] != volume_snapshot_id(volume) or not isinstance(data["findings"], list):
        raise ValueError
    if not all(isinstance(data[k], str) and data[k] for k in ("model_version", "preprocessing_version")):
        raise ValueError
    if model_version is not None and data["model_version"] != model_version:
        raise ValueError
    if preprocessing is not None and data["preprocessing_version"] != preprocessing:
        raise ValueError
    if data["model_version"].startswith(MOCK_PREFIX) or len(data["findings"]) > MAX_FINDINGS:
        raise ValueError
    findings = [SpatialFinding.from_dict(item) for item in data["findings"]]
    for item in findings:
        if item.source != "ai_prediction" or item.model_version != data["model_version"] or is_mock(item):
            raise ContractError("invalid_source", "예측 출처가 다릅니다.")
        require_same_source(item, volume)
        placement(item.box, volume)
    if len({item.finding_id for item in findings}) != len(findings):
        raise ValueError
    return findings


def read_predictions(data: Any, volume: Volume, model_version: str | None = None,
                     preprocessing: str | None = None) -> list[SpatialFinding]:
    """Strict check of one dental_predictions_v1 envelope, shared by the file reader and the live worker.

    An empty findings list is a normal "nothing found". Anything else that fails is unavailable, never empty.
    """
    try:
        return _parse(data, volume, model_version, preprocessing)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):   # ContractError is a ValueError
        raise DetectorUnavailable("prediction_invalid", INVALID_MESSAGE) from None


def build_detector(mode: str, directory: Path | None, runtime: DefectDetector | None = None) -> DefectDetector:
    """`runtime` is the one RuntimeDetector the server keeps, so its limits and cache are shared by requests."""
    if mode == "mock":
        return MockDetector()
    if mode == "precomputed" and directory is not None:
        return PrecomputedDetector(directory)
    if mode == "runtime" and runtime is not None:
        return runtime
    raise DetectorUnavailable("detector_off", "AI 검출이 설정되지 않았습니다. 수동 또는 전문가 ROI를 사용하세요.")
