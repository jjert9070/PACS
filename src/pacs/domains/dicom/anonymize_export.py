"""C-D09 (15.6): Owner-verified anonymized DICOM export with mandatory audit trail.

Re-verifies owner scope and original integrity, delegates de-identification to
B's trusted anonymizer function (injected or imported), verifies the output is
non-empty DICOM bytes marked de-identified, and logs target, timestamp, and
verification status to audit_log without recording raw bytes or PHI.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import inspect
from pathlib import Path
import secrets
from typing import Any, Callable

from src.pacs.domains.audit.audit_log import record_audit_event
from src.pacs.infra.dicom_original_storage import read_dicom_original
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.domains.review.review_sources import ReviewSourceError, _validate_ref


@dataclass(frozen=True)
class AnonymizedExportResult:
    exported_bytes: bytes
    source_sha256: str
    exported_sha256: str
    deidentified_verified: bool
    audit_event_id: str
    exported_at: str
    requires_visual_review: bool = False
    burned_in_annotation: str = "not_recorded"
    removed_tags_count: int = 0
    pseudonym: str = ""
    deidentification_method: str = ""


def _default_pseudonym(session: Session, ref: dict) -> str:
    digest = sha256(f"{session.uid}:{ref['patient_issuer']}:{ref['patient_id']}".encode("utf-8")).hexdigest()
    return f"DEID-{digest[:12]}"


def export_anonymized_dicom(
    project_id: str,
    session: Session,
    root: Path,
    source_ref: dict,
    original_key: str,
    *,
    anonymizer: Callable[..., Any] | None = None,
    destination_label: str = "local_download",
    pseudonym: str | None = None,
    salt: bytes | None = None,
    issuer: str = "PACS-EDU-DEID",
) -> AnonymizedExportResult:
    """Re-verify owner authorization, run trusted B anonymizer, and record audit event."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    if not isinstance(destination_label, str) or not 1 <= len(destination_label.strip()) <= 64:
        raise ValueError("반출 대상 표시는 1~64자 문자열이어야 합니다.")

    try:
        ref = _validate_ref(project_id, session, source_ref, allow_multiframe=True)
    except ReviewSourceError as error:
        if error.code == "source_mismatch":
            record_audit_event(
                root, session, "access_denied", "anonymize_export",
                str(source_ref.get("object_id", "unknown"))[:128] if isinstance(source_ref, dict) else "unknown",
                "denied", reason="export_owner_or_project_mismatch",
            )
        raise

    if ref["file_format"] != "DICOM":
        raise ValueError("비식별 반출은 DICOM 원본만 지원합니다.")

    use_b_module = False
    if anonymizer is None:
        try:
            from src.pacs.domains.dicom.dicom_anonymize import anonymize_dicom as b_anonymize_dicom
            anonymizer = b_anonymize_dicom
            use_b_module = True
        except ModuleNotFoundError:
            record_audit_event(
                root, session, "anonymize_export", "dicom_instance", ref["object_id"], "failed",
                reason="anonymizer_unavailable",
                details={"destination": destination_label.strip(), "deidentified_verified": False},
            )
            raise ValueError("B 비식별 모듈 연결 후 반출할 수 있습니다.") from None

    if not callable(anonymizer):
        raise ValueError("신뢰할 수 있는 B 비식별 함수가 필요합니다.")

    raw_bytes = read_dicom_original(root, session.uid, original_key)
    actual_hash = sha256(raw_bytes).hexdigest()
    if actual_hash != ref["source_id"]:
        record_audit_event(
            root, session, "access_denied", "dicom_instance", ref["object_id"], "denied",
            reason="source_hash_mismatch_before_export",
        )
        raise ReviewSourceError("source_mismatch", "원본 DICOM 해시가 참조와 일치하지 않습니다.")

    effective_pseudonym = pseudonym if pseudonym is not None else _default_pseudonym(session, ref)
    effective_salt = salt if salt is not None else secrets.token_bytes(32)
    try:
        params = inspect.signature(anonymizer).parameters
        accepts_b_kwargs = "pseudonym" in params and "salt" in params
    except (TypeError, ValueError):
        accepts_b_kwargs = use_b_module
    try:
        if accepts_b_kwargs:
            result = anonymizer(
                raw_bytes,
                pseudonym=effective_pseudonym,
                salt=effective_salt,
                issuer=issuer,
                name=ref["object_id"] + ".dcm",
            )
        else:
            result = anonymizer(raw_bytes)
    except Exception as error:
        reason = "burned_in_annotation_rejected" if "BurnedInAnnotation" in str(error) else "anonymizer_rejected"
        record_audit_event(
            root, session, "anonymize_export", "dicom_instance", ref["object_id"], "failed",
            reason=reason,
            details={"destination": destination_label.strip(), "deidentified_verified": False},
        )
        raise

    result_data = getattr(result, "data", None)
    result_report = getattr(result, "report", None)
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], bytes) and isinstance(result[1], dict):
        anon_bytes, report = result
        verified = bool(report.get("deidentified") is True)
        requires_visual_review = bool(report.get("requires_visual_review", False))
        burned_in = str(report.get("burned_in_annotation", "not_recorded"))
        raw_removed = report.get("removed_tags_count", report.get("removed_count", 0))
        removed_count = raw_removed if type(raw_removed) is int and raw_removed >= 0 else 0
        method = str(report.get("method", ""))
    elif isinstance(result_data, bytes) and isinstance(result_report, dict):
        anon_bytes, report = result_data, result_report
        anon_hash_check = sha256(anon_bytes).hexdigest()
        added = report.get("added", [])
        verified = (
            report.get("source_id") == actual_hash
            and report.get("output_id") == anon_hash_check
            and report.get("pixel_data_unchanged") is True
            and isinstance(added, list)
            and "PatientIdentityRemoved" in added
        )
        requires_visual_review = bool(report.get("requires_visual_review", True))
        burned_in = str(report.get("burned_in_annotation", "not_recorded"))
        raw_removed = report.get("removed_count", 0)
        removed_count = raw_removed if type(raw_removed) is int and raw_removed >= 0 else 0
        method = str(report.get("method", ""))
    else:
        record_audit_event(
            root, session, "anonymize_export", "dicom_instance", ref["object_id"], "failed",
            reason="invalid_anonymizer_output",
            details={"destination": destination_label.strip(), "deidentified_verified": False},
        )
        raise ValueError("비식별 결과가 유효한 DICOM 바이트와 검증 보고서가 아닙니다.")

    if len(anon_bytes) < 132 or anon_bytes[128:132] != b"DICM":
        record_audit_event(
            root, session, "anonymize_export", "dicom_instance", ref["object_id"], "failed",
            reason="invalid_anonymizer_output",
            details={"destination": destination_label.strip(), "deidentified_verified": False},
        )
        raise ValueError("비식별 결과가 유효한 DICOM 바이트와 검증 보고서가 아닙니다.")

    if not verified or anon_bytes == raw_bytes:
        record_audit_event(
            root, session, "anonymize_export", "dicom_instance", ref["object_id"], "failed",
            reason="deidentification_not_verified",
            details={"destination": destination_label.strip(), "deidentified_verified": False},
        )
        raise ValueError("비식별 처리 완료 확인(deidentified=True 및 식별자 제거)이 검증되지 않았습니다.")

    anon_hash = sha256(anon_bytes).hexdigest()
    event = record_audit_event(
        root, session, "anonymize_export", "dicom_instance", ref["object_id"], "success",
        reason="anonymized_dicom_exported",
        details={
            "study_id": ref["study_id"],
            "source_sha256": actual_hash,
            "exported_sha256": anon_hash,
            "destination": destination_label.strip(),
            "deidentified_verified": True,
            "requires_visual_review": requires_visual_review,
            "burned_in_annotation": burned_in,
            "removed_tags_count": removed_count,
            "deidentification_method": method,
        },
    )
    return AnonymizedExportResult(
        exported_bytes=anon_bytes,
        source_sha256=actual_hash,
        exported_sha256=anon_hash,
        deidentified_verified=True,
        audit_event_id=event.event_id,
        exported_at=event.occurred_at,
        requires_visual_review=requires_visual_review,
        burned_in_annotation=burned_in,
        removed_tags_count=removed_count,
        pseudonym=effective_pseudonym if accepts_b_kwargs else "",
        deidentification_method=method,
    )
