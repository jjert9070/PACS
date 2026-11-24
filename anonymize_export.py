"""C-D09 (15.6): Owner-verified anonymized DICOM export with mandatory audit trail.

Re-verifies owner scope and original integrity, delegates de-identification to
B's trusted anonymizer function (injected or imported), verifies the output is
non-empty DICOM bytes marked de-identified, and logs target, timestamp, and
verification status to audit_log without recording raw bytes or PHI.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Callable

from audit_log import record_audit_event
from dicom_original_storage import read_dicom_original
from firebase_client import FirebaseRequestError, Session
from review_sources import ReviewSourceError, _validate_ref


@dataclass(frozen=True)
class AnonymizedExportResult:
    exported_bytes: bytes
    source_sha256: str
    exported_sha256: str
    deidentified_verified: bool
    audit_event_id: str
    exported_at: str


def export_anonymized_dicom(
    project_id: str,
    session: Session,
    root: Path,
    source_ref: dict,
    original_key: str,
    *,
    anonymizer: Callable[[bytes], tuple[bytes, dict]] | None = None,
    destination_label: str = "local_download",
) -> AnonymizedExportResult:
    """Re-verify owner authorization, run trusted B anonymizer, and record audit event."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    if not isinstance(destination_label, str) or not 1 <= len(destination_label.strip()) <= 64:
        raise ValueError("반출 대상 표시는 1~64자 문자열이어야 합니다.")

    try:
        ref = _validate_ref(project_id, session, source_ref)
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

    if anonymizer is None:
        try:
            from dicom_anonymizer import anonymize_dicom as anonymizer  # type: ignore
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

    result = anonymizer(raw_bytes)
    if (not isinstance(result, tuple) or len(result) != 2
            or not isinstance(result[0], bytes) or len(result[0]) < 132
            or result[0][128:132] != b"DICM"
            or not isinstance(result[1], dict)):
        record_audit_event(
            root, session, "anonymize_export", "dicom_instance", ref["object_id"], "failed",
            reason="invalid_anonymizer_output",
            details={"destination": destination_label.strip(), "deidentified_verified": False},
        )
        raise ValueError("비식별 결과가 유효한 DICOM 바이트와 검증 보고서가 아닙니다.")

    anon_bytes, report = result
    verified = bool(report.get("deidentified") is True)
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
            "removed_tags_count": int(report.get("removed_tags_count", 0)),
        },
    )
    return AnonymizedExportResult(
        exported_bytes=anon_bytes,
        source_sha256=actual_hash,
        exported_sha256=anon_hash,
        deidentified_verified=True,
        audit_event_id=event.event_id,
        exported_at=event.occurred_at,
    )
