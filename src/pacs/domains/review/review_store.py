"""Application boundary for versioned review records."""

import logging
import json
import re
from urllib.parse import quote, urlencode
from urllib.request import Request

from src.pacs.infra.case_client import _request
from src.pacs.infra.firebase_client import FirebaseRequestError, request_json
from src.pacs.infra.local_storage import LocalStorageError
from src.pacs.domains.study.patient_study_store import _collection_for
from src.pacs.domains.review.review_commit_transport import _decode, commit_review
from src.pacs.domains.review.review_pending import PendingReviewConflict, forget_review, get_pending_review, remember_review
from src.pacs.domains.review.review_retry import retry_review as _retry_review
from src.pacs.domains.review.review_sources import ReviewSourceError, _default_dicom_frame_reader, _validate_ref, open_review_source
from src.pacs.domains.review.review_storage import load_processing_result, prepare_processing_result, publish_processing_result
from src.pacs.domains.review.review_validation import _FIELDS, prepare_review_draft


logger = logging.getLogger(__name__)


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("검토 ID 또는 작업 ID가 올바르지 않습니다.")
    return value


def _head(project_id, session, review_id):
    return _collection_for(project_id, session, "review_records") + "/" + _id(review_id)


def _entry(document, path, ref) -> dict:
    values, snapshot, token, revision = _decode(document, path, ref["owner_uid"])
    head, _, operation = path.partition("/versions/")
    if (set(snapshot) != _FIELDS or snapshot["schema"] != "pacs_review_v1"
            or snapshot["review_id"] != head.rsplit("/", 1)[1]
            or not isinstance(snapshot["annotations"], list)
            or (operation and values["operation_id"] != operation)):
        raise ValueError("저장된 검토 기록 형식이 올바르지 않습니다.")
    expected_ref = json.dumps(ref, sort_keys=True, ensure_ascii=False)
    if (json.dumps(snapshot["source_ref"], sort_keys=True, ensure_ascii=False) != expected_ref
            or values.get("source_ref_json") != expected_ref):
        raise ReviewSourceError("source_mismatch", "검토 기록과 원본 참조가 다릅니다.")
    return dict(snapshot, revision=revision, version_token=token, operation_id=values["operation_id"],
                saved_at=document["fields"]["saved_at"]["timestampValue"])


def _optional_document(path, session):
    try:
        return _request(path, session)
    except FirebaseRequestError as error:
        if error.status != 404:
            raise
        return None


def _error_code(error):
    if isinstance(error, ReviewSourceError):
        return error.code
    if isinstance(error, FirebaseRequestError):
        return {None: "remote_failure", 401: "session_expired", 403: "permission_denied"}.get(error.status, "remote_failure")
    if isinstance(error, LocalStorageError):
        return "local_storage_failure"
    return "invalid_input"


def _check_new_processing(processing, metadata, previous):
    if processing is None or metadata == previous:
        return
    try:
        from src.pacs.domains.imaging.processing_compat import check_compatibility
    except ModuleNotFoundError as error:
        if error.name != "processing_compat":
            raise
        raise ValueError("B 처리 호환성 모듈이 필요합니다.") from None
    result = check_compatibility(processing.algorithm_id, processing.algorithm_version,
                                 processing.parameters, processing.environment)
    if result.status != "supported":
        raise ValueError("지원하지 않는 처리 설정입니다.")


def save_review(project_id, session, root, draft, expected_version, operation_id, *, frame_reader=None):
    """Validate the original before publishing a result and committing a version."""
    response = dict(status="rejected", code="invalid_input", stage="validation", operation_id=None,
                    snapshot=None, current_version=None, file_saved=False, retryable=False)
    try:
        response["operation_id"] = _id(operation_id)
        if expected_version is not None and (not isinstance(expected_version, str) or not expected_version):
            raise ValueError("기준 버전이 올바르지 않습니다.")
        source, snapshot = prepare_review_draft(project_id, session, root, draft, frame_reader=frame_reader)
        path = _head(project_id, session, snapshot["review_id"])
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
        processing = snapshot["processing"]
        metadata, png = prepare_processing_result(source, processing)
        _check_new_processing(processing, metadata, previous["processing"] if previous else None)
        snapshot["processing"] = metadata
        response["stage"] = "result_file"
        remember_review(root, project_id, session, snapshot, expected_version, operation_id, revision)
        try:
            publish_processing_result(root, session, metadata, png)
        except Exception:
            _clear_pending(root, project_id, session, operation_id, snapshot, expected_version, revision)
            raise
        response.update(stage="metadata", file_saved=metadata is not None, retryable=True)
        outcome = commit_review(project_id, session, snapshot, expected_version, operation_id, revision)
        if outcome.status == "conflict":
            _clear_pending(root, project_id, session, operation_id, snapshot, expected_version, revision)
            return dict(response, status="conflict", code=outcome.code, retryable=False,
                        current_version=outcome.version_token)
        if outcome.snapshot is None:
            raise FirebaseRequestError()
        saved = dict(outcome.snapshot, version_token=outcome.version_token, revision=outcome.revision,
                     saved_at=outcome.saved_at, operation_id=operation_id)
        _clear_pending(root, project_id, session, operation_id, snapshot, expected_version, revision)
        return dict(response, status=outcome.status, code="ok", stage="complete", retryable=False,
                    snapshot=saved, current_version=outcome.version_token)
    except PendingReviewConflict:
        return dict(response, status="conflict", code="operation_payload_mismatch")
    except (FirebaseRequestError, ValueError, OSError) as error:
        code = "local_storage_failure" if isinstance(error, OSError) else _error_code(error)
        return dict(response, code=code, status="rejected" if code in
                    {"invalid_input", "source_mismatch", "unsupported_frame"} else "failed")


