"""C-D01, C-D02, C-D03, C-D10: Immutable review report storage and PDF export (UC10, AT12).

Reports belong to one signed-in owner and one study. Every saved report freezes a
detached snapshot of its representative frame reference, trusted measurements,
review memo, and optional review version provenance so later review edits never
mutate an already-saved report.
"""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
from urllib.parse import quote, urlencode
from urllib.request import Request

from src.pacs.infra.case_client import _request
from src.pacs.infra.firebase_client import FirebaseRequestError, Session, request_json
from src.pacs.infra.local_storage import LocalStorageError
from src.pacs.shared.patient_study_identity import _identifier
from src.pacs.domains.study.patient_study_store import _collection_for, _key
from src.pacs.infra.report_pdf import render_report_pdf
from src.pacs.domains.review.review_annotations import validate_annotations
from src.pacs.domains.review.review_sources import (
    ReviewSourceError,
    _default_dicom_frame_reader,
    _validate_ref,
    open_review_context,
    open_review_source,
)
from src.pacs.infra.storage_query import query_page


_REPORT_FIELDS = {
    "schema", "report_id", "study_id", "author_uid", "source_ref",
    "note", "annotations", "source_review_id", "source_review_revision",
}
_HEX32 = re.compile(r"[0-9a-f]{32}")


def _id(value: str) -> str:
    if not isinstance(value, str) or not _HEX32.fullmatch(value):
        raise ValueError("보고서 ID 또는 작업 ID가 올바르지 않습니다.")
    return value


def _collection(project_id: str, session: Session) -> str:
    return _collection_for(project_id, session, "reports")


def _head_path(project_id: str, session: Session, report_id: str) -> str:
    return _collection(project_id, session) + "/" + _id(report_id)


def _optional_document(path: str, session: Session) -> dict | None:
    try:
        return _request(path, session)
    except FirebaseRequestError as error:
        if error.status != 404:
            raise
        return None


def _error_code(error: Exception) -> str:
    if isinstance(error, ReviewSourceError):
        return error.code
    if isinstance(error, FirebaseRequestError):
        return {None: "remote_failure", 401: "session_expired", 403: "permission_denied"}.get(error.status, "remote_failure")
    if isinstance(error, LocalStorageError):
        return "local_storage_failure"
    return "invalid_input"


def _validate_draft(
    project_id: str, session: Session, root: Path, draft: dict,
    *, frame_reader=None,
) -> tuple[object, dict]:
    if not isinstance(draft, dict) or set(draft) != _REPORT_FIELDS:
        raise ValueError("보고서 초안의 필수 필드를 확인하세요.")
    if draft["schema"] != "pacs_report_v1":
        raise ValueError("지원하지 않는 보고서 스키마입니다.")
    report_id = _id(draft["report_id"])
    study_id = _identifier(draft["study_id"], "검사 ID")
    if draft["author_uid"] != session.uid:
        raise ReviewSourceError("source_mismatch", "작성자 UID가 로그인한 사용자와 다릅니다.")
    note = draft["note"]
    if not isinstance(note, str) or len(note) > 8000:
        raise ValueError("보고서 메모는 8,000자 이하의 문자열이어야 합니다.")
    if not isinstance(draft["annotations"], list):
        raise ValueError("주석 목록 형식이 올바르지 않습니다.")
    src_review_id = draft["source_review_id"]
    src_review_rev = draft["source_review_revision"]
    if src_review_id is None:
        if src_review_rev is not None:
            raise ValueError("검토 ID 없이 검토 버전만 지정할 수 없습니다.")
    else:
        _id(src_review_id)
        if type(src_review_rev) is not int or src_review_rev < 1:
            raise ValueError("참조 검토 버전은 1 이상의 정수여야 합니다.")

    checked = deepcopy(draft)
    checked["report_id"] = report_id
    checked["study_id"] = study_id
    allow_mf = frame_reader is not None or _default_dicom_frame_reader() is not None
    ref = _validate_ref(project_id, session, checked["source_ref"], allow_multiframe=allow_mf)
    if ref["study_id"] != study_id:
        raise ReviewSourceError("source_mismatch", "대표 프레임의 검사 ID가 보고서의 검사 ID와 다릅니다.")

    source, _, geometry = open_review_context(
        project_id, session, root, ref, frame_reader=frame_reader,
    )
    if checked["annotations"]:
        from src.pacs.domains.imaging.measurement_tools import calibration_from_metadata, measure_annotation
        checked["annotations"] = validate_annotations(
            ref, checked["annotations"], calibration_from_metadata, measure_annotation, geometry,
        )
    checked["source_ref"] = ref
    return source, checked


