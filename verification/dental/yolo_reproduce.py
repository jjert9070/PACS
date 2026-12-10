"""#113 B6.1 (CT-08): reproduce C's YOLO-World test rows on B's PC, CPU only, in the separate YOLO environment.

PYTHONUTF8=1 YOLO_OFFLINE=1 YOLO_ENV_PYTHON -I verification/dental/yolo_reproduce.py PACKAGE PREPARED C_ROWS.json OUT_ROWS.json REPORT.json
- PACKAGE: the handoff folder (hashes are checked by C's loader, ml_training.yolo_package.load)
- PREPARED: npz volumes from ml_training.export_slices (axial_mean2_p1_p99.9_u8_v1)
Slices are written as RGB PNG of k-1, k, k+1 and predicted with C's settings (imgsz 640, rect False, conf 0.001,
iou 0.7, max_det 300), then converted with C's centre_rows. Only counts and differences go to the report.
"""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ml_training.train import image  # noqa: E402
from ml_training.yolo_package import load  # noqa: E402
from ml_training.yolo_rows import centre_rows  # noqa: E402
from ml_training.evaluate_ensemble import checked  # noqa: E402

SERVICE_SCORE = 0.4


def iou(a, b):
    r0, c0, r1, c1 = max(a[1], b[1]), max(a[2], b[2]), min(a[3], b[3]), min(a[4], b[4])
    inter = max(0.0, r1 - r0) * max(0.0, c1 - c0)
    area = lambda r: (r[3] - r[1]) * (r[4] - r[2])  # noqa: E731
    return inter / (area(a) + area(b) - inter) if inter else 0.0


def compare(theirs, ours, min_score=0.0):
    """Pair rows slice by slice (best IoU), then report unpaired rows and the largest differences."""
    a = [r for r in theirs if r[5] >= min_score]
    b = [r for r in ours if r[5] >= min_score]
    by_slice = {}
    for row in b:
        by_slice.setdefault(int(row[0]), []).append(row)
    paired, coordinate, score = 0, 0.0, 0.0
    for row in a:
        options = by_slice.get(int(row[0]), [])
        if not options:
            continue
        best = max(options, key=lambda r: iou(row, r))
        if iou(row, best) < 0.5:
            continue
        options.remove(best)
        paired += 1
        coordinate = max(coordinate, max(abs(x - y) for x, y in zip(row[1:5], best[1:5])))
        score = max(score, abs(row[5] - best[5]))
    return {"c_rows": len(a), "b_rows": len(b), "paired": paired, "unpaired_c": len(a) - paired,
            "unpaired_b": len(b) - paired, "max_coordinate_px": round(coordinate, 6), "max_score": round(score, 6)}


def main(package, prepared, c_rows, out_rows, report_path):
    package, prepared = Path(package), Path(prepared)
    model, record = load(package)
    reference = json.loads(Path(c_rows).read_text(encoding="utf-8"))
    if reference["model_version"] != record["model_version"]:
        raise SystemExit("C rows come from another model")
    cases, report = {}, {"model_version": record["model_version"], "device": "cpu", "per_case": []}
    began = time.perf_counter()
    for case, item in reference["cases"].items():
        with np.load(prepared / f"{case}.npz", allow_pickle=False) as data:
            voxels, snapshot = data["voxels"], str(data["snapshot"])
        if snapshot != item["snapshot"]:
            raise SystemExit(f"{case}: prepared volume is not the one C used")
        rows = []
        with TemporaryDirectory() as folder:
            for k in range(len(voxels)):
                Image.fromarray(image(voxels, k).transpose(1, 2, 0)).save(Path(folder) / f"s{k:05d}.png")
            for result in model.predict(folder, stream=True, batch=4, device="cpu", imgsz=640, rect=False,
                                        conf=0.001, iou=0.7, max_det=300, verbose=False):
                k = int(Path(result.path).stem[1:])
                height, width = result.orig_shape
                boxes = np.column_stack((result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy()))
                rows += centre_rows(checked(boxes).tolist(), k, width, height)
        cases[case] = {"snapshot": snapshot, "rows": rows}
        row = {"case": case, "slices": len(voxels), "all": compare(item["rows"], rows),
               f"score_{SERVICE_SCORE}": compare(item["rows"], rows, SERVICE_SCORE)}
        report["per_case"].append(row)
        print(json.dumps(row), flush=True)
    report["minutes"] = round((time.perf_counter() - began) / 60, 1)
    for key in ("all", f"score_{SERVICE_SCORE}"):
        report[key] = {name: (max if name.startswith("max") else sum)(r[key][name] for r in report["per_case"])
                       for name in report["per_case"][0][key]}
    Path(out_rows).write_text(json.dumps({"model_version": record["model_version"], "splits": ["test"],
                                          "preprocessing": record["preprocessing"], "cases": cases}), encoding="utf-8")
    Path(report_path).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_case"}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:6])