def _clear_pending(root, project_id, session, operation_id, snapshot, expected_version, revision):
    try:
        forget_review(root, project_id, session, snapshot, expected_version, operation_id, revision)
    except (FirebaseRequestError, LocalStorageError):
        logger.warning("review_pending_cleanup_failed operation=%s", operation_id)


def retry_review(root, project_id, session, operation_id):
    """Retry a persisted request and clear it only after confirmed success."""
    pending = get_pending_review(root, project_id, session, operation_id)
    outcome = _retry_review(root, project_id, session, operation_id)
    if outcome.status in ("saved", "reused"):
        _clear_pending(root, project_id, session, operation_id, pending.snapshot,
                       pending.expected_version, pending.revision)
    return outcome


def _version_page(path, session, ref, page_token):
    if not isinstance(page_token, str) or len(page_token) > 4096:
        raise ValueError("페이지 정보가 올바르지 않습니다.")
    url = "https://firestore.googleapis.com/v1/" + quote(path, safe="/()")
    query = urlencode({"pageSize": 50, "orderBy": "revision desc", "pageToken": page_token})
    response = request_json(Request(url + "/versions?" + query,
                                   headers={"Authorization": f"Bearer {session.id_token}"}))
    documents, token = response.get("documents", []), response.get("nextPageToken", "")
    if not isinstance(documents, list) or not isinstance(token, str) or (token and token == page_token):
        raise FirebaseRequestError()
    versions = []
    for document in documents:
        if not isinstance(document, dict) or not isinstance(document.get("name"), str):
            raise FirebaseRequestError()
        operation_id = _id(document["name"].rsplit("/", 1)[1])
        versions.append(_entry(document, path + "/versions/" + operation_id, ref))
    return versions, token


def list_review_versions(project_id, session, source_ref, review_id, page_token=""):
    result = dict(status="failed", code="remote_failure", versions=[], next_page_token="")
    try:
        path = _head(project_id, session, review_id)
        ref = _validate_ref(project_id, session, source_ref, allow_multiframe=_default_dicom_frame_reader() is not None)
        head = _optional_document(path, session)
        if head is None:
            return dict(result, status="not_found", code="not_found")
        _entry(head, path, ref)
        versions, token = _version_page(path, session, ref, page_token)
        return dict(result, status="ok", code="ok", versions=versions, next_page_token=token)
    except (FirebaseRequestError, ValueError) as error:
        return dict(result, code=_error_code(error))


def load_review(project_id, session, root, source_ref, review_id, revision=None, *, frame_reader=None):
    result = dict(status="failed", code="remote_failure", snapshot=None, source=None, processing_record=None)
    try:
        if revision is not None and (type(revision) is not int or revision < 1):
            raise ValueError("버전 번호가 올바르지 않습니다.")
        path = _head(project_id, session, review_id)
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
                versions, token = _version_page(path, session, ref, token)
                snapshot = next((item for item in versions if item["revision"] == revision), None)
                if snapshot is not None:
                    break
                if not token:
                    return dict(result, status="not_found", code="not_found")
                if token in seen:
                    raise FirebaseRequestError()
                seen.add(token)
        try:
            source, _ = open_review_source(project_id, session, root, ref, frame_reader=frame_reader)
        except FirebaseRequestError as error:
            if error.status == 404:
                return dict(result, code="original_unavailable")
            raise
        try:
            processing = load_processing_result(root, session, source, snapshot["processing"])
        except LocalStorageError:
            return dict(result, code="result_unavailable")
        return dict(result, status="ok", code="ok", snapshot=snapshot, source=source, processing_record=processing)
    except (FirebaseRequestError, ValueError) as error:
        return dict(result, code=_error_code(error))
