"""Check in a browser that MPR panes agree with their R/L/A/P/S/I letters and that the crosshair meets the image.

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


def crosshair(page, pane):
    """Distance in px from the block centre to each drawn line, and each line's clockwise turn in degrees."""
    cell = page.locator(".mpr-cell").nth(pane)
    assert cell.evaluate("e => e.scrollTop === 0 && e.scrollLeft === 0")
    image = np.array(Image.open(BytesIO(cell.screenshot())).convert("RGB"), float)
    image = image[40:-60, 40:-40]
    red, green, blue = image.transpose(2, 0, 1)
    rows, cols = np.nonzero(image.min(2) > 100)
    middle = np.array([cols.mean(), rows.mean()])
    result = []
    for mask, rest in ((blue - green > 20, 90), (red - blue > 20, 0)):      # purple vertical, amber horizontal
        line = np.column_stack(np.nonzero(mask))[:, ::-1].astype(float)
        assert len(line) > 100, f"pane {pane}: crosshair line not visible"
        centre = line.mean(0)
        direction = np.linalg.svd(line - centre, full_matrices=False)[2][0]
        x, y = middle - centre
        distance = abs(x * direction[1] - y * direction[0])
        turn = (np.degrees(np.arctan2(direction[1], direction[0])) - rest + 90) % 180 - 90
        result += [round(float(distance), 1), round(float(turn), 1)]
    return result


def expect_crosshair(page, what, degrees=0, panes=(0, 1, 2)):
    page.wait_for_timeout(1200)
    seen = [crosshair(page, pane) for pane in panes]
    print(what, "(px, deg, px, deg):", seen)
    for near_v, turn_v, near_h, turn_h in seen:
        assert max(near_v, near_h) < 5, "The crosshair misses the block"
        assert max(abs(turn_v - degrees), abs(turn_h - degrees)) < 1, "The crosshair and the image turn differently"


def image_turn(page, pane):
    image = np.array(Image.open(BytesIO(page.locator(".mpr-cell").nth(pane).locator("canvas").screenshot())).convert("L"), float)
    rows, cols = np.nonzero(image[40:-60, 40:-40] > 100)
    return np.degrees(np.arctan2(rows.mean() + 40 - image.shape[0] / 2, cols.mean() + 40 - image.shape[1] / 2))


def block_pixels(page, pane):
    image = np.array(Image.open(BytesIO(page.locator(".mpr-cell").nth(pane).locator("canvas").screenshot())).convert("L"))
    return int((image[40:-60, 40:-40] > 100).sum())


def main():
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture, sync_playwright() as playwright, \
            patch.object(dental, "jaw", corner_block):
        block = dental.register_jaw(fixture)
        k, i, j = (np.array(dental.SHAPE) * (0.75, 0.25, 0.25)).astype(int)
        target = [float(v) for v in block.affine()[:3] @ [k, i, j, 1]]
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        errors: list[str] = []
        with dental.serve(dist, fixture, ()) as url:
            page = browser.new_context(viewport={"width": 1440, "height": 950}).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            dental.open_volume(page, url)
            for pane, value in enumerate(target):
                page.locator(".mpr-cell").nth(pane).locator("input[type=range]").fill(str(round(value, 1)))
            page.wait_for_timeout(1500)
            expect_crosshair(page, "at rest")
            toggle = page.get_by_role("button", name="교차선 ON")
            toggle.click()
            seen = [brightest_side(page, pane) for pane in range(3)]
            before = [image_turn(page, pane) for pane in range(3)]
            slider = page.get_by_label("Oblique 교차선 회전 각도")
            slider.fill("30")
            page.wait_for_timeout(1000)
            turned = [float((image_turn(page, n) - before[n] + 180) % 360 - 180) for n in range(3)]
            print("sagittal, coronal, axial:", seen, "image turn at +30:", [round(t, 1) for t in turned])
            page.get_by_role("button", name="교차선 OFF").click()
            expect_crosshair(page, "turned +30", 30)
            slider.fill("-45")
            expect_crosshair(page, "turned -45", -45)
            page.get_by_label("3D 렌더링 프리셋").select_option("ct_soft")      # rebuilds the scene
            expect_crosshair(page, "turned -45, scene rebuilt", -45)
            slider.fill("0")
            page.wait_for_timeout(800)
            size = block_pixels(page, 2)
            page.get_by_role("button", name="확대").first.click()
            box = page.locator(".mpr-cell").nth(2).bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 - 60, steps=4)
            page.mouse.up()
            expect_crosshair(page, "axial zoomed", 0, (2,))
            grown = block_pixels(page, 2) / size
            print("axial block area after zoom: x%.2f" % grown)
            assert grown > 1.2, "The zoom did not change the image"
            page.set_viewport_size({"width": 1180, "height": 820})
            expect_crosshair(page, "window resized")
        browser.close()
    assert seen == [("A", "S"), ("R", "S"), ("R", "A")], "An MPR pane is mirrored against its letters"
    assert all(abs(t - 30) < 2 for t in turned), "The panes do not turn the same way"
    assert not errors, errors
    print("MPR orientation and crosshair smoke passed.")


if __name__ == "__main__":
    main()
