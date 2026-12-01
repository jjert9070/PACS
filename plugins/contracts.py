"""Shared result contract between dental algorithms (B) and integration (C). DRAFT for #78/#81/#82.

Pure data and checks: no AI, storage, API or UI imports. Every coordinate is DICOM patient LPS in mm,
so nothing here multiplies by voxel spacing. The volume contract is Core's `mpr_volume.Volume`.
"""

from dataclasses import asdict, dataclass, fields
import hashlib
import re
from typing import Any, Literal

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume

SCHEMA_VERSION = 1
COORDINATE_SYSTEM = "DICOM_LPS_MM"
SOURCES = ("expert_label", "manual", "ai_prediction")
REGIONS = ("R01", "R02", "R03", "R04")
AXIS_TOLERANCE = 1e-4
INDEX_TOLERANCE = 1e-6
MAX_MM = 10_000.0      # far past any patient; keeps products finite
_UID = re.compile(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*))+")

Vector3 = tuple[float, float, float]
Axes3 = tuple[Vector3, Vector3, Vector3]


class ContractError(ValueError):
    """A rejected value. `code` is stable for the API; the message is for people."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def vector3(value: Any, name: str) -> Vector3:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ContractError("invalid_type", f"{name}은(는) 실수 3개여야 합니다.")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value):
        raise ContractError("invalid_type", f"{name}에 숫자가 아닌 값이 있습니다.")
    if not all(abs(v) <= MAX_MM for v in value):     # also False for NaN and infinity
        raise ContractError("invalid_value", f"{name}에 유한하지 않거나 범위를 벗어난 값이 있습니다.")
    x, y, z = (float(v) for v in value)
    return x, y, z


def _text(value: Any, name: str, limit: int = 128) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError("invalid_value", f"{name}은(는) 1~{limit}자 문자열이어야 합니다.")
    return value


def _uid(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) > 64 or not _UID.fullmatch(value):
        raise ContractError("invalid_value", f"{name}이(가) DICOM UID 형식이 아닙니다.")
    return value


@dataclass(frozen=True)
class OrientedBox:
    """size_mm[n] is the FULL edge length along axes_lps[n] (one unit vector per row)."""

    center_mm: Vector3
    size_mm: Vector3
    axes_lps: Axes3

    def __post_init__(self):
        object.__setattr__(self, "center_mm", vector3(self.center_mm, "center_mm"))
        size = vector3(self.size_mm, "size_mm")
        if min(size) <= 0:
            raise ContractError("invalid_value", "size_mm는 모두 양수여야 합니다.")
        object.__setattr__(self, "size_mm", size)
        if not isinstance(self.axes_lps, (list, tuple)) or len(self.axes_lps) != 3:
            raise ContractError("invalid_type", "axes_lps는 축 벡터 3개여야 합니다.")
        axes = tuple(vector3(axis, f"axes_lps[{n}]") for n, axis in enumerate(self.axes_lps))
        matrix = np.array(axes)
        if np.abs(matrix @ matrix.T - np.eye(3)).max() > AXIS_TOLERANCE:
            raise ContractError("invalid_axes", "axes_lps는 서로 직교하는 단위 벡터여야 합니다.")
        object.__setattr__(self, "axes_lps", axes)

    def corners(self) -> np.ndarray:
        """Eight corners, shape (8, 3), in LPS mm."""
        signs = np.array([[a, b, c] for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)])
        return np.array(self.center_mm) + (signs * np.array(self.size_mm) / 2) @ np.array(self.axes_lps)


@dataclass(frozen=True)
class SpatialFinding:
    """One located defect and where it came from. Expert labels are never presented as AI output."""

    finding_id: str
    series_uid: str
    frame_of_reference_uid: str
    source_snapshot_id: str
    center_mm: Vector3
    size_mm: Vector3
    axes_lps: Axes3
    source: str
    region: str | None = None
    model_version: str | None = None
    detector_score: float | None = None
    schema_version: int = SCHEMA_VERSION
    coordinate_system: str = COORDINATE_SYSTEM

    def __post_init__(self):
        if type(self.schema_version) is not int or self.schema_version != SCHEMA_VERSION:
            raise ContractError("unsupported_schema", f"지원하는 schema_version은 {SCHEMA_VERSION}입니다.")
        if self.coordinate_system != COORDINATE_SYSTEM:
            raise ContractError("unsupported_coordinates", f"좌표계는 {COORDINATE_SYSTEM}만 지원합니다.")
        _text(self.finding_id, "finding_id")
        _text(self.source_snapshot_id, "source_snapshot_id")
        _uid(self.series_uid, "series_uid")
        _uid(self.frame_of_reference_uid, "frame_of_reference_uid")
        box = OrientedBox(self.center_mm, self.size_mm, self.axes_lps)
        for name in ("center_mm", "size_mm", "axes_lps"):
            object.__setattr__(self, name, getattr(box, name))
        if self.source not in SOURCES:
            raise ContractError("invalid_source", f"source는 {', '.join(SOURCES)} 중 하나여야 합니다.")
        if self.region is not None and self.region not in REGIONS:
            raise ContractError("invalid_value", f"region은 {', '.join(REGIONS)} 또는 없음이어야 합니다.")
        if self.source == "ai_prediction":
            _text(self.model_version, "model_version")
            score = self.detector_score
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
                raise ContractError("invalid_value", "AI 예측에는 0~1의 detector_score가 필요합니다.")
            object.__setattr__(self, "detector_score", float(score))
        elif self.model_version is not None or self.detector_score is not None:
            raise ContractError("invalid_source", "AI 예측이 아니면 model_version과 detector_score는 비워야 합니다.")

    @property
    def box(self) -> OrientedBox:
        return OrientedBox(self.center_mm, self.size_mm, self.axes_lps)

    def to_dict(self) -> dict:
        """JSON-ready dict with lists instead of tuples."""
        data = asdict(self)
        data["center_mm"], data["size_mm"] = list(self.center_mm), list(self.size_mm)
        data["axes_lps"] = [list(axis) for axis in self.axes_lps]
        return data

    @classmethod
    def from_dict(cls, data: Any) -> "SpatialFinding":
        """Strict: every key must be present and no other key is accepted."""
        names = {f.name for f in fields(cls)}
        if not isinstance(data, dict) or set(data) != names:
            found = set(data) if isinstance(data, dict) else set()
            raise ContractError("invalid_fields", f"빠진 항목 {sorted(names - found)}, 모르는 항목 {len(found - names)}개")
        return cls(**data)


def volume_snapshot_id(volume: Volume) -> str:
    """Identify the exact sorted originals of a volume (source_ids are content hashes)."""
    text = "\n".join((volume.series_uid, volume.frame_of_reference_uid, *volume.source_ids))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def require_same_source(finding: SpatialFinding, volume: Volume) -> None:
    """Reject a finding that belongs to another series, coordinate frame or set of originals."""
    for name, expected in (("series_uid", volume.series_uid),
                           ("frame_of_reference_uid", volume.frame_of_reference_uid),
                           ("source_snapshot_id", volume_snapshot_id(volume))):
        if getattr(finding, name) != expected:
            raise ContractError("source_mismatch", f"현재 원본과 {name}이(가) 다릅니다.")


def placement(box: OrientedBox, volume: Volume) -> Literal["inside", "partial"]:
    """Where the box lies. Voxels extend half a voxel past their centres.

    Entirely outside is rejected. The outside test compares index-space bounding boxes, so a tilted box
    just past a corner can still be reported as "partial"; "inside" is exact.
    """
    points = np.column_stack((box.corners(), np.ones(8)))
    index = (points @ np.linalg.inv(volume.affine()).T)[:, :3]
    low, high = np.full(3, -0.5), np.array(volume.voxels.shape) - 0.5
    if (index.max(0) < low).any() or (index.min(0) > high).any():
        raise ContractError("outside_volume", "박스가 볼륨 밖에 있습니다.")
    inside = (index >= low - INDEX_TOLERANCE).all() and (index <= high + INDEX_TOLERANCE).all()
    return "inside" if inside else "partial"
