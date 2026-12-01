"""Write docs/handoff/b-dental-contract-examples.json so C can build against fixed results (#81, #82).

Run from the repository root: uv run --locked python experiments/dental_examples.py
"""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from plugins.contracts import ContractError, OrientedBox, SpatialFinding  # noqa: E402
from plugins.dental_measurement.measurement import measure  # noqa: E402
from tests.dental_fixtures import BOX, IDENTITY, finding  # noqa: E402

OUTPUT = ROOT / "docs" / "handoff" / "b-dental-contract-examples.json"
PLAIN = OrientedBox((0.0, 0.0, 0.0), (8.0, 6.0, 10.0), IDENTITY)


def rejected(**changes):
    data = {**finding(PLAIN).to_dict(), **changes}
    try:
        SpatialFinding.from_dict(data)
    except ContractError as error:
        return {"changes": changes, "code": error.code, "message": str(error)}
    raise AssertionError("expected a rejection")


def render() -> str:
    accepted = (finding(PLAIN, finding_id="syn-manual"),
                finding(BOX, finding_id="syn-expert", source="expert_label"),
                finding(BOX, finding_id="syn-ai-mock", source="ai_prediction", model_version="MOCK-not-a-model",
                        detector_score=0.5, region=None))
    data = {
        "note": "SYNTHETIC. No patient data; the AI item is a mock for integration tests, not a model output.",
        "accepted": [{"finding": item.to_dict(), "measurement": measure(item).to_dict()} for item in accepted],
        "rejected": [rejected(size_mm=[8, 6, 0]), rejected(axes_lps=[[1, 0, 0], [1, 0, 0], [0, 0, 1]]),
                     rejected(coordinate_system="RAS"), rejected(source="expert_label", detector_score=0.9),
                     rejected(source="ai_prediction"), rejected(schema_version=2)],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(OUTPUT)
