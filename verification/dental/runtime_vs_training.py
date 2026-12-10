"""#105 BT-08: the same weights through the service path give the training environment's answer.

uv run --locked python -m verification.dental.runtime_vs_training ARCHIVE LISTING RUN_DIR DETECTIONS.json TRAIN_PYTHON OUT.json
For each case in DETECTIONS.json (made earlier by ml_training/detect.py), the PACS volume goes through
RuntimeDetector -> a subprocess in the training environment -> C's post-processing -> the strict envelope check.
Only counts and differences are written. The subprocess worker here is a test harness, not the agreed worker spec.
"""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np

from ml_training.archive import Archive
from ml_training.predictions import PREPROCESSING, findings_from_rows, to_u8
from ml_training.prepare import load_case
from plugins.contracts import volume_snapshot_id
from plugins.dental_measurement.runtime import ModelCard, RuntimeDetector

MIN_SCORE = 0.3          # the threshold fixed on validation patients (docs/dental/b-ai-protocol.md)
WORKER = Path(__file__).resolve().parents[2] / "workers" / "dental_torch_rows.py"


class SubprocessWorker:
    def __init__(self, python: Path, timeout_s: float):
        self.python, self.timeout_s, self.rows = python, timeout_s, None

    def infer(self, volume, model):
        with TemporaryDirectory() as folder:
            voxels, out = Path(folder) / "voxels.npz", Path(folder) / "rows.json"
            np.savez(voxels, voxels=to_u8(volume.voxels))
            subprocess.run([str(self.python), "-I", str(WORKER), str(voxels), str(model.weights_path), str(out)],
                           check=True, timeout=self.timeout_s, capture_output=True)
            self.rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
        findings = findings_from_rows(self.rows, volume, 1, model.model_version, MIN_SCORE)
        return {"schema": "dental_predictions_v1", "model_version": model.model_version,
                "preprocessing_version": PREPROCESSING, "source_snapshot_id": volume_snapshot_id(volume),
                "findings": [f.to_dict() for f in findings]}


def main(archive_path, listing, run_dir, detections, python, out):
    run_dir = Path(run_dir)
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    card = ModelCard(record["model_version"], record["weights_sha256"], PREPROCESSING, run_dir / "model.pt")
    data = json.loads(Path(detections).read_text(encoding="utf-8"))
    if data["model_version"] != card.model_version:
        raise SystemExit("detections come from another model")
    archive = Archive(Path(archive_path), Path(listing))
    rows = []
    for case, item in data["cases"].items():
        volume = load_case(archive, case, 2).volume
        if volume_snapshot_id(volume) != item["snapshot"]:
            raise SystemExit(f"{case}: the archive gives other originals")
        worker = SubprocessWorker(Path(python), 1800)
        began = time.perf_counter()
        served = RuntimeDetector(worker, card, timeout_s=1800).detect(volume)
        seconds = time.perf_counter() - began
        trained = findings_from_rows(item["rows"], volume, 1, card.model_version, MIN_SCORE)
        raw_a, raw_b = np.array(item["rows"], float).reshape(-1, 6), np.array(worker.rows, float).reshape(-1, 6)
        row = {"case": case, "seconds": round(seconds, 1), "raw_rows": [len(raw_a), len(raw_b)],
               "boxes": [len(trained), len(served)]}
        if raw_a.shape == raw_b.shape and len(raw_a):
            row["raw_max_abs_difference"] = float(np.abs(raw_a - raw_b).max())
        if len(trained) == len(served) and trained:
            pairs = list(zip(sorted(trained, key=lambda f: f.center_mm), sorted(served, key=lambda f: f.center_mm)))
            row["max_center_mm"] = max(float(np.abs(np.subtract(a.center_mm, b.center_mm)).max()) for a, b in pairs)
            row["max_size_mm"] = max(float(np.abs(np.subtract(a.size_mm, b.size_mm)).max()) for a, b in pairs)
            row["max_score"] = max(abs(a.detector_score - b.detector_score) for a, b in pairs)
        rows.append(row)
        print(json.dumps(row), flush=True)
    report = {"model_version": card.model_version, "weights_sha256": card.weights_sha256, "min_score": MIN_SCORE,
              "cases": len(rows), "same_box_count": sum(r["boxes"][0] == r["boxes"][1] for r in rows),
              "boxes": [sum(r["boxes"][0] for r in rows), sum(r["boxes"][1] for r in rows)],
              "max_center_mm": max((r.get("max_center_mm", 0.0) for r in rows), default=0.0),
              "max_size_mm": max((r.get("max_size_mm", 0.0) for r in rows), default=0.0),
              "max_score": max((r.get("max_score", 0.0) for r in rows), default=0.0),
              "max_raw_difference": max((r.get("raw_max_abs_difference", 0.0) for r in rows), default=0.0),
              "per_case": rows}
    Path(out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_case"}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:7])
