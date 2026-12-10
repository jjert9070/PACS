"""YOLO-World step, run in the separate YOLO environment (torch + ultralytics), never in PACS Core (#113 B6.3).

python -I workers/dental_yolo_rows.py VOXELS.npz RUN_DIR OUT.json
Same interface as workers/dental_torch_rows.py. Uses C's handoff code unchanged: ml_training.yolo_package.load checks
the package hashes and builds the model offline; each slice is an RGB PNG of k-1, k, k+1 predicted with the handoff
settings (imgsz 640, rect False, conf 0.001, iou 0.7, max_det 300); ml_training.yolo_rows.centre_rows converts the
pixel-edge boxes to the existing [k,row0,col0,row1,col1,score] rows. Ultralytics is AGPL-3.0: it stays in this
separate process and environment.
"""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ml_training.evaluate_ensemble import checked  # noqa: E402
from ml_training.train import image  # noqa: E402
from ml_training.yolo_package import load  # noqa: E402
from ml_training.yolo_rows import centre_rows  # noqa: E402


def main(voxels_path, run_dir, out):
    with np.load(voxels_path, allow_pickle=False) as data:
        voxels = data["voxels"]
    if voxels.dtype != np.uint8 or voxels.ndim != 3:
        raise SystemExit("expected 3D uint8 voxels")
    model, record = load(Path(run_dir))
    rows = []
    with TemporaryDirectory() as folder:
        for k in range(len(voxels)):
            Image.fromarray(image(voxels, k).transpose(1, 2, 0)).save(Path(folder) / f"s{k:05d}.png")
        for result in model.predict(folder, stream=True, batch=4, device="cpu", imgsz=record["imgsz"], rect=False,
                                    conf=0.001, iou=record["nms_iou"], max_det=300, verbose=False):
            height, width = result.orig_shape
            boxes = np.column_stack((result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy()))
            rows += centre_rows(checked(boxes).tolist(), int(Path(result.path).stem[1:]), width, height)
    Path(out).write_text(json.dumps({"rows": rows}), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:4])
