"""Run a saved model on prepared slices (#81). Training environment only.

python ml_training/detect.py PREPARED RUN_FOLDER OUT.json SPLIT_NAME...
"""

import hashlib
import argparse
import json
from pathlib import Path
import sys

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from train import build_model, detect, load, select_device  # noqa: E402


def main(prepared, run, out, names, device="auto"):
    record = json.loads((run / "run.json").read_text(encoding="utf-8"))
    weights = run / "model.pt"
    if hashlib.sha256(weights.read_bytes()).hexdigest() != record["weights_sha256"]:
        raise SystemExit("the weights are not the ones of this run")
    model = build_model().to(select_device(device))
    model.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    cases = {n: c for n, c in load(prepared).items() if c["split"] in names}
    if any(c["preprocessing"] != record["preprocessing"] for c in cases.values()):
        raise SystemExit("other preprocessing")
    found = {}
    for name, case in cases.items():
        found[name] = {"snapshot": case["snapshot"], "rows": detect(model, case)}
        print(name, len(found[name]["rows"]), flush=True)
    out.write_text(
        json.dumps(
            {
                "model_version": record["model_version"],
                "splits": sorted(names),
                "cases": found,
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("prepared", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("names", nargs="+")
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    args = parser.parse_args()
    main(args.prepared, args.run, args.out, set(args.names), args.device)
