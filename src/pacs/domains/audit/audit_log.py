"""C-D05 (UC12, 16.2): Structured audit logging and role assignment controls.

Every audit record captures actor, action, target, timestamp, outcome, and
reason while actively redacting and rejecting forbidden secrets (passwords,
tokens, raw pixel buffers, and full patient text). Supports local append-only
SQLite persistence and Firestore append-only mirroring, filtered queries by
actor/target/date range, and admin role management with self-escalation blocked.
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

from src.pacs.infra.case_client import _request
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.domains.study.patient_study_store import _collection_for


AUDIT_ACTIONS = frozenset({
    "view", "register", "conflict", "edit", "report_save",
    "report_export", "anonymize_export", "hold_resolve", "access_denied", "role_change",
})
AUDIT_OUTCOMES = frozenset({"success", "denied", "conflict", "failed"})
VALID_ROLES = frozenset({"viewer", "reviewer", "admin"})
_HEX32 = re.compile(r"[0-9a-f]{32}")
_FORBIDDEN_KEYS = frozenset({
    "password", "passwd", "secret", "id_token", "refresh_token", "access_token",
    "token", "authorization", "api_key", "pixel_data", "original_bytes", "pixels",
    "patient_name", "patient_birth_date", "patient_address", "patient_phone",
})
_SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
)


class AuditPermissionError(PermissionError):
    """Raised when a non-admin or self-escalating caller attempts a restricted action."""


@dataclass(frozen=True)
class AuditEvent:
    event_id: str
    owner_uid: str
    actor_uid: str
    action: str
    target_type: str
    target_id: str
    outcome: str
    reason: str
    occurred_at: str
    details: dict


def _utc_iso(value: str | None = None) -> str:
    if value is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(value, str) or not value or len(value) > 64:
        raise ValueError("발생 시각은 ISO-8601 문자열이어야 합니다.")
    # Validate parseability
    datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


def _check_safe_details(obj, depth: int = 0) -> None:
    if depth > 6:
        raise ValueError("감사 로그 세부 정보 중첩 깊이가 너무 큽니다.")
    if isinstance(obj, (bytes, bytearray, memoryview)):
        raise ValueError("감사 로그에는 원본 바이트나 픽셀 데이터를 기록할 수 없습니다.")
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                raise ValueError("감사 로그 세부 키는 문자열이어야 합니다.")
            lowered = key.strip().lower()
            if lowered in _FORBIDDEN_KEYS or "token" in lowered or "password" in lowered or "secret" in lowered:
                raise ValueError(f"민감 정보 키({key})는 감사 로그에 기록할 수 없습니다.")
            _check_safe_details(value, depth + 1)
    elif isinstance(obj, list):
        if len(obj) > 200:
            raise ValueError("감사 로그에는 대용량 배열(픽셀 등)을 기록할 수 없습니다.")
        for item in obj:
            _check_safe_details(item, depth + 1)
    elif isinstance(obj, str):
        if len(obj) > 1000:
            raise ValueError("감사 로그 문자열 필드가 허용 길이를 초과했습니다.")
        if any(pattern.search(obj) for pattern in _SECRET_PATTERNS):
            raise ValueError("토큰이나 인증 헤더 형태의 민감 문자열은 기록할 수 없습니다.")


def _validate_event(
    owner_uid: str, actor_uid: str, action: str, target_type: str, target_id: str,
    outcome: str, reason: str = "", details: dict | None = None,
    event_id: str | None = None, occurred_at: str | None = None,
) -> tuple[AuditEvent, str]:
    if not isinstance(owner_uid, str) or not owner_uid or len(owner_uid) > 128:
        raise ValueError("소유자 UID가 필요합니다.")
    if not isinstance(actor_uid, str) or not actor_uid or len(actor_uid) > 128:
        raise ValueError("행위자 UID가 필요합니다.")
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"지원하지 않는 감사 사건 유형입니다: {action}")
    if outcome not in AUDIT_OUTCOMES:
        raise ValueError(f"지원하지 않는 감사 결과 유형입니다: {outcome}")
    if not isinstance(target_type, str) or not 1 <= len(target_type) <= 64:
        raise ValueError("대상 유형은 1~64자 문자열이어야 합니다.")
    if not isinstance(target_id, str) or not 1 <= len(target_id) <= 128:
        raise ValueError("대상 식별자는 1~128자 문자열이어야 합니다.")
    if not isinstance(reason, str) or len(reason) > 256:
        raise ValueError("사유는 256자 이하 문자열이어야 합니다.")
    if any(pattern.search(reason) for pattern in _SECRET_PATTERNS):
        raise ValueError("감사 사유에 토큰 문자열을 포함할 수 없습니다.")

    eid = uuid.uuid4().hex if event_id is None else event_id
    if not isinstance(eid, str) or not _HEX32.fullmatch(eid):
        raise ValueError("감사 사건 ID는 32자리 16진수여야 합니다.")
    timestamp = _utc_iso(occurred_at)
    safe_details = {} if details is None else details
    if not isinstance(safe_details, dict):
        raise ValueError("감사 세부 정보는 dict여야 합니다.")
    _check_safe_details(safe_details)
    details_json = json.dumps(safe_details, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(details_json.encode("utf-8")) > 8192:
        raise ValueError("감사 세부 정보는 8,192바이트 이하여야 합니다.")
    event = AuditEvent(
        event_id=eid, owner_uid=owner_uid, actor_uid=actor_uid, action=action,
        target_type=target_type, target_id=target_id, outcome=outcome,
        reason=reason, occurred_at=timestamp, details=json.loads(details_json),
    )
    return event, details_json


@contextmanager
def _db(root: Path):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "audit_log.sqlite3")
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    owner_uid TEXT NOT NULL,
                    actor_uid TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_type TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    details_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS role_assignments (
                    owner_uid TEXT NOT NULL,
                    target_uid TEXT NOT NULL,
                    role TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (owner_uid, target_uid)
                )
                """
            )
            yield conn
    finally:
        conn.close()