def _build_commit(
    project_id: str, session: Session, snapshot: dict,
    expected_version: str | None, operation_id: str, revision: int,
) -> dict:
    if (expected_version is not None and (not isinstance(expected_version, str) or not expected_version)
            or (expected_version is None) != (revision == 1)
            or type(revision) is not int or revision < 1):
        raise ValueError("보고서 버전과 기준 토큰을 확인하세요.")
    _id(operation_id)
    try:
        canonical = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(canonical.encode("utf-8")) > 60000:
            raise ValueError()
        frozen = json.loads(canonical)
        source_ref_json = json.dumps(frozen["source_ref"], sort_keys=True, ensure_ascii=False)
        if len(source_ref_json.encode("utf-8")) > 4096:
            raise ValueError()
    except (ValueError, TypeError, UnicodeError):
        raise ValueError("보고서 기록은 60,000바이트 이하, 원본 참조는 4,096바이트 이하의 유한한 JSON이어야 합니다.") from None

    req_body = json.dumps(
        {"snapshot": frozen, "expected_version": expected_version},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    )
    values = {
        "owner_uid": session.uid,
        "report_id": snapshot["report_id"],
        "operation_id": operation_id,
        "study_id": snapshot["study_id"],
        "study_key": _key(snapshot["study_id"]),
        "revision": revision,
        "request_hash": sha256(req_body.encode("utf-8")).hexdigest(),
        "snapshot_json": canonical,
        "source_ref_json": source_ref_json,
    }
    fields = {k: {"integerValue": str(v)} if type(v) is int else {"stringValue": v} for k, v in values.items()}
    path = _head_path(project_id, session, snapshot["report_id"])
    timestamp = [{"fieldPath": "saved_at", "setToServerValue": "REQUEST_TIME"}]
    head = {
        "update": {"name": path, "fields": fields},
        "currentDocument": {"exists": False} if expected_version is None else {"updateTime": expected_version},
        "updateTransforms": timestamp,
    }
    version = {
        "update": {"name": path + "/versions/" + operation_id, "fields": deepcopy(fields)},
        "currentDocument": {"exists": False},
        "updateTransforms": deepcopy(timestamp),
    }
    return {"writes": [head, version]}


def _decode_doc(document: dict, expected_path: str | None, uid: str) -> tuple[dict, dict, str, int]:
    try:
        fields = document["fields"]
        if (expected_path is not None and document["name"] != expected_path) or (
            fields["owner_uid"] != {"stringValue": uid}
            or not isinstance(document["updateTime"], str) or not document["updateTime"]
            or not isinstance(fields["saved_at"]["timestampValue"], str)
        ):
            raise ValueError()
        values = {k: v["stringValue"] for k, v in fields.items() if k not in ("saved_at", "revision")}
        revision = int(fields["revision"]["integerValue"])
        snapshot = json.loads(values["snapshot_json"])
        if (revision < 1 or not isinstance(snapshot, dict)
                or set(snapshot) != _REPORT_FIELDS
                or snapshot.get("schema") != "pacs_report_v1"
                or snapshot.get("report_id") != values["report_id"]
                or snapshot.get("study_id") != values["study_id"]
                or values.get("study_key") != _key(values["study_id"])):
            raise ValueError()
        return values, snapshot, document["updateTime"], revision
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FirebaseRequestError() from None


def _entry(document: dict, expected_path: str | None, ref: dict) -> dict:
    values, snapshot, token, revision = _decode_doc(document, expected_path, ref["owner_uid"])
    expected_ref = json.dumps(ref, sort_keys=True, ensure_ascii=False)
    if (json.dumps(snapshot["source_ref"], sort_keys=True, ensure_ascii=False) != expected_ref
            or values.get("source_ref_json") != expected_ref
            or snapshot["study_id"] != ref["study_id"]):
        raise ReviewSourceError("source_mismatch", "보고서 기록과 원본 참조가 다릅니다.")
    return dict(
        snapshot,
        revision=revision,
        version_token=token,
        operation_id=values["operation_id"],
        saved_at=document["fields"]["saved_at"]["timestampValue"],
    )


