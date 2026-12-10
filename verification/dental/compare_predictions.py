"""B's evaluated boxes against what the PACS adapter (C) really returns, case by case (#81, #82).

uv run --locked python -m verification.dental.compare_predictions ARCHIVE LISTING DETECTIONS.json SCORE OUT.json
Each case is registered as a local working copy and asked through the real API with the prediction file in place.
Only counts and differences are written.
"""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
import numpy as np

from api.config import ApiSettings
from api.main import create_app
from dicom_input import read_dicom
from dicom_storage_flow import register_dicom_file
from firebase_client import FirebaseRequestError
from ml_training.archive import Archive
from ml_training.predictions import findings_from_rows, write_predictions
from ml_training.prepare import load_case
from ml_training.working_copy import new_uid, working_copy
from mpr_volume import build_volume
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_patient, save_study
from plugins.contracts import volume_snapshot_id
from verification.comparison_fixture import ComparisonFixture


def one_case(archive, case, rows, version, score):
    item = load_case(archive, case, 2)
    evaluated = findings_from_rows(rows, item.volume, 1, version, score)
    alias = "WC-" + case
    files = working_copy(item, alias)
    volume = build_volume([read_dicom("x.dcm", raw) for raw in files])
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture:
        first = read_dicom("x.dcm", files[0])
        selected = StudyIdentity(new_uid(alias, "study"), PatientIdentity(first.patient_issuer, first.patient_id))
        save_patient("p", fixture.session, selected.patient)
        save_study("p", fixture.session, selected)
        for raw in files:
            assert register_dicom_file("p", fixture.session, fixture.root, selected, new_uid(alias, "series"),
                                       "x.dcm", raw).completed
        folder = Path(root) / "predictions"
        write_predictions(folder, volume, findings_from_rows(rows, volume, 1, version, score), version)

        def verify(_key, token):
            if token != fixture.session.id_token:
                raise FirebaseRequestError(401)
            return fixture.session

        client = TestClient(create_app(settings=ApiSettings(
            "p", "k", fixture.root, plugins=("dental-measurement",), dental_ai_mode="precomputed",
            dental_prediction_dir=folder), token_verifier=verify))
        began = time.perf_counter()
        answer = client.post("/api/v1/plugins/dental-measurement/analyze",
                             headers={"Authorization": "Bearer " + fixture.session.id_token},
                             json={"study_id": selected.study_id, "series_uid": new_uid(alias, "series"),
                                   "issuer": first.patient_issuer, "patient_id": first.patient_id,
                                   "request_id": "compare", "mode": "ai"})
        seconds = time.perf_counter() - began
    assert answer.status_code == 200, answer.text[:300]
    body = answer.json()
    cards = body["cards"]
    row = {"case": case, "status": body["status"], "evaluated": len(evaluated), "returned": len(cards),
           "seconds": round(seconds, 2)}
    if len(cards) == len(evaluated) and cards:
        row["largest_center_mm"] = max(float(np.abs(np.array(c["finding"]["center_mm"]) - f.center_mm).max())
                                       for c, f in zip(cards, evaluated))
        row["largest_size_mm"] = max(float(np.abs(np.array(c["finding"]["size_mm"]) - f.size_mm).max())
                                     for c, f in zip(cards, evaluated))
        row["largest_score"] = max(abs(c["finding"]["detector_score"] - f.detector_score) for c, f in zip(cards, evaluated))
    row["all_real"] = all(not c["simulated"] and c["finding"]["model_version"] == version for c in cards)
    row["no_error_range"] = all(c["measurement"]["error_mm"] is None for c in cards)
    row["bound_to_opened_originals"] = body["source"]["source_snapshot_id"] == volume_snapshot_id(volume) and all(
        c["finding"]["source_snapshot_id"] == volume_snapshot_id(volume) for c in cards)
    return row


def main(archive_path, listing, detections, score, out):
    archive = Archive(Path(archive_path), Path(listing))
    data = json.loads(Path(detections).read_text(encoding="utf-8"))
    rows = [one_case(archive, case, deepcopy(item["rows"]), data["model_version"], float(score))
            for case, item in data["cases"].items()]
    agree = [r for r in rows if r["evaluated"] == r["returned"] and r.get("largest_center_mm", 0) < 1e-4
             and r.get("largest_size_mm", 0) < 1e-4 and r.get("largest_score", 0) < 1e-12
             and r["all_real"] and r["no_error_range"] and r["bound_to_opened_originals"]]
    report = {"model_version": data["model_version"], "min_score": float(score), "cases": len(rows), "agree": len(agree),
              "boxes_evaluated": sum(r["evaluated"] for r in rows), "boxes_returned": sum(r["returned"] for r in rows),
              "largest_center_mm": max((r.get("largest_center_mm", 0) for r in rows), default=0),
              "largest_size_mm": max((r.get("largest_size_mm", 0) for r in rows), default=0), "per_case": rows}
    Path(out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_case"}, indent=1))
    raise SystemExit(0 if len(agree) == len(rows) else 1)


if __name__ == "__main__":
    with patch("firebase_client.urlopen", side_effect=AssertionError("no network")):
        main(*sys.argv[1:6])
