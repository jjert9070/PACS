"""Owner-scoped Firestore sync for viewer drawing overlays and Key Image flags.

Strictly separated from clinical `review_records` and `report_records` so B/C
measurement validation and Lean 4 invariants remain untouched.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from copy import deepcopy
from typing import Any

from src.pacs.infra.case_client import _request
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.domains.study.patient_study_store import _collection_for


MAX_SOURCE_REF_JSON = 4096
MAX_DRAWINGS_JSON = 60000
VALID_KINDS = frozenset({
    "pen",
    "ellipse",
    "angle",
    "note",
    "arrow",
    "cobb",
    "ctr",
    "probe",
    "bidirectional",
    "polygon",
    "freehand_roi",
    "polyline",
    "stamp",
    "ref_line",
    "circle3",
    "magic_wand",
})
_HEX32 = re.compile(r"[0-9a-f]{32}")


def _id(value: str | None) -> str:
    if value is None:
        return secrets.token_hex(16)
    if not isinstance(value, str) or not _HEX32.fullmatch(value):
        raise ValueError("주석 작업 ID가 올바르지 않습니다.")
    return value


def _optional_document(path: str, session: Session) -> dict | None:
    try:
        return _request(path, session)
    except FirebaseRequestError as error:
        if error.status == 404:
            return None
        raise


def _decode_head(document: dict, path: str, uid: str) -> tuple[str, int, str, str]:
    try:
        fields = document["fields"]
        if (document["name"] != path or document["updateTime"] is None
                or fields["owner_uid"] != {"stringValue": uid}
                or fields["source_ref_json"] is None
                or fields["drawings_json"] is None):
            raise ValueError()
        token = document["updateTime"]
        revision = int(fields.get("revision", {}).get("integerValue", "1"))
        request_hash = fields.get("operation_hash", {}).get("stringValue", "")
        operation_id = fields.get("operation_id", {}).get("stringValue", "")
        if revision < 1:
            raise ValueError()
        return token, revision, request_hash, operation_id
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FirebaseRequestError() from None


def canonical_source_ref_json(source_ref: dict[str, Any], owner_uid: str) -> str:
    if not isinstance(source_ref, dict):
        raise ValueError("원본 참조(source_ref)가 올바르지 않습니다.")
    if source_ref.get("owner_uid") != owner_uid:
        raise PermissionError("본인 소유의 원본 참조만 동기화할 수 있습니다.")
    if source_ref.get("schema") != "pacs_source_ref_v1":
        raise ValueError("지원하지 않는 source_ref 스키마입니다.")
    encoded = json.dumps(source_ref, sort_keys=True, ensure_ascii=False, allow_nan=False)
    if not encoded or len(encoded) > MAX_SOURCE_REF_JSON:
        raise ValueError("source_ref 크기가 허용 범위를 초과했습니다.")
    return encoded


def overlay_key_for(source_ref_json: str) -> str:
    return hashlib.sha256(source_ref_json.encode("utf-8")).hexdigest()


def validate_drawings(drawings: Any) -> str:
    if not isinstance(drawings, list):
        raise ValueError("화면 주석 목록(drawings)은 배열이어야 합니다.")
    if len(drawings) > 250:
        raise ValueError("프레임당 화면 주석은 최대 250개까지 저장할 수 있습니다.")
    for item in drawings:
        if not isinstance(item, dict):
            raise ValueError("화면 주석 항목 형식이 올바르지 않습니다.")
        if item.get("kind") not in VALID_KINDS:
            raise ValueError("지원하지 않는 화면 주석 종류입니다.")
        item_id = item.get("id")
        if not isinstance(item_id, str) or not (1 <= len(item_id) <= 64):
            raise ValueError("화면 주석 ID가 올바르지 않습니다.")
    encoded = json.dumps(drawings, ensure_ascii=False, allow_nan=False)
    if len(encoded) > MAX_DRAWINGS_JSON:
        raise ValueError("화면 주석 크기가 60KB 제한을 초과했습니다.")
    return encoded


def _doc_path(project_id: str, session: Session, key: str) -> str:
    return _collection_for(project_id, session, "viewer_overlays") + "/" + key


def load_viewer_overlays(
    project_id: str,
    session: Session,
    source_ref: dict[str, Any],
) -> dict[str, Any]:
    ref_json = canonical_source_ref_json(source_ref, session.uid)
    key = overlay_key_for(ref_json)
    path = _doc_path(project_id, session, key)
    try:
        doc = _request(path, session)
    except FirebaseRequestError as error:
        if error.status == 404:
            return {
                "overlay_key": key,
                "drawings": [],
                "key_image": False,
                "updated_at": None,
                "version_token": None,
                "revision": 0,
                "exists": False,
            }
        raise
    fields = doc.get("fields") or {}
    if fields.get("owner_uid", {}).get("stringValue") != session.uid:
        raise PermissionError("소유자가 일치하지 않는 화면 주석입니다.")
    if fields.get("source_ref_json", {}).get("stringValue") != ref_json:
        raise ValueError("저장된 화면 주석의 원본 참조가 일치하지 않습니다.")
    raw_drawings = fields.get("drawings_json", {}).get("stringValue", "[]")
    parsed = json.loads(raw_drawings)
    if not isinstance(parsed, list):
        parsed = []
    return {
        "overlay_key": key,
        "drawings": parsed,
        "key_image": bool(fields.get("key_image", {}).get("booleanValue", False)),
        "updated_at": fields.get("updated_at", {}).get("timestampValue"),
        "version_token": doc.get("updateTime"),
        "revision": int(fields.get("revision", {}).get("integerValue", "1")),
        "exists": True,
    }


def save_viewer_overlays(
    project_id: str,
    session: Session,
    source_ref: dict[str, Any],
    drawings: list[dict[str, Any]],
    key_image: bool = False,
    expected_version: str | None = None,
    operation_id: str | None = None,
) -> dict[str, Any]:
    ref_json = canonical_source_ref_json(source_ref, session.uid)
    drawings_json = validate_drawings(drawings)
    if not isinstance(key_image, bool):
        raise ValueError("key_image는 불리언 값이어야 합니다.")
    if expected_version is not None and (
        not isinstance(expected_version, str) or not expected_version
    ):
        raise ValueError("기준 주석 버전이 올바르지 않습니다.")
    operation_id = _id(operation_id)
    request_hash = hashlib.sha256(
        json.dumps(
            {"drawings": drawings, "key_image": key_image},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    key = overlay_key_for(ref_json)
    path = _doc_path(project_id, session, key)
    version_path = path + "/versions/" + operation_id
    receipt = _optional_document(version_path, session)
    if receipt is not None:
        fields = receipt.get("fields") or {}
        if (fields.get("owner_uid") != {"stringValue": session.uid}
                or fields.get("source_ref_json") != {"stringValue": ref_json}
                or fields.get("operation_hash") != {"stringValue": request_hash}
                or fields.get("operation_id") != {"stringValue": operation_id}
                or fields.get("drawings_json") != {"stringValue": drawings_json}
                or fields.get("key_image") != {"booleanValue": key_image}):
            return {
                "status": "conflict",
                "code": "operation_payload_mismatch",
                "overlay_key": key,
                "current_version": receipt.get("updateTime"),
            }
        return {
            "status": "reused",
            "overlay_key": key,
            "drawings": drawings,
            "key_image": key_image,
            "updated_at": receipt.get("updateTime"),
            "version_token": receipt.get("updateTime"),
            "revision": int(fields.get("revision", {}).get("integerValue", "1")),
            "operation_id": operation_id,
        }

    current = _optional_document(path, session)
    if current is None:
        current_token = None
        revision = 1
    else:
        try:
            current_token, revision, _, _ = _decode_head(current, path, session.uid)
        except FirebaseRequestError:
            raise
        if current.get("fields", {}).get("source_ref_json", {}).get("stringValue") != ref_json:
            raise ValueError("저장된 화면 주석의 원본 참조가 일치하지 않습니다.")
        revision += 1
    if current_token != expected_version:
        return {
            "status": "conflict",
            "code": "stale_version",
            "overlay_key": key,
            "current_version": current_token,
        }
    fields = {
        "owner_uid": {"stringValue": session.uid},
        "overlay_key": {"stringValue": key},
        "source_ref_json": {"stringValue": ref_json},
        "drawings_json": {"stringValue": drawings_json},
        "key_image": {"booleanValue": key_image},
        "revision": {"integerValue": str(revision)},
        "operation_id": {"stringValue": operation_id},
        "operation_hash": {"stringValue": request_hash},
    }
    endpoint = path.split("/documents/")[0] + "/documents:commit"
    payload = {
        "writes": [
            {
                "update": {"name": path, "fields": deepcopy(fields)},
                "currentDocument": (
                    {"exists": False}
                    if expected_version is None
                    else {"updateTime": expected_version}
                ),
                "updateTransforms": [
                    {"fieldPath": "updated_at", "setToServerValue": "REQUEST_TIME"}
                ],
            },
            {
                "update": {
                    "name": version_path,
                    "fields": deepcopy(fields),
                },
                "currentDocument": {"exists": False},
                "updateTransforms": [
                    {"fieldPath": "updated_at", "setToServerValue": "REQUEST_TIME"}
                ],
            },
        ]
    }
    try:
        result = _request(endpoint, session, payload)
    except FirebaseRequestError as error:
        if error.status not in (None, 400, 409, 412, 500, 502, 503, 504):
            raise
        receipt = _optional_document(version_path, session)
        if receipt is not None:
            receipt_fields = receipt.get("fields") or {}
            if (receipt_fields.get("operation_hash") == {"stringValue": request_hash}
                    and receipt_fields.get("operation_id") == {"stringValue": operation_id}
                    and receipt_fields.get("source_ref_json") == {"stringValue": ref_json}
                    and receipt_fields.get("drawings_json") == {"stringValue": drawings_json}
                    and receipt_fields.get("key_image") == {"booleanValue": key_image}):
                return {
                    "status": "reused",
                    "overlay_key": key,
                    "drawings": drawings,
                    "key_image": key_image,
                    "updated_at": receipt.get("updateTime"),
                    "version_token": receipt.get("updateTime"),
                    "revision": int(receipt_fields.get("revision", {}).get("integerValue", "1")),
                    "operation_id": operation_id,
                }
        latest = _optional_document(path, session)
        latest_token = latest.get("updateTime") if latest is not None else None
        if latest_token == expected_version:
            raise error
        return {
            "status": "conflict",
            "code": "stale_version",
            "overlay_key": key,
            "current_version": latest_token,
        }
    write_results = result.get("writeResults") or [{}]
    updated_at = write_results[0].get("updateTime") or result.get("commitTime")
    # Read the immutable receipt because commit responses are not guaranteed to
    # expose the Firestore server updateTime.
    receipt = _optional_document(version_path, session)
    version_token = receipt.get("updateTime") if receipt is not None else updated_at
    return {
        "status": "saved",
        "overlay_key": key,
        "drawings": drawings,
        "key_image": key_image,
        "updated_at": updated_at,
        "version_token": version_token,
        "revision": revision,
        "operation_id": operation_id,
    }