def save_report(
    project_id: str, session: Session, root: Path, draft: dict,
    expected_version: str | None, operation_id: str, *, frame_reader=None,
) -> dict:
    """Save or idempotently reuse an immutable review report snapshot (UC10, AT12)."""
    response = dict(
        status="rejected", code="invalid_input", operation_id=None,
        snapshot=None, current_version=None, retryable=False,
    )
    try:
        response["operation_id"] = _id(operation_id)
        if expected_version is not None and (not isinstance(expected_version, str) or not expected_version):
            raise ValueError("기준 버전이 올바르지 않습니다.")
        _, snapshot = _validate_draft(project_id, session, root, draft, frame_reader=frame_reader)
        path = _head_path(project_id, session, snapshot["report_id"])
        ref = snapshot["source_ref"]
        version_path = path + "/versions/" + operation_id

        receipt = _optional_document(version_path, session)
        if receipt is not None:
            previous = _entry(receipt, version_path, ref)
            revision = previous["revision"]
            if (expected_version is None) != (revision == 1):
                return dict(response, status="conflict", code="operation_payload_mismatch")
        else:
            current = _optional_document(path, session)
            previous = _entry(current, path, ref) if current is not None else None
            token = previous["version_token"] if previous else None
            if token != expected_version:
                return dict(response, status="conflict", code="stale_version", current_version=token)
            revision = previous["revision"] + 1 if previous else 1

        payload = _build_commit(project_id, session, snapshot, expected_version, operation_id, revision)
        requested = payload["writes"][1]["update"]["fields"]
        endpoint = path.split("/documents/")[0] + "/documents:commit"
        try:
            _request(endpoint, session, payload)
            doc = _request(version_path, session)
            values, saved, token, saved_rev = _decode_doc(doc, version_path, session.uid)
            if (values["operation_id"] != operation_id
                    or values["request_hash"] != requested["request_hash"]["stringValue"]
                    or values["snapshot_json"] != requested["snapshot_json"]["stringValue"]
                    or saved_rev != revision):
                raise FirebaseRequestError()
            entry = dict(saved, revision=saved_rev, version_token=token,
                         operation_id=operation_id, saved_at=doc["fields"]["saved_at"]["timestampValue"])
            return dict(response, status="saved", code="ok", snapshot=entry, current_version=token)
        except FirebaseRequestError as error:
            if error.status not in (None, 400, 403, 409, 412, 500, 502, 503, 504):
                raise
            existing = _optional_document(version_path, session)
            if existing is None:
                latest = _optional_document(path, session)
                if latest is None:
                    raise error from None
                _, _, latest_token, _ = _decode_doc(latest, path, session.uid)
                if expected_version is None or latest_token != expected_version:
                    return dict(response, status="conflict", code="stale_version", current_version=latest_token)
                raise error from None
            values, saved, token, saved_rev = _decode_doc(existing, version_path, session.uid)
            if (values["request_hash"] != requested["request_hash"]["stringValue"]
                    or values["snapshot_json"] != requested["snapshot_json"]["stringValue"]
                    or saved_rev != revision):
                return dict(response, status="conflict", code="operation_payload_mismatch")
            entry = dict(saved, revision=saved_rev, version_token=token,
                         operation_id=operation_id, saved_at=existing["fields"]["saved_at"]["timestampValue"])
            return dict(response, status="reused", code="ok", snapshot=entry, current_version=token)
    except (FirebaseRequestError, ValueError, OSError) as error:
        code = "local_storage_failure" if isinstance(error, OSError) else _error_code(error)
        rejected_codes = {"invalid_input", "source_mismatch", "unsupported_frame"}
        logging.getLogger("uvicorn.error").warning(
            "save_report %s (%s): %s",
            "rejected" if code in rejected_codes else "failed",
            code,
            error,
        )
        return dict(
            response,
            code=code,
            message=str(error) if str(error) else None,
            status="rejected" if code in rejected_codes else "failed",
            retryable=code == "remote_failure",
        )


