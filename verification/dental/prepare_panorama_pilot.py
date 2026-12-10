"""Build the offline, synthetic A4.3 operator pilot as a single HTML file."""

import argparse
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image

from src.pacs.domains.imaging.mpr_volume import orthogonal_slice
from verification.dental.evaluate_panorama_navigation import build_case, build_panoramas


def encode_panel(values: np.ndarray, superior: bool) -> str:
    finite = np.nan_to_num(values, nan=0.0)
    grayscale = np.clip(finite, 0, 1700) * (255.0 / 1700)
    rgb = np.repeat(grayscale.astype(np.uint8)[..., None], 3, axis=2)
    # Resampling the upper marker mixes bright pixels with their surroundings. Do
    # not let those interpolated values acquire the lower marker's false colour.
    if superior:
        rgb[finite >= 9200] = [255, 170, 45]
    else:
        rgb[(finite >= 4600) & (finite <= 5400)] = [230, 109, 255]
    stream = BytesIO()
    Image.fromarray(rgb).save(stream, format="PNG")
    return "data:image/png;base64," + b64encode(stream.getvalue()).decode("ascii")


def generate(output: Path) -> None:
    source, marked, indices = build_case()
    panoramas = build_panoramas(source, marked, indices)
    mid = int(np.mean(indices))
    data = {
        "axial": [encode_panel(orthogonal_slice(marked, "axial", i)["pixels"], i >= mid)
                  for i in range(len(marked.voxels))],
        "cpr": [encode_panel(panorama.pixels, i == 1) for i, panorama in enumerate(panoramas)],
        "cpr_planes": list(indices),
        "mid": mid,
    }
    template = Path(__file__).with_name("panorama_pilot.html").read_text(encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace("__PACS_PILOT_DATA__", json.dumps(data, separators=(",", ":"))), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.output)
