"""Check the two synthetic documentation examples; never reads patient files.

This is an offline example check, not a production ROI parser or Slicer review.
"""

import itertools
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2] / "docs" / "dental" / "examples"


def corners_lps(markup):
    """Only these explicit, untransformed, mm examples are supported."""
    if markup["type"] != "ROI" or markup["coordinateUnits"] != "mm":
        raise ValueError("The documentation example must be an ROI in mm")
    system = markup["coordinateSystem"]
    if system not in {"RAS", "LPS"}:
        raise ValueError("Explicit RAS or LPS coordinates are required")
    flips = (-1, -1, 1) if system == "RAS" else (1, 1, 1)
    center, size, orientation = (markup[k] for k in ("center", "size", "orientation"))
    return sorted(
        tuple(
            flips[row] * (center[row] + sum(
                orientation[3 * row + col] * signs[col] * size[col] / 2
                for col in range(3)
            ))
            for row in range(3)
        )
        for signs in itertools.product((-1, 1), repeat=3)
    )


def main():
    examples = [
        json.loads((ROOT / name).read_text(encoding="utf-8"))["markups"][0]
        for name in ("synthetic-roi-ras.mrk.json", "synthetic-roi-lps.mrk.json")
    ]
    ras, lps = (corners_lps(example) for example in examples)
    expected = sorted(itertools.product((-16.0, -4.0), (-24.0, -16.0), (22.0, 38.0)))
    if ras != lps or ras != expected:
        raise ValueError("Synthetic RAS/LPS corners disagree with the documented bounds")
    print("PASS: 8 synthetic corners agree in LPS mm; no real case or Slicer review performed")


if __name__ == "__main__":
    main()