def record_audit_event(
    root: Path,
    session: Session,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str,
    reason: str = "",
    details: dict | None = None,
    *,
    event_id: str | None = None,
    occurred_at: str | None = None,
    project_id: str | None = None,
    mirror_remote: bool = False,
) -> AuditEvent:
    """Append an immutable audit event locally and optionally mirror to Firestore."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    event, details_json = _validate_event(
        session.uid, session.uid, action, target_type, target_id, outcome,
        reason=reason, details=details, event_id=event_id, occurred_at=occurred_at,
    )
    with _db(root) as conn:
        existing = conn.execute(
            "SELECT owner_uid, actor_uid, action, target_type, target_id, outcome, reason, occurred_at, details_json "
            "FROM audit_events WHERE event_id = ?",
            (event.event_id,),
        ).fetchone()
        row = (
            event.owner_uid, event.actor_uid, event.action, event.target_type,
            event.target_id, event.outcome, event.reason, event.occurred_at, details_json,
        )
        if existing is not None:
            if existing != row:
                raise ValueError("같은 감사 사건 ID에 다른 내용을 덮어쓸 수 없습니다.")
            return event
        conn.execute(
            "INSERT INTO audit_events "
            "(event_id, owner_uid, actor_uid, action, target_type, target_id, outcome, reason, occurred_at, details_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (event.event_id, *row),
        )
    if mirror_remote:
        if not project_id:
            raise ValueError("원격 감사 로그 기록에는 project_id가 필요합니다.")
        collection = _collection_for(project_id, session, "audit_logs")
        values = {
            "owner_uid": event.owner_uid,
            "event_id": event.event_id,
            "actor_uid": event.actor_uid,
            "action": event.action,
            "target_type": event.target_type,
            "target_id": event.target_id,
            "outcome": event.outcome,
            "reason": event.reason,
            "occurred_at": event.occurred_at,
            "details_json": details_json,
        }
        fields = {k: {"stringValue": v} for k, v in values.items()}
        database = collection.split("/documents/")[0]
        _request(
            database + "/documents:commit",
            session,
            {"writes": [{
                "update": {"name": collection + "/" + event.event_id, "fields": fields},
                "currentDocument": {"exists": False},
                "updateTransforms": [{"fieldPath": "saved_at", "setToServerValue": "REQUEST_TIME"}],
            }]},
        )
    return event


def query_audit_events(
    root: Path,
    session: Session,
    *,
    actor_uid: str | None = None,
    target_id: str | None = None,
    action: str | None = None,
    start_at: str | None = None,
    end_at: str | None = None,
    limit: int = 100,
) -> list[AuditEvent]:
    """Query owner-scoped audit events by actor, target, action, and ISO-8601 time window."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("조회 한도는 1~500 사이의 정수여야 합니다.")
    clauses = ["owner_uid = ?"]
    params: list[object] = [session.uid]
    if actor_uid is not None:
        clauses.append("actor_uid = ?")
        params.append(actor_uid)
    if target_id is not None:
        clauses.append("target_id = ?")
        params.append(target_id)
    if action is not None:
        if action not in AUDIT_ACTIONS:
            raise ValueError("지원하지 않는 감사 사건 유형입니다.")
        clauses.append("action = ?")
        params.append(action)
    if start_at is not None:
        clauses.append("occurred_at >= ?")
        params.append(_utc_iso(start_at))
    if end_at is not None:
        clauses.append("occurred_at <= ?")
        params.append(_utc_iso(end_at))
    sql = (
        "SELECT event_id, owner_uid, actor_uid, action, target_type, target_id, "
        "outcome, reason, occurred_at, details_json "
        f"FROM audit_events WHERE {' AND '.join(clauses)} "
        "ORDER BY occurred_at DESC, event_id ASC LIMIT ?"
    )
    params.append(limit)
    with _db(root) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [
        AuditEvent(
            event_id=r[0], owner_uid=r[1], actor_uid=r[2], action=r[3],
            target_type=r[4], target_id=r[5], outcome=r[6], reason=r[7],
            occurred_at=r[8], details=json.loads(r[9]),
        )
        for r in rows
    ]


