"""#113 B6.3: the runtime path with the real Faster R-CNN and YOLO-World weights. Counts and differences only.

uv run --locked python -m verification.dental.runtime_real_check ARCHIVE LISTING OUT.json \
    FRCNN_DIR FRCNN_ROWS.json TRAIN_ENV_PYTHON YOLO_DIR YOLO_ROWS.json YOLO_ENV_PYTHON CASE [CASE...]
For each model and case, the PACS volume goes through build_runtime -> RuntimeDetector -> workers/ processes and is
compared with the model owner's recorded rows (Faster R-CNN: ml_training/detect.py, YOLO-World: C's handoff).
Then: the cache answers without a new process, a too-short limit is a timeout and leaves no process behind, an answer
for other originals is refused, broken weights or environments are refused before running, and manual measurement
still works after a failure. Volumes are the factor-2 working copies PACS can open, so FACTOR is 1.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np

from ml_training.archive import Archive
from ml_training.predictions import findings_from_rows
from ml_training.prepare import load_case
from plugins.contracts import volume_snapshot_id
from plugins.dental_measurement import plugin
from plugins.dental_measurement.detector import DetectorUnavailable
from plugins.dental_measurement.runtime import RuntimeDetector
from plugins.dental_measurement.worker import WorkerSettings, build_runtime


def code(call):
    try:
        call()
    except DetectorUnavailable as error:
        return error.code
    return "ok"


def stray_workers() -> int:
    """Worker processes still alive (Windows), to show a timeout leaves nothing behind."""
    query = ("(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object CommandLine -like "
             "'*workers*dental_*' | Measure-Object).Count")
    answer = subprocess.run(["powershell", "-NoProfile", "-Command", query], capture_output=True, text=True)
    return int(answer.stdout.strip() or 0)


def compare(served, reference):
    key = lambda f: tuple(np.round(f.center_mm, 1))  # noqa: E731
    a, b = sorted(served, key=key), sorted(reference, key=key)
    row = {"served": len(a), "reference": len(b)}
    if len(a) == len(b) and a:
        row["max_center_mm"] = max(float(np.abs(np.subtract(x.center_mm, y.center_mm)).max()) for x, y in zip(a, b))
        row["max_size_mm"] = max(float(np.abs(np.subtract(x.size_mm, y.size_mm)).max()) for x, y in zip(a, b))
        row["max_score"] = max(abs(x.detector_score - y.detector_score) for x, y in zip(a, b))
    return row


def main(archive_path, listing, out, frcnn_dir, frcnn_rows, train_python, yolo_dir, yolo_rows, yolo_python, *cases):
    archive = Archive(Path(archive_path), Path(listing))
    models = {
        "faster_rcnn": (Path(frcnn_dir), Path(frcnn_rows), Path(train_python)),
        "yolo_world": (Path(yolo_dir), Path(yolo_rows), Path(yolo_python)),
    }
    volumes = {case: load_case(archive, case, 2).volume for case in cases}
    report = {"cases": list(cases), "models": {}}
    for name, (folder, rows_file, python) in models.items():
        record = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        cutoff = float(record.get("score", 0.3))
        reference = json.loads(rows_file.read_text(encoding="utf-8"))
        detector = build_runtime(WorkerSettings(folder, python, factor=1, min_score=0.3, timeout_s=1800))
        result = {"model_version": record["model_version"], "score": cutoff, "per_case": []}
        for case, volume in volumes.items():
            item = reference["cases"][case]
            if item["snapshot"] != volume_snapshot_id(volume):
                raise SystemExit(f"{name} {case}: reference rows belong to other originals")
            began = time.perf_counter()
            served = detector.detect(volume)
            first = time.perf_counter() - began
            began = time.perf_counter()
            again = detector.detect(volume)
            cached = time.perf_counter() - began
            expected = findings_from_rows(item["rows"], volume, 1, record["model_version"], cutoff)
            result["per_case"].append({"case": case, "seconds": round(first, 1), "cached_seconds": round(cached, 3),
                                       "cache_same": again == served, **compare(served, expected)})
            print(name, json.dumps(result["per_case"][-1]), flush=True)
        one, other = list(volumes.values())[:2]
        answer_for_one = json.loads(json.dumps({"schema": "dental_predictions_v1", "model_version": record["model_version"],
                                                "preprocessing_version": record["preprocessing"],
                                                "source_snapshot_id": volume_snapshot_id(one),
                                                "findings": [f.to_dict() for f in detector.detect(one)]}))

        class Replay:
            def infer(self, volume, model):
                return answer_for_one

        card = detector._model           # the same checked model card
        result["other_originals_refused"] = code(lambda: RuntimeDetector(Replay(), card).detect(other))
        short = build_runtime(WorkerSettings(folder, python, factor=1, timeout_s=2))
        began = time.perf_counter()
        result["short_limit"] = code(lambda: short.detect(other))
        result["short_limit_seconds"] = round(time.perf_counter() - began, 1)
        time.sleep(3)
        result["stray_processes_after_timeout"] = stray_workers()
        result["missing_environment"] = code(lambda: build_runtime(WorkerSettings(folder, folder / "none.exe")))
        with TemporaryDirectory() as temp:
            copy = Path(temp) / "model"
            shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("predictions", "*rows.json", "*.patch"))
            with (copy / "model.pt").open("r+b") as weights:
                weights.seek(1000)
                weights.write(b"\x00\x01\x02\x03")
            broken = build_runtime(WorkerSettings(copy, python, factor=1, timeout_s=60))
            result["changed_weights"] = code(lambda: broken.detect(one))
        box = {"center_mm": list(one.affine()[:3] @ [5, 20, 20, 1]), "size_mm": [4.0, 3.0, 5.0],
               "axes_lps": [list(one.row_direction), list(one.column_direction), list(one.normal)]}
        result["manual_after_failure"] = plugin.describe(one, plugin.manual_findings(one, [box]))[0][
            "measurement"]["axis_lengths_mm"]
        report["models"][name] = result
        print(name, json.dumps({k: v for k, v in result.items() if k != "per_case"}), flush=True)
    Path(out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
