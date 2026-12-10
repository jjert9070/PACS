"""Reopen a review's original through the existing owner-scoped storage services."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import inspect
from pathlib import Path
import re
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from src.pacs.domains.dicom.dicom_input import DicomImport

from src.pacs.infra.firebase_client import Session
from src.pacs.infra.local_storage import LocalStorageError
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity, StudyPatientConflict, _identifier
from src.pacs.domains.study.patient_study_store import _collection_for
from src.pacs.domains.imaging.roi import COORDINATE_SYSTEM
from src.pacs.domains.study.study_image_store import StudyImageConflict
from src.pacs.shared.viewer_core import ViewerSource


class ReviewSourceError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


_FIELDS = {
    "schema", "owner_uid", "project_id", "patient_issuer", "patient_id",
    "study_id", "series_id", "object_id", "source_id", "file_format",
    "frame_index", "width", "height", "coordinate_space",
}


def _default_dicom_frame_reader() -> Callable[..., DicomImport] | None:
    try:
        import src.pacs.domains.dicom.dicom_input as dicom_input
    except ModuleNotFoundError:
        return None
    return getattr(dicom_input, "read_dicom_frame", None)


def _call_frame_reader(reader: Callable[..., DicomImport], name: str, raw_bytes: bytes,
                       frame_index: int) -> DicomImport:
    """Support both B's 3-arg read_dicom_frame(name, data, frame_index) and 2-arg test readers."""
    try:
        params = [
            p for p in inspect.signature(reader).parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        takes_name = len(params) >= 3
    except (TypeError, ValueError):
        takes_name = False
    if takes_name:
        return reader(name, raw_bytes, frame_index)
    return reader(raw_bytes, frame_index)


def _validate_ref(project_id: str, session: Session, source_ref: dict, *, allow_multiframe: bool = False) -> dict:
    _collection_for(project_id, session, "review_records")
    if not isinstance(source_ref, dict) or set(source_ref) != _FIELDS:
        raise ReviewSourceError("invalid_input", "원본 참조의 필수 필드와 형식을 확인하세요.")
    ref = deepcopy(source_ref)
    if (ref["schema"] != "pacs_source_ref_v1"
            or ref["coordinate_space"] != COORDINATE_SYSTEM
            or ref["file_format"] not in ("DICOM", "PNG", "JPEG")):
        raise ReviewSourceError("invalid_input", "지원하지 않는 원본 참조 형식입니다.")
    if ref["owner_uid"] != session.uid or ref["project_id"] != project_id:
        raise ReviewSourceError("source_mismatch", "인증 범위와 원본 참조가 다릅니다.")
    for key in ("patient_issuer", "patient_id", "study_id", "series_id", "object_id"):
        try:
            if _identifier(ref[key], "원본 식별자") != ref[key]:
                raise ValueError()
        except ValueError:
            raise ReviewSourceError("invalid_input", "원본 식별자 형식이 올바르지 않습니다.") from None
    if (not isinstance(ref["source_id"], str)
            or re.fullmatch(r"[0-9a-f]{64}", ref["source_id"]) is None
            or any(type(ref[key]) is not int or ref[key] <= 0 for key in ("width", "height"))):
        raise ReviewSourceError("invalid_input", "원본 해시와 픽셀 크기를 확인하세요.")
    frame = ref["frame_index"]
    if type(frame) is not int or frame < 0:
        raise ReviewSourceError("unsupported_frame", "프레임 인덱스는 0 이상의 정수여야 합니다.")
    if frame != 0 and (ref["file_format"] != "DICOM" or not allow_multiframe):
        raise ReviewSourceError("unsupported_frame", "현재는 첫 번째 단일 프레임만 지원합니다.")
    return ref


def open_review_source(
    project_id: str, session: Session, root: Path, source_ref: dict, *, frame_reader=None,
) -> tuple[ViewerSource, dict | None]:
    """Return checked original pixels and B's display provenance, without writes.

    project_id, session and root come from the application, never the draft.
    Firebase errors remain distinguishable from missing or invalid local files.
    """
    source, mapping, _ = open_review_context(project_id, session, root, source_ref, frame_reader=frame_reader)
    return source, mapping


def open_review_context(project_id, session, root, source_ref, *,
                        frame_reader: Callable[..., DicomImport] | None = None):
    reader = frame_reader if frame_reader is not None else _default_dicom_frame_reader()
    if reader is not None and not callable(reader):
        raise ReviewSourceError("invalid_input", "신뢰할 수 있는 다중 프레임 DICOM 디코더가 필요합니다.")
    ref = _validate_ref(project_id, session, source_ref, allow_multiframe=reader is not None)
    patient = PatientIdentity(ref["patient_issuer"], ref["patient_id"])
    mapping = None
    geometry = None
    try:
        if ref["file_format"] == "DICOM":
            if frame_reader is None:
                from src.pacs.domains.dicom.dicom_storage_flow import DicomOpenError, open_dicom_display

                try:
                    opened = open_dicom_display(
                        project_id, session, root, StudyIdentity(ref["study_id"], patient),
                        ref["series_id"], ref["object_id"],
                        frame_index=ref["frame_index"] if reader is not None else None,
                    )
                except DicomOpenError as error:
                    code = {"link_mismatch": "source_mismatch", "not_found": "original_unavailable",
                            "request_failed": "remote_failure"}.get(error.code, error.code)
                    raise ReviewSourceError(code, "DICOM 원본의 연결과 읽기를 확인하지 못했습니다.") from None
                source = opened.source
                mapping = opened.imported.provenance()
                geometry = getattr(opened.imported, "pixel_geometry", None)
                raw_fc = getattr(opened.imported, "frame_count", 1)
                if type(raw_fc) is not int or raw_fc < 1 or not 0 <= ref["frame_index"] < raw_fc:
                    raise ReviewSourceError("unsupported_frame", "요청한 프레임 인덱스가 DICOM 프레임 범위를 벗어났습니다.")
            else:
                if reader is None:
                    raise ReviewSourceError("invalid_input", "DICOM 프레임 해석 함수가 필요합니다.")
                from src.pacs.domains.dicom.dicom_instance_store import DicomInputError, DicomInstanceConflict, open_dicom_original
                import src.pacs.domains.dicom.dicom_input as dicom_input
                from src.pacs.infra.firebase_client import FirebaseRequestError

                decoder = getattr(dicom_input, "storage_metadata_multiframe", dicom_input.storage_metadata)
                try:
                    raw_bytes = open_dicom_original(
                        project_id, session, root, StudyIdentity(ref["study_id"], patient),
                        ref["series_id"], ref["object_id"], decoder,
                    )
                except DicomInstanceConflict:
                    raise ReviewSourceError("source_mismatch", "DICOM 원본의 환자와 검사, 시리즈 연결이 다릅니다.") from None
                except DicomInputError:
                    raise ReviewSourceError("invalid_input", "DICOM 원본의 저장 메타데이터를 확인하지 못했습니다.") from None
                except FirebaseRequestError as error:
                    code = {None: "remote_failure", 401: "session_expired", 403: "permission_denied",
                            404: "original_unavailable"}.get(error.status, "remote_failure")
                    raise ReviewSourceError(code, "DICOM 원본 정보를 조회하지 못했습니다.") from None
                try:
                    imported = _call_frame_reader(reader, ref["object_id"] + ".dcm", raw_bytes, ref["frame_index"])
                except dicom_input.DicomUnsupportedError as error:
                    raise ReviewSourceError("unsupported_frame", str(error)) from None
                except dicom_input.DicomReadError as error:
                    raise ReviewSourceError("invalid_input", str(error)) from None
                frame_count = getattr(imported, "frame_count", None)
                if type(frame_count) is not int or frame_count < 1 or not 0 <= ref["frame_index"] < frame_count:
                    raise ReviewSourceError("unsupported_frame", "요청한 프레임 인덱스가 DICOM 프레임 범위를 벗어났습니다.")
                source = ViewerSource(
                    imported.source_id, imported.file_name, "DICOM", imported.byte_count,
                    imported.display_image.copy(), original_bytes=imported.original_bytes,
                )
                mapping = imported.provenance()
                geometry = getattr(imported, "pixel_geometry", None)
        else:
            from src.pacs.domains.study.patient_storage_service import open_selected_original

            source = open_selected_original(
                project_id, session, root, patient, ref["study_id"],
                ref["series_id"], ref["object_id"],
            ).source
    except LocalStorageError:
        raise ReviewSourceError("original_unavailable", "보관한 원본을 확인하지 못했습니다.") from None
    except (StudyImageConflict, StudyPatientConflict):
        raise ReviewSourceError("source_mismatch", "원본의 환자와 검사 연결이 다릅니다.") from None
    if (source.source_id != ref["source_id"]
            or sha256(source.original_bytes).hexdigest() != ref["source_id"]
            or source.file_format != ref["file_format"]
            or source.image.size != (ref["width"], ref["height"])):
        raise ReviewSourceError("source_mismatch", "실제 원본의 해시, 형식 또는 크기가 참조와 다릅니다.")
    return source, mapping, geometry
