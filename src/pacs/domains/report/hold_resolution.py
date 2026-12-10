"""C-D08 (15.4): Conflicted/on-hold DICOM resolution with immutable before/after history.

A held DICOM case cannot be silently overwritten. Every approval or patient/study
reassignment requires a non-empty reason, preserves the exact before and after
linkage snapshots as an immutable record, and appends an audit event.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import uuid

from src.pacs.domains.audit.audit_log import record_audit_event
from src.pacs.infra.case_client import _request
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.shared.patient_study_identity import StudyIdentity
from src.pacs.domains.study.patient_study_store import _collection_for, _key


_UID = re.compile(r"(?:0|[1-9][0-9]*)(?:[.](?:0|[1-9][0-9]*))+")
_HEX32 = re.compile(r"[0-9a-f]{32}")
VALID_ACTIONS = frozenset({"approve", "reassign"})


@dataclass(frozen=True)
class HoldResolution:
    resolution_id: str
    hold_key: str
    sop_uid: str
    action: str
    reason: str
    before: dict
    after: dict
    actor_uid: str
    resolved_at: str
    audit_event_id: str


def _valid_uid(value: str) -> str:
    if not isinstance(value, str) or len(value) > 64 or not _UID.fullmatch(value):
        raise ValueError("유효한 DICOM SOP Instance UID가 필요합니다.")
    return value


def _snapshot(study: StudyIdentity, linkage_status: str, original_key: str) -> dict:
    if not isinstance(study, StudyIdentity):
        raise ValueError("환자와 검사 식별 정보(StudyIdentity)가 필요합니다.")
    if linkage_status not in {"unconfirmed", "confirmed", "conflict", "on_hold"}:
        raise ValueError("유효한 연결 상태가 아닙니다.")
    if not isinstance(original_key, str) or not re.fullmatch(r"[0-9a-f]{64}[.]dcm", original_key):
        raise ValueError("DICOM 원본 키 형식이 올바르지 않습니다.")
    return {
        "issuer": study.patient.issuer,
        "patient_id": study.patient.patient_id,
        "study_id": study.study_id,
        "linkage_status": linkage_status,
        "original_key": original_key,
    }


@contextmanager
def _db(root: Path):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "hold_resolutions.sqlite3")
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hold_resolutions (
                    resolution_id TEXT PRIMARY KEY,
                    owner_uid TEXT NOT NULL,
                    hold_key TEXT NOT NULL,
                    sop_uid TEXT NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    before_json TEXT NOT NULL,
                    after_json TEXT NOT NULL,
                    actor_uid TEXT NOT NULL,
                    resolved_at TEXT NOT NULL,
                    audit_event_id TEXT NOT NULL
                )
                """
            )
            yield conn
    finally:
        conn.close()


