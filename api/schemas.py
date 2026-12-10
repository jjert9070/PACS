"""Pydantic v2 request and response schemas for the commercial PACS REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class PatientCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str = Field(min_length=1, max_length=128)
    patient_id: str = Field(min_length=1, max_length=128)


class StudyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    study_id: str = Field(min_length=1, max_length=128)
    issuer: str = Field(min_length=1, max_length=128)
    patient_id: str = Field(min_length=1, max_length=128)


class SeriesCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    series_id: str = Field(min_length=1, max_length=128)
    modality: str = Field(default="", max_length=32)
    body_region: str = Field(default="", max_length=64)


class ReviewSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: dict[str, Any]
    expected_version: str | None = None
    operation_id: str = Field(min_length=32, max_length=32)


class ReviewLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    revision: int | None = Field(default=None, ge=1)


class ReportSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: dict[str, Any]
    expected_version: str | None = None
    operation_id: str = Field(min_length=32, max_length=32)


class ReportLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    revision: int | None = Field(default=None, ge=1)


class ReportListRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    page_token: str = Field(default="", max_length=4096)


class MeasureEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    geometry: dict[str, Any]


class LineProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    geometry: dict[str, Any]


class RoiEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    roi: list[int] | None = None
    algorithm_id: str | None = None
    algorithm_version: str | None = None
    parameters: dict[str, Any] | None = None



class VolumePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sop_uid: str = Field(min_length=1, max_length=64)
    frame: int = Field(ge=0)
    pixel: tuple[int, int] | None = None


class VtkBundleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str = Field(min_length=1, max_length=128)
    patient_id: str = Field(min_length=1, max_length=128)
    threshold: float | None = None
    dtype: Literal["float32", "int16"] = "float32"
    include_scalars: bool = True
    stream: bool = False
    allow_reduced: bool = False
    gzip_stream: bool = False
    original_resolution: bool = False
    preview: VolumePreviewRequest | None = None


class MprFallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str = Field(min_length=1, max_length=128)
    patient_id: str = Field(min_length=1, max_length=128)
    mode: Literal["orthogonal", "mip", "oblique"] = "orthogonal"
    allow_reduced: bool = False
    plane: Literal["axial", "coronal", "sagittal"] = "axial"
    index: int = Field(default=0, ge=0)
    center_mm: list[float] | None = None
    normal: list[float] | None = None
    up: list[float] | None = None
    size: list[int] | None = None
    step_mm: float | None = None
    window_center: float | None = None
    window_width: float | None = None
    inverted: bool = False


class AnonymizeExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    original_key: str = Field(min_length=68, max_length=68)
    destination_label: str = Field(default="api_download", min_length=1, max_length=64)
    pseudonym: str | None = Field(default=None, min_length=1, max_length=64)
    salt_hex: str | None = Field(default=None, min_length=32, max_length=256)
    issuer: str = Field(default="PACS-EDU-DEID", min_length=1, max_length=64)


class HoldResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sop_uid: str = Field(min_length=1, max_length=64)
    action: Literal["approve", "reassign"]
    reason: str = Field(min_length=1, max_length=1000)
    before_study_id: str = Field(min_length=1, max_length=128)
    before_issuer: str = Field(min_length=1, max_length=128)
    before_patient_id: str = Field(min_length=1, max_length=128)
    original_key: str = Field(min_length=68, max_length=68)
    before_status: Literal["on_hold", "held", "conflict"] = "on_hold"
    after_study_id: str | None = None
    after_issuer: str | None = None
    after_patient_id: str | None = None
    resolution_id: str | None = None


class HoldRetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sop_uid: str = Field(min_length=1, max_length=64)


class RoleChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor_role: Literal["viewer", "reviewer", "admin"] | None = None
    target_uid: str = Field(min_length=1, max_length=128)
    new_role: Literal["viewer", "reviewer", "admin"]
    reason: str = Field(min_length=1, max_length=256)


class OverlayLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]


class OverlaySaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    drawings: list[dict[str, Any]] = Field(default_factory=list)
    key_image: bool = False
    expected_version: str | None = None
    operation_id: str | None = Field(default=None, min_length=32, max_length=32)


class ViewerOverlaySaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
    drawings: list[dict[str, Any]] = Field(default_factory=list)
    key_image: bool = False


class ViewerOverlayLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ref: dict[str, Any]
