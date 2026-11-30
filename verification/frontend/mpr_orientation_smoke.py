"""Check in a browser that each MPR pane shows a block on the side its R/L/A/P/S/I letters say.

Run after `npm run build`:
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.frontend.mpr_orientation_smoke
"""

from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

from tests.dental_fixtures import volume
import verification.dental.dental_browser_smoke as dental
from verification.comparison_fixture import ComparisonFixture


def corner_block(shape, spacing):
    """One bright block at the patient's right, front and head side of a centred volume."""
    voxels = np.zeros(shape)
    voxels[shape[0] * 5 // 8:shape[0] * 7 // 8, shape[1] // 8:shape[1] * 3 // 8, shape[2] // 8:shape[2] * 3 // 8] = 1000.0
    return volume(shape, (spacing,) * 3, tuple(-(n - 1) / 2 * spacing for n in reversed(shape)), voxels=voxels)


def brightest_side(page, pane):
    """(horizontal letter, vertical letter) of the pane side that holds the bright block."""
    cell = page.locator(".mpr-cell").nth(pane)
    letters = {k: cell.locator(f".edge-{k}").inner_text() for k in "tblr"}
    image = np.array(Image.open(BytesIO(cell.locator(".vtk-host canvas").screenshot())).convert("L"), float)
    rows, cols = np.nonzero(image[40:-60, 40:-40] > 100)        # leave out the letters and the slider
    assert len(rows) > 500, f"pane {pane}: the block is not visible"
    height, width = image[40:-60, 40:-40].shape
    middle = image.shape[0] / 2 - 40
    return letters["l" if cols.mean() < width / 2 else "r"], letters["t" if rows.mean() < middle else "b"]


def main():
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture, sync_playwright() as playwright, \
            patch.object(dental, "jaw", corner_block):
        block = dental.register_jaw(fixture)
        k, i, j = (np.array(dental.SHAPE) * (0.75, 0.25, 0.25)).astype(int)
        target = [float(v) for v in block.affine()[:3] @ [k, i, j, 1]]
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        with dental.serve(dist, fixture, ()) as url:
            page = browser.new_context(viewport={"width": 1440, "height": 950}).new_page()
            dental.open_volume(page, url)
            page.get_by_role("button", name="교차선 ON").click()
            for pane, value in enumerate(target):
                page.locator(".mpr-cell").nth(pane).locator("input[type=range]").fill(str(round(value, 1)))
            page.wait_for_timeout(1500)
            seen = [brightest_side(page, pane) for pane in range(3)]
        browser.close()
    print("sagittal, coronal, axial:", seen)
    assert seen == [("A", "S"), ("R", "S"), ("R", "A")], "An MPR pane is mirrored against its letters"


if __name__ == "__main__":
    main()
