"""Faster R-CNN step, run in the separate training environment (torch), never in PACS Core (#105 BT-08, #113).

python -I workers/dental_torch_rows.py VOXELS.npz RUN_DIR_OR_MODEL.pt OUT.json
Reads uint8 axial voxels prepared by the service, runs C's model code unchanged, writes [k,row0,col0,row1,col1,score].
Every model step keeps this interface: voxels in, rows of the reduced volume out (see workers/dental_yolo_rows.py).
"""

import json
from pathlib import Path
import sys

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ml_training"))
from train import build_model, detect  # noqa: E402


def main(voxels_path, weights, out):
    with np.load(voxels_path, allow_pickle=False) as data:
        voxels = data["voxels"]
    if voxels.dtype != np.uint8 or voxels.ndim != 3:
        raise SystemExit("expected 3D uint8 voxels")
    weights = Path(weights)
    if weights.is_dir():
        weights = weights / "model.pt"
    model = build_model()
    model.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    rows = detect(model, {"voxels": voxels})
    Path(out).write_text(json.dumps({"rows": rows, "threads": torch.get_num_threads()}), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:4])