def delete_audit_events(*_args, **_kwargs):
    """Audit logs are immutable; deletion is unconditionally blocked for regular users."""
    raise AuditPermissionError("감사 로그는 삭제할 수 없습니다.")


def get_user_role(
    root: Path,
    session: Session,
    target_uid: str | None = None,
    *,
    admin_uids: tuple[str, ...] = (),
    admin_emails: tuple[str, ...] = (),
) -> str:
    """Resolve a user's effective role from server storage and trusted bootstrap config."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    uid = session.uid if target_uid is None else target_uid
    if not isinstance(uid, str) or not uid.strip() or len(uid) > 128:
        raise ValueError("대상 사용자 UID가 올바르지 않습니다.")
    uid = uid.strip()
    with _db(root) as conn:
        row = conn.execute(
            "SELECT role FROM role_assignments WHERE owner_uid = ? AND target_uid = ?",
            (session.uid, uid),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT role FROM role_assignments WHERE target_uid = ? ORDER BY updated_at DESC LIMIT 1",
                (uid,),
            ).fetchone()
    if row is not None and row[0] in VALID_ROLES:
        return row[0]
    if uid in admin_uids:
        return "admin"
    if uid == session.uid and session.email and session.email in admin_emails:
        return "admin"
    return "viewer"


def list_role_assignments(
    root: Path,
    session: Session,
    *,
    admin_uids: tuple[str, ...] = (),
    admin_emails: tuple[str, ...] = (),
) -> list[dict]:
    """List server-stored role assignments visible to the signed-in session."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    with _db(root) as conn:
        rows = conn.execute(
            "SELECT target_uid, role, updated_by, reason, updated_at "
            "FROM role_assignments WHERE owner_uid = ? ORDER BY updated_at DESC, target_uid ASC",
            (session.uid,),
        ).fetchall()
    items = [
        {
            "target_uid": r[0],
            "role": r[1],
            "updated_by": r[2],
            "reason": r[3],
            "updated_at": r[4],
            "source": "role_assignments",
        }
        for r in rows
    ]
    seen = {item["target_uid"] for item in items}
    if session.uid not in seen:
        caller_role = get_user_role(
            root, session, session.uid, admin_uids=admin_uids, admin_emails=admin_emails,
        )
        items.insert(0, {
            "target_uid": session.uid,
            "role": caller_role,
            "updated_by": "system",
            "reason": "bootstrap_or_default",
            "updated_at": "",
            "source": "bootstrap" if caller_role == "admin" else "default",
        })
    return items



def change_user_role(
    root: Path,
    session: Session,
    caller_role: str,
    target_uid: str,
    new_role: str,
    reason: str,
) -> dict:
    """Admin-only role change service with self-escalation blocked and mandatory audit logging."""
    if not isinstance(session, Session) or session.is_expired():
        raise FirebaseRequestError(401)
    if not isinstance(target_uid, str) or not target_uid.strip() or len(target_uid) > 128:
        raise ValueError("대상 사용자 UID가 올바르지 않습니다.")
    if new_role not in VALID_ROLES:
        raise ValueError(f"지원하지 않는 역할입니다: {new_role}")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 256:
        raise ValueError("권한 변경 사유를 1~256자로 입력하세요.")

    if caller_role != "admin":
        record_audit_event(
            root, session, "access_denied", "role_assignment", target_uid, "denied",
            reason="non_admin_role_change_blocked",
            details={"caller_role": str(caller_role), "requested_role": new_role},
        )
        raise AuditPermissionError("관리자만 사용자 역할을 변경할 수 있습니다.")

    if target_uid == session.uid:
        record_audit_event(
            root, session, "access_denied", "role_assignment", target_uid, "denied",
            reason="self_role_change_blocked",
            details={"requested_role": new_role},
        )
        raise AuditPermissionError("본인 계정의 권한은 직접 변경하거나 상승시킬 수 없습니다.")

    updated_at = _utc_iso()
    with _db(root) as conn:
        row = conn.execute(
            "SELECT role FROM role_assignments WHERE owner_uid = ? AND target_uid = ?",
            (session.uid, target_uid),
        ).fetchone()
        previous_role = row[0] if row else "viewer"
        conn.execute(
            "INSERT INTO role_assignments (owner_uid, target_uid, role, updated_by, reason, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(owner_uid, target_uid) DO UPDATE SET "
            "role = excluded.role, updated_by = excluded.updated_by, "
            "reason = excluded.reason, updated_at = excluded.updated_at",
            (session.uid, target_uid, new_role, session.uid, reason.strip(), updated_at),
        )
    event = record_audit_event(
        root, session, "role_change", "role_assignment", target_uid, "success",
        reason=reason.strip(),
        details={"previous_role": previous_role, "new_role": new_role},
    )
    return {
        "target_uid": target_uid,
        "previous_role": previous_role,
        "new_role": new_role,
        "updated_by": session.uid,
        "updated_at": updated_at,
        "audit_event_id": event.event_id,
    }
