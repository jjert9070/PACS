"""Build a panorama from a synthetic jaw with known teeth and report the mapping error (#81).

Run from the repository root: uv run --locked python experiments/dental_cpr_example.py OUTPUT_FOLDER
The jaw is drawn from formulas. It shows that the code runs; it says nothing about clinical accuracy.
"""

import json
import math
from pathlib import Path
import sys
import time

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from plugins.dental_panorama.cpr import ArchSpec, build_panorama  # noqa: E402
from tests.dental_fixtures import volume  # noqa: E402

RADIUS, TEETH, MISSING, STEP = 22.0, 14, 4, 0.2


def arch_point(angle, radius=RADIUS, z=0.0):
    return (radius * math.sin(angle), -radius * math.cos(angle), z)


def jaw(shape=(120, 200, 260), spacing=0.25):
    origin = (-(shape[2] - 1) / 2 * spacing, -29.0, -(shape[0] - 1) / 2 * spacing)
    z, y, x = np.ogrid[tuple(slice(n) for n in shape)]
    x, y, z = x * spacing + origin[0], y * spacing + origin[1], z * spacing + origin[2]
    radius, angle = np.hypot(x, y), np.arctan2(x, -y)
    voxels = np.where((abs(radius - RADIUS) < 5) & (z < -4) & (abs(angle) < 1.5), 900.0, 0.0)
    for n, centre in enumerate(np.linspace(-1.25, 1.25, TEETH)):
        if n != MISSING:
            voxels[((angle - centre) * RADIUS / 1.6) ** 2 + ((radius - RADIUS) / 2.5) ** 2 + (z / 8.0) ** 2 < 1] = 2000.0
    return volume(shape, (spacing,) * 3, origin, voxels=voxels)


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    target = jaw()
    spec = ArchSpec(tuple(arch_point(a) for a in np.linspace(-1.4, 1.4, 9)), above_mm=12.0, below_mm=12.0,
                    step_mm=STEP, thickness_mm=8.0, mode="mean")
    began = time.perf_counter()
    pano = build_panorama(target, spec)
    seconds = time.perf_counter() - began
    gap = float(np.linspace(-1.25, 1.25, TEETH)[MISSING])
    place = pano.project(arch_point(gap))
    trip = max(math.dist(pano.locate(p.row, p.col, p.depth_mm).point_lps, p.point_lps)
               for p in (pano.project(arch_point(a, RADIUS + d, z)) for a in np.linspace(-1.35, 1.35, 41)
                         for d in (-4.0, 0.0, 4.0) for z in (-8.0, 0.0, 8.0)))
    image = np.nan_to_num(pano.pixels, nan=0.0)
    Image.fromarray(np.uint8(np.clip(image / 2000.0 * 255, 0, 255))).save(folder / "panorama.png")
    print(json.dumps({"volume": list(target.voxels.shape), "panorama": list(pano.pixels.shape), "seconds": round(seconds, 2),
                      "valid_pixels": round(float(pano.mask.mean()), 4), "gap_row_col": [round(place.row, 2), round(place.col, 2)],
                      "gap_value_vs_neighbours": [round(float(pano.pixels[round(place.row), round(place.col + o)]), 1) for o in (-21, 0, 21)],
                      "round_trip_max_mm": trip, "sampling_id": pano.sampling_id}, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
