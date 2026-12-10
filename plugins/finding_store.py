"""Versioned, owner-scoped storage of dental findings and the arch curve (#82).

Separate from `viewer_overlays`: 2D drawings and 3D results never share a document. The same rules as the
overlays apply (#75): the caller names the version it edited, a retry with the same operation_id and the
same content is answered from the stored receipt, and every saved version is kept.
"""

from copy import deepcopy
import hashlib
import json
import re
from typing import Any

from src.pacs.infra.case_client import _request
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.domains.study.patient_study_store import _collection_for

REF_SCHEMA = "pacs_dental_source_v1"
CONTENT_SCHEMA = "pacs_dental_result_v1"
MAX_CONTENT_JSON = 60000
MAX_REASON = 500
_HEX32 = re.compile(r"[0-9a-f]{32}")


def source_ref(project_id: str, session: Session, issuer: str, patient_id: str, study_id: str, series_uid: str,
               frame_uid: str, snapshot_id: str) -> str:
    """Canonical reference to one exact set of originals; other originals get another document."""
    return json.dumps({
        "schema": REF_SCHEMA, "owner_uid": session.uid, "project_id": project_id, "patient_issuer": issuer,
        "patient_id": patient_id, "study_id": study_id, "series_id": series_uid,
        "frame_of_reference_uid": frame_uid, "source_snapshot_id": snapshot_id,
    }, sort_keys=True)


def _path(project_id: str, session: Session, ref: str) -> str:
    key = hashlib.sha256(ref.encode("utf-8")).hexdigest()
    return _collection_for(project_id, session, "dental_findings") + "/" + key


def _get(path: str, session: Session) -> dict | None:
    try:
        return _request(path, session)
    except FirebaseRequestError as error:
        if error.status == 404:
            return None
        raise


def _decode(document: dict, uid: str, ref: str) -> dict:
    try:
        fields = document["fields"]
        content = json.loads(fields["content_json"]["stringValue"])
        if (fields["owner_uid"] != {"stringValue": uid} or fields["source_ref_json"] != {"stringValue": ref}
                or content["schema"] != CONTENT_SCHEMA or not isinstance(content["findings"], list)):
            raise ValueError
        return {"findings": content["findings"], "arch": content["arch"], "reason": fields["reason"]["stringValue"],
                "revision": int(fields["revision"]["integerValue"]), "version_token": document["updateTime"],
                "operation_id": fields["operation_id"]["stringValue"],
                "request_hash": fields["request_hash"]["stringValue"]}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FirebaseRequestError() from None


def _public(decoded: dict, **extra) -> dict:
    return {**{k: v for k, v in decoded.items() if k != "request_hash"}, **extra}


def load_findings(project_id: str, session: Session, ref: str) -> dict:
    document = _get(_path(project_id, session, ref), session)
    if document is None:
        return {"exists": False, "findings": [], "arch": None, "reason": "", "revision": 0, "version_token": None}
    return _public(_decode(document, session.uid, ref), exists=True)


def save_findings(project_id: str, session: Session, ref: str, findings: list[dict], arch: dict | None, *,
                  reason: str, expected_version: str | None, operation_id: str) -> dict:
    if not isinstance(operation_id, str) or not _HEX32.fullmatch(operation_id):
        raise ValueError("저장 작업 ID가 올바르지 않습니다.")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > MAX_REASON:
        raise ValueError(f"수정 사유는 1~{MAX_REASON}자여야 합니다.")
    content = json.dumps({"schema": CONTENT_SCHEMA, "findings": findings, "arch": arch},
                         sort_keys=True, allow_nan=False)
    if len(content) > MAX_CONTENT_JSON:
        raise ValueError("저장할 결과가 60KB 제한을 초과했습니다.")
    request_hash = hashlib.sha256(json.dumps([ref, content, reason]).encode("utf-8")).hexdigest()
    path = _path(project_id, session, ref)
    receipt_path = path + "/versions/" + operation_id

    def from_receipt() -> dict | None:
        document = _get(receipt_path, session)
        if document is None:
            return None
        stored = _decode(document, session.uid, ref)
        if stored["request_hash"] != request_hash:
            return {"status": "conflict", "code": "operation_payload_mismatch",
                    "current_version": stored["version_token"]}
        return _public(stored, status="reused", exists=True)

    earlier = from_receipt()
    if earlier is not None:
        return earlier
    head = _get(path, session)
    current = _decode(head, session.uid, ref) if head is not None else None
    token = current["version_token"] if current else None
    if token != expected_version:
        return {"status": "conflict", "code": "stale_version", "current_version": token}
    fields = {
        "owner_uid": {"stringValue": session.uid}, "source_ref_json": {"stringValue": ref},
        "content_json": {"stringValue": content}, "reason": {"stringValue": reason},
        "revision": {"integerValue": str((current["revision"] if current else 0) + 1)},
        "operation_id": {"stringValue": operation_id}, "request_hash": {"stringValue": request_hash},
    }
    stamp = [{"fieldPath": "saved_at", "setToServerValue": "REQUEST_TIME"}]
    payload = {"writes": [
        {"update": {"name": path, "fields": deepcopy(fields)}, "updateTransforms": stamp,
         "currentDocument": {"exists": False} if token is None else {"updateTime": token}},
        {"update": {"name": receipt_path, "fields": deepcopy(fields)}, "updateTransforms": stamp,
         "currentDocument": {"exists": False}},
    ]}
    try:
        _request(path.split("/documents/")[0] + "/documents:commit", session, payload)
    except FirebaseRequestError as error:
        if error.status not in (None, 400, 409, 412, 500, 502, 503, 504):
            raise
        earlier = from_receipt()            # the commit may have landed although the answer was lost
        if earlier is not None:
            return earlier
        head = _get(path, session)
        latest: Any = head.get("updateTime") if head else None
        if latest == expected_version:
            raise
        return {"status": "conflict", "code": "stale_version", "current_version": latest}
    saved = _get(receipt_path, session)
    if saved is None:
        raise FirebaseRequestError()
    return _public(_decode(saved, session.uid, ref), status="saved", exists=True)
