"""Owner-scoped Firestore sync for viewer drawing overlays and Key Image flags.

Strictly separated from clinical `review_records` and `report_records` so B/C
measurement validation and Lean 4 invariants remain untouched.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from case_client import _request
from firebase_client import FirebaseRequestError, Session
from patient_study_store import _collection_for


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
        "exists": True,
    }


def save_viewer_overlays(
    project_id: str,
    session: Session,
    source_ref: dict[str, Any],
    drawings: list[dict[str, Any]],
    key_image: bool = False,
) -> dict[str, Any]:
    ref_json = canonical_source_ref_json(source_ref, session.uid)
    drawings_json = validate_drawings(drawings)
    if not isinstance(key_image, bool):
        raise ValueError("key_image는 불리언 값이어야 합니다.")
    key = overlay_key_for(ref_json)
    path = _doc_path(project_id, session, key)
    endpoint = path.split("/documents/")[0] + "/documents:commit"
    payload = {
        "writes": [
            {
                "update": {
                    "name": path,
                    "fields": {
                        "owner_uid": {"stringValue": session.uid},
                        "overlay_key": {"stringValue": key},
                        "source_ref_json": {"stringValue": ref_json},
                        "drawings_json": {"stringValue": drawings_json},
                        "key_image": {"booleanValue": key_image},
                    },
                },
                "updateTransforms": [
                    {"fieldPath": "updated_at", "setToServerValue": "REQUEST_TIME"}
                ],
            }
        ]
    }
    result = _request(endpoint, session, payload)
    write_results = result.get("writeResults") or [{}]
    updated_at = write_results[0].get("updateTime") or result.get("commitTime")
    return {
        "status": "saved",
        "overlay_key": key,
        "drawings": drawings,
        "key_image": key_image,
        "updated_at": updated_at,
    }
