"""A's pane state and immutable review submissions, independent of Streamlit."""

from copy import deepcopy
from dataclasses import fields, replace
from hashlib import sha256
import json
from uuid import uuid4

from src.pacs.domains.study.case_records import ProcessingRecord
from src.pacs.domains.imaging.roi import COORDINATE_SYSTEM, compare_roi, validate_roi
from src.pacs.shared.viewer_core import VIEW_DEFAULTS, ViewTransform, viewport_box


VIEW = {key.removeprefix("viewer_"): value for key, value in VIEW_DEFAULTS.items()}


def make_source_ref(project_id, session, source, context):
    required = ("issuer", "patient_id", "study_id", "series_id", "object_id", "source_id", "frame_index")
    if (not isinstance(context, dict) or any(key not in context for key in required)
            or any(not isinstance(context[key], str) or not context[key] for key in required[:-1])
            or context["source_id"] != source.source_id
            or sha256(source.original_bytes).hexdigest() != source.source_id
            or type(context["frame_index"]) is not int or context["frame_index"] != 0):
        raise ValueError("검사에 등록되고 확인된 원본을 먼저 여세요.")
    return dict(schema="pacs_source_ref_v1", owner_uid=session.uid, project_id=project_id,
                patient_issuer=context["issuer"], patient_id=context["patient_id"],
                study_id=context["study_id"], series_id=context["series_id"], object_id=context["object_id"],
                source_id=source.source_id, file_format=source.file_format, frame_index=0,
                width=source.image.width, height=source.image.height, coordinate_space=COORDINATE_SYSTEM)


def same_patient(first, second):
    keys = ("owner_uid", "project_id", "patient_issuer", "patient_id")
    return all(first[key] == second[key] for key in keys)


def draft(pane):
    return dict(schema="pacs_review_v1", review_id=pane["review_id"], source_ref=deepcopy(pane["ref"]),
                annotations=deepcopy(pane["annotations"]), roi=deepcopy(pane["roi"]),
                roi_statistics=deepcopy(pane["roi_statistics"]), processing=pane["processing"],
                display_mapping=deepcopy(pane["mapping"]))


def fingerprint(value):
    value = deepcopy(value)
    record = value["processing"]
    if record is not None:
        value["processing"] = dict(source_id=record.source_id, algorithm_id=record.algorithm_id,
                algorithm_version=record.algorithm_version, parameters=record.parameters,
                roi=record.roi, statistics=record.statistics, environment=getattr(record, "environment", None),
                pixels=sha256(record.result.tobytes()).hexdigest(), size=record.result.size, mode=record.result.mode)
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def new_pane(source, ref, context, mapping=None, metadata=None):
    pane = dict(source=source, ref=deepcopy(ref), context=deepcopy(context), mapping=deepcopy(mapping),
                metadata=deepcopy(metadata), view=dict(VIEW), view_revision=0,
                annotations=[], selected_annotation=None, roi=None, roi_statistics=None, processing=None,
                review_id=uuid4().hex, expected_version=None, saved_revision=0, pending=None,
                save_result=None, versions=None, latest=None, load_error=None, event_id=None,
                tool="select", presentation="원본", processing_input={"algorithm": "가우시안", "value": 1.0})
    pane["baseline"] = fingerprint(draft(pane))
    return pane


def dirty(pane):
    return bool(pane and (pane.get("pending") or fingerprint(draft(pane)) != pane["baseline"]))


def transform(pane):
    view = pane["view"]
    return ViewTransform(viewport_box(pane["source"].image.size, view["zoom"], view["x"], view["y"]),
                         view["turns"], view["flip_horizontal"], view["flip_vertical"])


def change_view(pane, **changes):
    if any(pane["view"].get(key) != value for key, value in changes.items()):
        pane["view"].update(changes)
        pane["view_revision"] += 1


def set_roi(pane, bounds):
    bounds = None if bounds is None else list(validate_roi(bounds, pane["source"].image.size))
    pane["roi"] = bounds
    statistics = None
    if bounds is not None:
        record = pane["processing"]
        statistics = compare_roi(pane["source"].image, record.result if record else None, bounds)
        statistics["source_id"] = pane["ref"]["source_id"]
    pane["roi_statistics"] = statistics
    if pane["processing"] is not None:
        pane["processing"] = replace(pane["processing"], roi=tuple(bounds) if bounds else None,
                                     statistics=deepcopy(statistics) if statistics else {})


def processing_record(pane, algorithm_id, version, parameters, result, environment):
    extra = {"environment": environment} if "environment" in {f.name for f in fields(ProcessingRecord)} else {}
    pane["processing"] = ProcessingRecord(pane["ref"]["source_id"], algorithm_id, version,
                                         deepcopy(parameters), result.copy(), **extra)
    set_roi(pane, pane["roi"])


def freeze_request(pane):
    request = dict(draft=deepcopy(draft(pane)), expected_version=pane["expected_version"], operation_id=uuid4().hex)
    pane["pending"] = request
    return request


def accept_save(pane, result, request):
    pane["save_result"] = result
    if result["status"] not in {"saved", "reused"}:
        return
    saved = result["snapshot"]
    if (saved["source_ref"] != pane["ref"] or saved["review_id"] != pane["review_id"]
            or result["operation_id"] != request["operation_id"]):
        raise ValueError("저장 응답이 현재 원본과 요청을 참조하지 않습니다.")
    # An old operation receipt never rolls a newer local version back.
    if saved["revision"] >= pane["saved_revision"]:
        pane["expected_version"] = saved["version_token"]
        pane["saved_revision"] = saved["revision"]
        pane["baseline"] = fingerprint(request["draft"])
    pane["pending"] = None


def accept_load(pane, result):
    if result["status"] != "ok":
        pane["load_error"] = result.get("code", result["status"])
        return False
    saved, source = result["snapshot"], result["source"]
    if saved["source_ref"] != pane["ref"] or source.source_id != pane["ref"]["source_id"]:
        raise ValueError("재열기 결과와 현재 원본이 다릅니다.")
    pane.update(source=source, annotations=deepcopy(saved["annotations"]), roi=deepcopy(saved["roi"]),
                roi_statistics=deepcopy(saved["roi_statistics"]), processing=result["processing_record"],
                mapping=deepcopy(saved["display_mapping"]), review_id=saved["review_id"],
                expected_version=saved["version_token"], saved_revision=saved["revision"],
                pending=None, load_error=None, selected_annotation=None, event_id=None,
                save_result=None, latest=None, versions=None)
    pane["view_revision"] += 1
    pane["baseline"] = fingerprint(draft(pane))
    return True
