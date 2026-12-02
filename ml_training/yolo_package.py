"""YOLO-World candidate handoff, separate from the Faster R-CNN loader and PACS Core."""

import json
from pathlib import Path

import torch
import ultralytics
from ultralytics import YOLO, YOLOWorld
from ultralytics.nn.tasks import WorldModel
from ultralytics.utils import YAML, DEFAULT_CFG_DICT

from ml_training.evaluate_ensemble import file_sha


def architecture():
    path = Path(ultralytics.__file__).parent / "cfg/models/v8/yolov8-worldv2.yaml"
    cfg = YAML.load(path)
    cfg.update(nc=1, scale="m", channels=3)
    return path, cfg


def export(weights, expected_sha, out):
    if file_sha(weights) != expected_sha:
        raise ValueError("trusted source checkpoint hash mismatch")
    if (out / "run.json").exists():
        raise ValueError("package already exists; do not overwrite")
    out.mkdir(parents=True, exist_ok=True)
    source = YOLO(
        str(weights)
    )  # Only the locally trained checkpoint with the verified SHA is deserialized.
    if not isinstance(source.model, WorldModel) or source.names != {
        0: "edentulous_region"
    }:
        raise ValueError("not the selected single-class World model")
    state = {
        key: value.detach().cpu().float()
        if value.is_floating_point()
        else value.detach().cpu()
        for key, value in source.model.state_dict().items()
    }
    text = source.model.txt_feats.detach().cpu().float()
    if text.shape != (1, 1, 512) or not torch.isfinite(text).all():
        raise ValueError("invalid class text features")
    torch.save(state, out / "model.pt")
    torch.save(text, out / "text_features.pt")
    config_path, _ = architecture()
    hashes = {name: file_sha(out / name) for name in ("model.pt", "text_features.pt")}
    record = {
        "schema": "dental_yoloworld_candidate_v1",
        "architecture": "yolov8m-worldv2",
        "model_version": f"yoloworld-m-{hashes['model.pt'][:12]}-t{hashes['text_features.pt'][:8]}",
        "source_checkpoint_sha256": expected_sha,
        "weights_sha256": hashes["model.pt"],
        "text_features_sha256": hashes["text_features.pt"],
        "architecture_yaml_sha256": file_sha(config_path),
        "torch": torch.__version__,
        "ultralytics": ultralytics.__version__,
        "names": {"0": "edentulous_region"},
        "imgsz": 640,
        "score": 0.4,
        "nms_iou": 0.7,
        "preprocessing": "axial_mean2_p1_p99.9_u8_v1",
        "channel_handling": "RGB PNG of k-1,k,k+1, file predictor reads BGR and internally converts to RGB",
        "status": "YOLO candidate; not Faster R-CNN compatible; team integration agreement pending",
    }
    (out / "run.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def load(out):
    record = json.loads((out / "run.json").read_text())
    config_path, cfg = architecture()
    if (
        record["schema"] != "dental_yoloworld_candidate_v1"
        or record["architecture"] != "yolov8m-worldv2"
        or record["architecture_yaml_sha256"] != file_sha(config_path)
        or record["ultralytics"] != ultralytics.__version__
    ):
        raise ValueError("candidate schema or architecture environment mismatch")
    for name, key in (
        ("model.pt", "weights_sha256"),
        ("text_features.pt", "text_features_sha256"),
    ):
        if file_sha(out / name) != record[key]:
            raise ValueError("package file hash mismatch")
    expected_version = f"yoloworld-m-{record['weights_sha256'][:12]}-t{record['text_features_sha256'][:8]}"
    if record["model_version"] != expected_version:
        raise ValueError("model version does not match weights and text features")
    if (
        record["imgsz"] != 640
        or record["score"] != 0.4
        or record["nms_iou"] != 0.7
        or record["names"] != {"0": "edentulous_region"}
        or record["preprocessing"] != "axial_mean2_p1_p99.9_u8_v1"
    ):
        raise ValueError("candidate inference protocol changed")
    model = WorldModel(cfg, ch=3, nc=1, verbose=False).cpu().float()
    model.load_state_dict(
        torch.load(out / "model.pt", weights_only=True, map_location="cpu"), strict=True
    )
    text = torch.load(out / "text_features.pt", weights_only=True, map_location="cpu")
    if text.shape != (1, 1, 512) or not torch.isfinite(text).all():
        raise ValueError("invalid offline text features")
    model.txt_feats = text.float()
    model.names = {0: "edentulous_region"}
    model.args = {**DEFAULT_CFG_DICT, "task": "detect", "imgsz": 640}
    model.eval()
    wrapper = YOLOWorld(str(config_path), verbose=False)
    wrapper.model = model
    wrapper.overrides.update(task="detect", imgsz=640)
    return wrapper, record


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    args = parser.parse_args()
    if not args.image.is_file():
        raise ValueError("a local input image is required")
    if args.device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA explicitly requested but unavailable")
    model, record = load(args.package)
    result = model.predict(
        str(args.image),
        device="cpu" if args.device == "cpu" else 0,
        imgsz=640,
        rect=False,
        conf=0.4,
        iou=0.7,
        max_det=300,
        verbose=False,
    )[0]
    print(
        json.dumps(
            {
                "model_version": record["model_version"],
                "pixel_edge_boxes_xyxy_score": [
                    [*box, float(score)]
                    for box, score in zip(
                        result.boxes.xyxy.cpu().tolist(),
                        result.boxes.conf.cpu().tolist(),
                        strict=True,
                    )
                ],
            },
            allow_nan=False,
        )
    )
