"""Compare a candidate to the frozen World baseline at confidence 0.4, validation only."""

import json
from pathlib import Path

from PIL import Image

from ml_training.evaluate_ensemble import file_sha, dataset_fingerprint, predict_cache
from ml_training.evaluate_holdout import fixed_metrics


def compare(selection_path, data, baseline_cache, candidate, out):
    selection = json.loads(selection_path.read_text(encoding="utf-8-sig"))
    if (
        selection["confidence_threshold"] != 0.4
        or file_sha(Path(selection["weights"])) != selection["sha256"]
    ):
        raise ValueError("frozen baseline changed")
    fingerprint = dataset_fingerprint(data)
    old = json.loads(baseline_cache.read_text())
    if (
        old["identity"]["weights_sha256"] != selection["sha256"]
        or old["identity"]["dataset_sha256"] != fingerprint
    ):
        raise ValueError("baseline predictions differ from selected model/data")
    record = json.loads((candidate.parents[2] / "candidate.json").read_text())
    if (
        not record["training_completed"]
        or record["dataset_sha256"] != fingerprint
        or not record.get("positive_only")
    ):
        raise ValueError("candidate training identity mismatch")
    paths = sorted((data / "images/val").glob("*.png"))
    if not paths or set(old["predictions"]) != {p.name for p in paths}:
        raise ValueError("baseline validation set incomplete")
    targets = []
    for path in paths:
        with Image.open(path) as picture:
            width, height = picture.size
        boxes = []
        for line in (data / "labels/val" / f"{path.stem}.txt").read_text().splitlines():
            cls, x, y, w, h = map(float, line.split())
            if cls != 0:
                raise ValueError("unexpected label class")
            boxes.append(
                [
                    (x - w / 2) * width,
                    (y - h / 2) * height,
                    (x + w / 2) * width,
                    (y + h / 2) * height,
                ]
            )
        targets.append(boxes)
    out.mkdir(parents=True, exist_ok=True)
    new = predict_cache(
        candidate, data, out / "candidate-predictions.json", fingerprint
    )
    result = {
        "baseline_sha256": selection["sha256"],
        "candidate_sha256": file_sha(candidate),
        "dataset_sha256": fingerprint,
        "images": len(paths),
        "threshold": 0.4,
        "before_world": fixed_metrics(
            [old["predictions"][p.name] for p in paths], targets, 0.4
        ),
        "after_positive_only": fixed_metrics(
            [new[p.name] for p in paths], targets, 0.4
        ),
        "test_used": False,
        "selected_model_changed": False,
        "limitations": "Repeated validation with incomplete labels. Additional fine-tuning without a matched continuation control cannot isolate the effect of background exclusion. No automatic model promotion.",
    }
    (out / "before-after.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    print(json.dumps(result), flush=True)
    return result
