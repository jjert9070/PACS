"""Run in the separate training environment (torch), never in PACS Core (#105 BT-08).

python -I verification/dental/train_env_worker.py VOXELS.npz MODEL.pt OUT.json
Reads uint8 axial voxels prepared by the service, runs C's model code unchanged, writes [k,row0,col0,row1,col1,score].
"""

import json
from pathlib import Path
import sys

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml_training"))
from train import build_model, detect  # noqa: E402


def main(voxels_path, weights, out):
    with np.load(voxels_path, allow_pickle=False) as data:
        voxels = data["voxels"]
    if voxels.dtype != np.uint8 or voxels.ndim != 3:
        raise SystemExit("expected 3D uint8 voxels")
    model = build_model()
    model.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    rows = detect(model, {"voxels": voxels})
    Path(out).write_text(json.dumps({"rows": rows, "threads": torch.get_num_threads()}), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:4])