def resolve_held_dicom(
    root: Path,
    session: Session,
    sop_uid: str,
    action: str,
    reason: str,
    before_study: StudyIdentity,
    before_original_key: str,
    *,
    before_status: str = "on_hold",
    after_study: StudyIdentity | None = None,
    after_original_key: str | None = None,
    resolution_id: str | None = None,
    project_id: str | None = None,
    mirror_remote: bool = False,
) -> HoldResolution:
    """Approve or reassign a conflicted/on-hold DICOM with immutable before/after audit history."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    sop_uid = _valid_uid(sop_uid)
    if action not in VALID_ACTIONS:
        raise ValueError("보류 처리 방식은 'approve' 또는 'reassign'이어야 합니다.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        raise ValueError("보류 승인 또는 정정 사유를 1~500자로 명시하세요.")
    if before_status not in {"conflict", "on_hold"}:
        raise ValueError("충돌(conflict) 또는 보류(on_hold) 상태의 건만 정정할 수 있습니다.")

    before = _snapshot(before_study, before_status, before_original_key)
    target_study = before_study if action == "approve" else after_study
    target_key = before_original_key if after_original_key is None else after_original_key
    if target_study is None:
        raise ValueError("연결 정정(reassign)에는 변경할 환자/검사 정보(after_study)가 필요합니다.")
    if action == "reassign":
        if target_study == before_study and target_key == before_original_key:
            raise ValueError("연결 정정 전후가 동일합니다. 변경 대상이 없다면 approve를 사용하세요.")
    after = _snapshot(target_study, "confirmed", target_key)

    rid = uuid.uuid4().hex if resolution_id is None else resolution_id
    if not isinstance(rid, str) or not _HEX32.fullmatch(rid):
        raise ValueError("정정 이력 ID는 32자리 16진수여야 합니다.")
    hold_key = _key(sop_uid)
    before_json = json.dumps(before, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    after_json = json.dumps(after, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    resolved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    with _db(root) as conn:
        existing = conn.execute(
            "SELECT owner_uid, hold_key, sop_uid, action, reason, before_json, after_json, actor_uid, resolved_at, audit_event_id "
            "FROM hold_resolutions WHERE resolution_id = ?",
            (rid,),
        ).fetchone()
        if existing is not None:
            if (existing[0], existing[1], existing[2], existing[3], existing[4], existing[5], existing[6]) != (
                session.uid, hold_key, sop_uid, action, reason.strip(), before_json, after_json,
            ):
                raise ValueError("같은 정정 ID에 다른 이력을 덮어쓸 수 없습니다.")
            return HoldResolution(
                resolution_id=rid, hold_key=hold_key, sop_uid=sop_uid, action=action,
                reason=existing[4], before=before, after=after, actor_uid=existing[7],
                resolved_at=existing[8], audit_event_id=existing[9],
            )

        audit = record_audit_event(
            root, session, "hold_resolve", "dicom_hold", sop_uid, "success",
            reason=reason.strip()[:256],
            details={
                "resolution_id": rid,
                "action": action,
                "before_study_id": before["study_id"],
                "after_study_id": after["study_id"],
                "before_status": before["linkage_status"],
                "after_status": after["linkage_status"],
            },
        )
        conn.execute(
            "INSERT INTO hold_resolutions "
            "(resolution_id, owner_uid, hold_key, sop_uid, action, reason, before_json, after_json, actor_uid, resolved_at, audit_event_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, session.uid, hold_key, sop_uid, action, reason.strip(),
             before_json, after_json, session.uid, resolved_at, audit.event_id),
        )

    if mirror_remote:
        if not project_id:
            raise ValueError("원격 이력 저장에는 project_id가 필요합니다.")
        collection = _collection_for(project_id, session, "hold_resolutions")
        values = {
            "owner_uid": session.uid,
            "resolution_id": rid,
            "hold_key": hold_key,
            "sop_uid": sop_uid,
            "action": action,
            "reason": reason.strip(),
            "before_json": before_json,
            "after_json": after_json,
            "actor_uid": session.uid,
        }
        fields = {k: {"stringValue": v} for k, v in values.items()}
        database = collection.split("/documents/")[0]
        _request(
            database + "/documents:commit",
            session,
            {"writes": [{
                "update": {"name": collection + "/" + rid, "fields": fields},
                "currentDocument": {"exists": False},
                "updateTransforms": [{"fieldPath": "saved_at", "setToServerValue": "REQUEST_TIME"}],
            }]},
        )

    return HoldResolution(
        resolution_id=rid, hold_key=hold_key, sop_uid=sop_uid, action=action,
        reason=reason.strip(), before=before, after=after, actor_uid=session.uid,
        resolved_at=resolved_at, audit_event_id=audit.event_id,
    )


def list_hold_resolutions(
    root: Path,
    session: Session,
    *,
    sop_uid: str | None = None,
    limit: int = 100,
) -> list[HoldResolution]:
    """List immutable hold resolution history for the signed-in owner."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("조회 한도는 1~500 사이의 정수여야 합니다.")
    clauses = ["owner_uid = ?"]
    params: list[object] = [session.uid]
    if sop_uid is not None:
        clauses.append("sop_uid = ?")
        params.append(_valid_uid(sop_uid))
    params.append(limit)
    with _db(root) as conn:
        rows = conn.execute(
            "SELECT resolution_id, hold_key, sop_uid, action, reason, before_json, after_json, "
            "actor_uid, resolved_at, audit_event_id "
            f"FROM hold_resolutions WHERE {' AND '.join(clauses)} "
            "ORDER BY resolved_at DESC, resolution_id ASC LIMIT ?",
            params,
        ).fetchall()
    return [
        HoldResolution(
            resolution_id=r[0], hold_key=r[1], sop_uid=r[2], action=r[3],
            reason=r[4], before=json.loads(r[5]), after=json.loads(r[6]),
            actor_uid=r[7], resolved_at=r[8], audit_event_id=r[9],
        )
        for r in rows
    ]
