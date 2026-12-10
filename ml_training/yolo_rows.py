"""Convert cached YOLO pixel-edge boxes to the existing reduced-volume centre-index rows."""

import json
from pathlib import Path

from PIL import Image

from ml_training.evaluate_ensemble import checked, dataset_fingerprint


def centre_rows(boxes, k, width, height):
    if not isinstance(k, int) or k < 0 or min(width, height) < 1:
        raise ValueError("invalid slice geometry")
    rows = []
    for x0, y0, x1, y1, confidence in checked(boxes):
        if min(x0, y0) < 0 or x1 > width or y1 > height:
            raise ValueError("YOLO box is outside its source image")
        rows.append(
            [
                k,
                float(y0 - 0.5),
                float(x0 - 0.5),
                float(y1 - 0.5),
                float(x1 - 0.5),
                float(confidence),
            ]
        )
    return rows


def convert(cache_path, data, record, destination, split="validation"):
    cache = json.loads(cache_path.read_text())
    if cache["identity"]["weights_sha256"] != record[
        "source_checkpoint_sha256"
    ] or cache["identity"]["dataset_sha256"] != dataset_fingerprint(data):
        raise ValueError("prediction cache source differs from handoff model/data")
    mapping = json.loads((data / "mapping.json").read_text())
    if split not in ("validation", "test"):
        raise ValueError("only validation/test conversion is supported")
    folder = "val" if split == "validation" else "test"
    if cache["identity"].get("split", "val") != folder:
        raise ValueError("prediction split mismatch")
    entries = (
        {
            Path(key).name + ".png": row
            for key, row in mapping.items()
            if key.startswith("val/")
        }
        if split == "validation"
        else mapping
    )
    expected = set(entries)
    if set(cache["predictions"]) != expected:
        raise ValueError("validation prediction manifest mismatch")
    cases = {}
    for name, boxes in sorted(cache["predictions"].items()):
        source = entries[name]
        with Image.open(data / "images" / folder / name) as image:
            width, height = image.size
        entry = cases.setdefault(
            source["case"], {"snapshot": source["snapshot"], "rows": []}
        )
        if entry["snapshot"] != source["snapshot"]:
            raise ValueError("mixed source snapshots")
        entry["rows"].extend(centre_rows(boxes, source["slice"], width, height))
    result = {
        "model_version": record["model_version"],
        "splits": [split],
        "preprocessing": record["preprocessing"],
        "source_checkpoint_sha256": record["source_checkpoint_sha256"],
        "conversion": "YOLO edge coordinates minus 0.5 -> existing centre-index rectangles",
        "cases": cases,
    }
    destination.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    return result