def load_report(
    project_id: str, session: Session, root: Path, source_ref: dict, report_id: str,
    revision: int | None = None, *, frame_reader=None,
) -> dict:
    """Load an immutable saved report and reopen its verified representative frame."""
    result = dict(status="failed", code="remote_failure", snapshot=None, source=None)
    try:
        if revision is not None and (type(revision) is not int or revision < 1):
            raise ValueError("보고서 버전 번호가 올바르지 않습니다.")
        path = _head_path(project_id, session, report_id)
        allow_mf = frame_reader is not None or _default_dicom_frame_reader() is not None
        ref = _validate_ref(project_id, session, source_ref, allow_multiframe=allow_mf)
        doc = _optional_document(path, session)
        if doc is None:
            return dict(result, status="not_found", code="not_found")
        snapshot = _entry(doc, path, ref)
        if revision is not None and snapshot["revision"] != revision:
            token = ""
            seen = set()
            while True:
                url = "https://firestore.googleapis.com/v1/" + quote(path, safe="/()")
                query = urlencode({"pageSize": 50, "orderBy": "revision desc", "pageToken": token})
                page = request_json(Request(url + "/versions?" + query,
                                            headers={"Authorization": f"Bearer {session.id_token}"}))
                docs = page.get("documents", [])
                if not isinstance(docs, list):
                    raise FirebaseRequestError()
                found = None
                for item in docs:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                        raise FirebaseRequestError()
                    op = _id(item["name"].rsplit("/", 1)[1])
                    entry = _entry(item, path + "/versions/" + op, ref)
                    if entry["revision"] == revision:
                        found = entry
                        break
                if found is not None:
                    snapshot = found
                    break
                next_token = page.get("nextPageToken", "")
                if not isinstance(next_token, str):
                    raise FirebaseRequestError()
                if not next_token:
                    return dict(result, status="not_found", code="not_found")
                if next_token in seen:
                    raise FirebaseRequestError()
                seen.add(next_token)
                token = next_token
        try:
            source, _ = open_review_source(project_id, session, root, ref, frame_reader=frame_reader)
        except FirebaseRequestError as error:
            if error.status == 404:
                return dict(result, code="original_unavailable")
            raise
        return dict(result, status="ok", code="ok", snapshot=snapshot, source=source)
    except (FirebaseRequestError, ValueError) as error:
        return dict(result, code=_error_code(error))


def list_reports(
    project_id: str, session: Session, source_ref: dict, page_token: str = "",
) -> dict:
    """List saved reports scoped to the owner and the source_ref's study."""
    result = dict(status="failed", code="remote_failure", reports=[], next_page_token="")
    try:
        ref = _validate_ref(project_id, session, source_ref, allow_multiframe=_default_dicom_frame_reader() is not None)
        study_key = _key(ref["study_id"])

        def _decode_for_study(doc: dict, collection: str, uid: str) -> dict:
            rid = _id(doc["name"].removeprefix(collection + "/"))
            values, snapshot, token, revision = _decode_doc(doc, collection + "/" + rid, uid)
            if snapshot["study_id"] != ref["study_id"]:
                raise FirebaseRequestError()
            return dict(
                snapshot,
                revision=revision,
                version_token=token,
                operation_id=values["operation_id"],
                saved_at=doc["fields"]["saved_at"]["timestampValue"],
            )

        items, next_token = query_page(
            project_id, session, "reports", "study_key", study_key, _decode_for_study, page_token,
        )
        return dict(result, status="ok", code="ok", reports=items, next_page_token=next_token)
    except (FirebaseRequestError, ValueError) as error:
        return dict(result, code=_error_code(error))


def export_report_pdf(
    project_id: str, session: Session, root: Path, source_ref: dict, report_id: str,
    revision: int | None = None, *, frame_reader=None,
) -> dict:
    """Load a verified saved report and export its immutable snapshot to PDF 1.4 bytes."""
    loaded = load_report(
        project_id, session, root, source_ref, report_id,
        revision=revision, frame_reader=frame_reader,
    )
    if loaded["status"] != "ok":
        return dict(status=loaded["status"], code=loaded["code"], pdf_bytes=None, snapshot=None)
    pdf_bytes = render_report_pdf(loaded["snapshot"], loaded["source"].image)
    return dict(status="ok", code="ok", pdf_bytes=pdf_bytes, snapshot=loaded["snapshot"])
