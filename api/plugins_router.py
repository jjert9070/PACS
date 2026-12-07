"""Plugin endpoints (#82). Core keeps working with every plugin off; nothing in `plugins` is imported at start.

Each call re-reads the owner-verified originals through Core. Answers name the exact originals they belong
to, so the client can drop an answer that arrives after the series changed.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import secrets
import threading
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from api.config import ApiSettings
from plugins.finding_store import load_findings, save_findings, source_ref
from src.pacs.domains.dicom.dicom_instance_store import list_series_instances
from src.pacs.infra.firebase_client import Session
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity
from plugins.manager import PluginManager
from src.pacs.domains.imaging.vtk_handoff import MAX_SERIES_SLICES, load_series_volume_with_meta, slice_to_2d_fallback

MAX_CACHE_BYTES = 64_000_000
BUSY_WAIT_SEC = 10.0


class SourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    study_id: str = Field(min_length=1, max_length=128)
    series_uid: str = Field(min_length=1, max_length=64)
    issuer: str = Field(min_length=1, max_length=128)
    patient_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=64)


class AnalyzeRequest(SourceRequest):
    mode: Literal["expert_label", "manual", "ai"]
    label_json: str | None = Field(default=None, max_length=500_000)
    assume_mm: bool = False
    boxes: list[Any] | None = None


class GuideRequest(SourceRequest):
    index: int | None = None
    slab_mm: float = 10.0


class AutoCurveRequest(GuideRequest):
    num_points: int = Field(default=9, ge=5, le=21)


class ReconstructRequest(SourceRequest):
    curve: dict[str, Any]
    findings: list[Any] = Field(default_factory=list, max_length=64)
    window_center: float | None = None
    window_width: float | None = None


class LocateRequest(SourceRequest):
    artifact_id: str = Field(min_length=32, max_length=32)
    row: float
    col: float
    depth_mm: float | None = None


class FindingsLoadRequest(SourceRequest):
    pass


class FindingsSaveRequest(SourceRequest):
    source_snapshot_id: str = Field(min_length=1, max_length=128)
    findings: list[Any] = Field(max_length=64)
    arch: dict[str, Any] | None = None
    reason: str = Field(min_length=1, max_length=500)
    expected_version: str | None = None
    operation_id: str = Field(min_length=32, max_length=32)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _rgb_png(result: dict, center: float | None = None, width: float | None = None) -> str:
    return slice_to_2d_fallback(result, center=center, width=width)["png_b64"]


def build_router(cfg: ApiSettings, require_session: Callable[..., Session],
                 to_http: Callable[[Exception], HTTPException]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugins")
    manager = PluginManager(cfg.plugins)
    work = threading.BoundedSemaphore(1)        # one volume in memory at a time per process
    cache_lock = threading.Lock()
    cache: OrderedDict[str, tuple[tuple, str, Any, int]] = OrderedDict()
    shared_lock = threading.Lock()
    shared: dict[str, Any] = {}

    def ai_detector():
        """The detector for AI mode. A runtime detector is built once, so its limits and cache cover every request."""
        from plugins.dental_measurement.detector import DetectorUnavailable, build_detector

        runtime = None
        if cfg.dental_ai_mode == "runtime":
            with shared_lock:
                if "runtime" not in shared:
                    from plugins.dental_measurement.worker import WorkerSettings, build_runtime

                    if cfg.dental_model_dir is None or cfg.dental_worker_python is None:
                        raise DetectorUnavailable("detector_off", "AI 추론 환경이 설정되지 않았습니다.")
                    shared["runtime"] = build_runtime(WorkerSettings(
                        cfg.dental_model_dir, cfg.dental_worker_python, cfg.dental_runtime_factor,
                        cfg.dental_runtime_min_score, cfg.dental_runtime_timeout_s, cfg.dental_runtime_memory_mb))
                runtime = shared["runtime"]
        return build_detector(cfg.dental_ai_mode, cfg.dental_prediction_dir, runtime)

    def calibration():
        """The approved calibration file, read once. A missing or invalid file means no error ranges (not_computed)."""
        if cfg.dental_calibration_file is None:
            return None
        with shared_lock:
            if "calibration" not in shared:
                import json

                from plugins.contracts import ContractError
                from plugins.dental_measurement.calibration import read_calibration

                try:
                    data = json.loads(cfg.dental_calibration_file.read_text(encoding="utf-8"))
                    shared["calibration"] = read_calibration(data, allow_mock=cfg.dental_ai_mode == "mock")
                except (OSError, ValueError, ContractError):
                    shared["calibration"] = None
            return shared["calibration"]

    def describe_cards(volume, findings) -> list[dict]:
        from plugins.dental_measurement.plugin import describe
        from plugins.dental_measurement.runtime import PREPROCESSING_VERSION

        return describe(volume, findings, calibration(), PREPROCESSING_VERSION)

    @contextmanager
    def guarded(plugin: str | None):
        from plugins.contracts import ContractError

        if not (manager.enabled(plugin) if plugin else manager.any_enabled()):
            raise _error(404, "plugin_disabled", "이 기능은 꺼져 있습니다.")
        try:
            yield
        except ContractError as error:
            raise _error(409 if error.code == "source_mismatch" else 422, error.code, str(error)) from None
        except Exception as error:
            raise to_http(error) from None

    @contextmanager
    def one_at_a_time():
        if not work.acquire(timeout=BUSY_WAIT_SEC):
            raise _error(429, "busy", "다른 분석을 처리하고 있습니다. 잠시 후 다시 시도하세요.")
        try:
            yield
        finally:
            work.release()

    def open_volume(body: SourceRequest, session: Session, *, allow_reduced: bool = False):
        selected = StudyIdentity(body.study_id, PatientIdentity(body.issuer, body.patient_id))
        volume, _, z_meta = load_series_volume_with_meta(
            cfg.firebase_project_id, session, cfg.local_storage_dir, selected, body.series_uid,
            allow_reduced=allow_reduced)
        return volume, z_meta

    def describe_source(body: SourceRequest, volume, z_meta: dict) -> dict:
        from plugins.contracts import volume_snapshot_id

        affine = volume.affine()
        corner = [n - 1 for n in volume.voxels.shape]
        return {
            "request_id": body.request_id, "series_uid": volume.series_uid,
            "frame_of_reference_uid": volume.frame_of_reference_uid, "source_snapshot_id": volume_snapshot_id(volume),
            "shape": list(volume.voxels.shape), "spacing_mm": list(volume.spacing_mm),
            "center_lps": [float(affine[n, 3] + sum(affine[n, a] * corner[a] for a in range(3)) / 2)
                           for n in range(3)],
            **z_meta,
        }

    def reference(body: SourceRequest, session: Session, volume, snapshot: str) -> str:
        return source_ref(cfg.firebase_project_id, session, body.issuer, body.patient_id, body.study_id,
                          body.series_uid, volume.frame_of_reference_uid, snapshot)

    def listing(body: SourceRequest, session: Session) -> str:
        """Cheap fingerprint of the registered originals, to notice a series that changed after a build."""
        rows: list[str] = []
        token, seen = "", set()
        while True:
            page, token = list_series_instances(
                cfg.firebase_project_id, session, body.study_id, body.series_uid, page_token=token)
            rows += [f"{i.metadata.sop_uid} {i.original_key}" for i in page]
            if not token or token in seen or len(rows) > MAX_SERIES_SLICES:
                break
            seen.add(token)
        return hashlib.sha256("\n".join(sorted(rows)).encode("utf-8")).hexdigest()

    def owner_key(body: SourceRequest, session: Session) -> tuple:
        return session.uid, body.issuer, body.patient_id, body.study_id, body.series_uid

    def cards_for(volume, findings: list[dict]) -> list[dict]:
        if not manager.enabled("dental-measurement"):
            return []
        from plugins.contracts import SpatialFinding

        return describe_cards(volume, [SpatialFinding.from_dict(item) for item in findings])

    def checked_findings(volume, requested: list[Any], stored: list[dict], *, reduced: bool) -> list[dict]:
        from plugins.contracts import ContractError, SpatialFinding
        from plugins.dental_measurement.detector import DetectorUnavailable

        findings = [SpatialFinding.from_dict(item) for item in requested]
        predicted = [f for f in findings if f.source == "ai_prediction"]
        if predicted:       # a client cannot invent or edit a prediction; an edited box is "manual"
            known = [SpatialFinding.from_dict(item) for item in stored]
            if not reduced:
                try:
                    known.extend(ai_detector().detect(volume))
                except DetectorUnavailable:
                    pass
            if any(item not in known for item in predicted):
                raise ContractError("invalid_source", "서버의 AI 예측과 다른 결과는 AI 예측으로 저장할 수 없습니다.")
        return [f.to_dict() for f in findings]

    def checked_arch(volume, arch: dict | None) -> dict | None:
        from plugins.dental_panorama.plugin import read_spec

        if arch is None:
            return None
        return {k: v for k, v in read_spec(volume, arch).to_dict().items() if k != "method"}

    @router.get("")
    def list_plugins(session: Session = Depends(require_session)) -> dict:
        return {"plugins": [asdict(s) for s in manager.statuses()], "ai_mode": cfg.dental_ai_mode}

    @router.post("/source")
    def open_source(body: SourceRequest, session: Session = Depends(require_session)) -> dict:
        with guarded(None), one_at_a_time():
            volume, z_meta = open_volume(body, session, allow_reduced=manager.enabled("dental-panorama"))
            return describe_source(body, volume, z_meta)

    @router.post("/dental-measurement/analyze")
    def analyze(body: AnalyzeRequest, session: Session = Depends(require_session)) -> dict:
        with guarded("dental-measurement"), one_at_a_time():
            from plugins.contracts import ContractError
            from plugins.dental_measurement import plugin
            from plugins.dental_measurement.detector import DetectorUnavailable

            volume, z_meta = open_volume(body, session)
            answer = {"source": describe_source(body, volume, z_meta), "mode": body.mode,
                      "status": "ok", "fallback": None, "cards": []}
            if body.mode == "expert_label":
                if body.label_json is None:
                    raise ContractError("invalid_fields", "label_json이 필요합니다.")
                findings = plugin.expert_findings(volume, body.label_json, assume_mm=body.assume_mm)
            elif body.mode == "manual":
                findings = plugin.manual_findings(volume, body.boxes)
            else:
                try:
                    findings = ai_detector().detect(volume)
                except DetectorUnavailable as error:
                    return {**answer, "status": "unavailable",
                            "fallback": {"code": error.code, "message": str(error), "use": "manual"}}
            answer["cards"] = describe_cards(volume, findings)
            return answer

    @router.post("/dental-panorama/guide")
    def panorama_guide(body: GuideRequest, session: Session = Depends(require_session)) -> dict:
        with guarded("dental-panorama"), one_at_a_time():
            from plugins.dental_panorama import plugin

            volume, z_meta = open_volume(body, session, allow_reduced=True)
            index = volume.voxels.shape[0] // 2 if body.index is None else body.index
            result = plugin.guide(volume, index, body.slab_mm)
            png = _rgb_png(result)
            rows, columns = result["pixels"].shape
            return {"source": describe_source(body, volume, z_meta), "png_b64": png, "width": columns, "height": rows,
                    **{k: v for k, v in result.items() if k not in ("pixels", "derivation")}}

    @router.post("/dental-panorama/auto-curve")
    def panorama_auto_curve(body: AutoCurveRequest, session: Session = Depends(require_session)) -> dict:
        with guarded("dental-panorama"), one_at_a_time():
            from plugins.dental_panorama import auto_arch, plugin

            volume, z_meta = open_volume(body, session, allow_reduced=True)
            source = describe_source(body, volume, z_meta)
            index = volume.voxels.shape[0] // 2 if body.index is None else body.index
            try:
                extracted = plugin.auto_curve(volume, index, body.slab_mm, num_points=body.num_points)
            except auto_arch.AutoArchUnavailable as error:
                return {
                    "source": source,
                    "status": "unavailable",
                    "method": auto_arch.METHOD_VERSION,
                    "index": index,
                    "control_points": [],
                    "pixel_points": [],
                    "metrics": None,
                    "fallback": {"code": error.code, "message": str(error), "use": "manual"},
                }
            return {"source": source, "status": "ok", "fallback": None, **extracted}

    @router.post("/dental-panorama/reconstruct")
    def reconstruct(body: ReconstructRequest, session: Session = Depends(require_session)) -> dict:
        with guarded("dental-panorama"), one_at_a_time():
            from plugins.contracts import SpatialFinding, require_same_source
            from plugins.dental_panorama import plugin

            before = listing(body, session)
            volume, z_meta = open_volume(body, session, allow_reduced=True)
            findings = [SpatialFinding.from_dict(item) for item in body.findings]
            for item in findings:
                require_same_source(item, volume)
            panorama = plugin.reconstruct(volume, body.curve)
            png = _rgb_png({"pixels": panorama.pixels, "row_spacing_mm": panorama.spec.step_mm,
                            "column_spacing_mm": panorama.spec.step_mm, "derivation": {}},
                           body.window_center, body.window_width)
            artifact = secrets.token_hex(16)
            size = sum(a.nbytes for a in (panorama.pixels, panorama.mask, panorama.depth_map_mm,
                                          panorama.curve, panorama.outward))
            with cache_lock:
                cache[artifact] = (owner_key(body, session), before, panorama, size)
                while len(cache) > 1 and sum(entry[3] for entry in cache.values()) > MAX_CACHE_BYTES:
                    cache.popitem(last=False)
            rows, columns = panorama.pixels.shape
            return {"source": describe_source(body, volume, z_meta), "artifact_id": artifact,
                    "sampling_id": panorama.sampling_id, "spec": panorama.spec.to_dict(), "png_b64": png,
                    "width": columns, "height": rows, "valid_fraction": float(panorama.mask.mean()),
                    "sampled_thickness_mm": 2 * panorama.half_thickness_mm,
                    "overlay": plugin.overlay(panorama, findings)}

    @router.post("/dental-panorama/locate")
    def locate(body: LocateRequest, session: Session = Depends(require_session)) -> dict:
        with guarded("dental-panorama"):
            from plugins.dental_panorama import plugin

            with cache_lock:
                entry = cache.get(body.artifact_id)
                if entry is not None:
                    cache.move_to_end(body.artifact_id)
            if entry is None or entry[0] != owner_key(body, session):
                raise _error(404, "artifact_expired", "파노라마를 다시 만들어야 합니다.")
            if listing(body, session) != entry[1]:
                with cache_lock:
                    cache.pop(body.artifact_id, None)
                raise _error(409, "source_changed", "원본이 바뀌었습니다. 파노라마를 다시 만드세요.")
            return {"request_id": body.request_id, "artifact_id": body.artifact_id, "series_uid": body.series_uid,
                    "sampling_id": entry[2].sampling_id, **plugin.locate(entry[2], body.row, body.col, body.depth_mm)}

    @router.post("/findings/load")
    def findings_load(body: FindingsLoadRequest, session: Session = Depends(require_session)) -> dict:
        with guarded(None), one_at_a_time():
            volume, z_meta = open_volume(body, session, allow_reduced=manager.enabled("dental-panorama"))
            source = describe_source(body, volume, z_meta)
            stored = load_findings(cfg.firebase_project_id, session,
                                   reference(body, session, volume, source["source_snapshot_id"]))
            return {"source": source, **stored, "cards": cards_for(volume, stored["findings"])}

    @router.post("/findings/save")
    def findings_save(body: FindingsSaveRequest, session: Session = Depends(require_session)) -> dict:
        with guarded(None), one_at_a_time():
            from plugins.contracts import ContractError

            volume, z_meta = open_volume(body, session, allow_reduced=manager.enabled("dental-panorama"))
            source = describe_source(body, volume, z_meta)
            if body.source_snapshot_id != source["source_snapshot_id"]:
                raise ContractError("source_mismatch", "편집한 뒤 원본이 바뀌었습니다.")
            ref = reference(body, session, volume, body.source_snapshot_id)
            stored = load_findings(cfg.firebase_project_id, session, ref)
            # A plugin that is off must not change or lose what was saved while it was on.
            findings, arch = stored["findings"], stored["arch"]
            if manager.enabled("dental-measurement"):
                findings = checked_findings(volume, body.findings, stored["findings"],
                                            reduced="source_dimensions" in z_meta)
            if manager.enabled("dental-panorama"):
                arch = checked_arch(volume, body.arch)
            cards = cards_for(volume, findings)
            result = save_findings(
                cfg.firebase_project_id, session, ref, findings, arch, reason=body.reason,
                expected_version=body.expected_version, operation_id=body.operation_id)
            if result["status"] == "conflict":
                raise HTTPException(status_code=409, detail={
                    "code": result["code"], "current_version": result["current_version"]})
            return {"source": source, **result, "cards": cards}

    return router
