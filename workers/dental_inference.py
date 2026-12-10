"""Inference pipeline run as a separate process by the PACS (#105 B1.4). Not imported by Core.

python workers/dental_inference.py VOLUME.npz RUN_DIR TORCH_PYTHON FACTOR MIN_SCORE OUT.json [ROWS_SCRIPT]
1. rebuild the volume PACS opened, 2. C's preprocessing (block average FACTOR, uint8),
3. C's model in the torch environment (a second process), 4. C's 3D merge to LPS boxes,
5. write one dental_predictions_v1 envelope. PACS checks the envelope again before showing it.
Paths come from server settings only; nothing from a request reaches a command line.
"""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml_training.predictions import PREPROCESSING, findings_from_rows, reduce_volume, to_u8  # noqa: E402
from plugins.contracts import volume_snapshot_id  # noqa: E402
from plugins.dental_measurement.detector import PREDICTION_SCHEMA  # noqa: E402
from src.pacs.domains.imaging.mpr_volume import Volume  # noqa: E402

ROWS_SCRIPT = ROOT / "workers" / "dental_torch_rows.py"
# Model steps by run.json schema. Every step takes (VOXELS.npz, RUN_DIR, OUT.json) and writes {"rows": [...]}.
STEPS = {"dental_yoloworld_candidate_v1": ROOT / "workers" / "dental_yolo_rows.py"}


def model_step(record: dict) -> Path:
    return STEPS.get(record.get("schema", ""), ROWS_SCRIPT)


def load_volume(path: Path) -> Volume:
    with np.load(path, allow_pickle=False) as data:
        meta = json.loads(str(data["meta"]))
        voxels = np.array(data["voxels"], dtype=np.float64)
    voxels.setflags(write=False)
    return Volume(voxels, tuple(meta["spacing_mm"]), tuple(meta["origin_mm"]), tuple(meta["row_direction"]),
                  tuple(meta["column_direction"]), tuple(meta["normal"]), tuple(meta["source_ids"]),
                  meta["series_uid"], meta["frame_of_reference_uid"])


def main(volume_path, run_dir, torch_python, factor, min_score, out, rows_script=None):
    volume = load_volume(Path(volume_path))
    run_dir, factor, min_score = Path(run_dir), int(factor), float(min_score)
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if record.get("preprocessing", PREPROCESSING) != PREPROCESSING:
        raise SystemExit("the model was trained with other preprocessing")
    reduced = reduce_volume(volume, factor)
    with TemporaryDirectory() as folder:
        voxels, rows_out = Path(folder) / "voxels.npz", Path(folder) / "rows.json"
        np.savez(voxels, voxels=to_u8(reduced.voxels))
        subprocess.run([str(torch_python), "-I", str(rows_script or model_step(record)), str(voxels),
                        str(run_dir), str(rows_out)], check=True, capture_output=True)
        rows = json.loads(rows_out.read_text(encoding="utf-8"))["rows"]
    # A model that records its own score cutoff (YOLO-World: 0.4) is used with it; otherwise the server setting.
    cutoff = float(record.get("score", min_score))
    findings = findings_from_rows(rows, volume, factor, record["model_version"], cutoff)
    envelope = {"schema": PREDICTION_SCHEMA, "model_version": record["model_version"],
                "preprocessing_version": PREPROCESSING, "source_snapshot_id": volume_snapshot_id(volume),
                "findings": [f.to_dict() for f in findings]}
    Path(out).write_text(json.dumps(envelope), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:8])
