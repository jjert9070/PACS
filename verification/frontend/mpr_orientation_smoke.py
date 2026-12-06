"""Check in a browser that MPR panes agree with their R/L/A/P/S/I letters and that the crosshair meets the image.

Run after `npm run build`:
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.frontend.mpr_orientation_smoke
"""

from io import BytesIO
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from dicom_input import read_dicom
from dicom_storage_flow import register_dicom_file
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_study
from verification.comparison_fixture import ComparisonFixture
from verification.frontend.overlay_browser_smoke import serve

STUDY, SERIES = "2.25.830001", "2.25.830002"
SHAPE, SPACING = (40, 96, 108), 0.6


def register_block(fixture):
    """One bright block at the patient's right, front and head side of a centred volume. Returns its LPS centre."""
    voxels = np.full(SHAPE, 1024, np.uint16)
    block = tuple(slice(*edge) for edge in ((25, 35), (12, 36), (13, 40)))
    voxels[block] = 2024
    z, y, x = (-(n - 1) / 2 * SPACING for n in SHAPE)
    sample = Path(__file__).resolve().parents[2] / "samples/dicom/ct_phantom.dcm"
    for k in range(SHAPE[0]):
        ds = dcmread(sample)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.SOPInstanceUID = STUDY, SERIES, f"2.25.8310{k:03d}"
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.FrameOfReferenceUID, ds.InstanceNumber = "2.25.830003", k + 1
        ds.Rows, ds.Columns = SHAPE[1:]
        ds.PixelData = voxels[k].tobytes()
        ds.PixelSpacing, ds.SliceThickness = [SPACING, SPACING], SPACING
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [x, y, z + k * SPACING]
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        raw = stream.getvalue()
        item = read_dicom("block.dcm", raw)
        selected = StudyIdentity(STUDY, PatientIdentity(item.patient_issuer, item.patient_id))
        if k == 0:
            save_study("p", fixture.session, selected)
        assert register_dicom_file("p", fixture.session, fixture.root, selected, SERIES, "block.dcm", raw).completed
    k, i, j = ((edge.start + edge.stop - 1) / 2 for edge in block)
    return x + j * SPACING, y + i * SPACING, z + k * SPACING


def open_volume(page, url, verify_native_wheel=False):
    page.goto(url)
    page.get_by_role("textbox", name="이메일").fill("owner@example.com")
    page.get_by_label("비밀번호").fill("synthetic-only")
    page.get_by_role("button", name="로그인 →").click()
    native = re.compile(r"/instances/2\.25\.8310(\d{3})/raw")
    with page.expect_response(native, timeout=30000) as original:
        page.get_by_role("row", name=re.compile(re.escape(STUDY))).get_by_role("button", name="검사 열기 →").click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
    native_frame = int(native.search(original.value.url).group(1))
    if verify_native_wheel:
        canvas = page.locator(".image-area")
        expect(canvas.locator(".viewer-mouse-hint")).to_contain_text("슬라이스 이동", timeout=30000)
        canvas.hover()
        direction = 1 if native_frame + 1 < SHAPE[0] else -1
        native_frame += direction
        with page.expect_response(re.compile(rf"/instances/2\.25\.8310{native_frame:03d}/raw"), timeout=30000):
            page.mouse.wheel(0, 120 * direction)
        expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
    page.get_by_role("button", name=re.compile("3D")).first.click()
    expect(page.locator(".mpr-cell .mpr-label").first).to_contain_text("Sagittal", timeout=60000)
    return native_frame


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
    image = np.array(Image.open(BytesIO(cell.screenshot(style=".viewer-mouse-hint { visibility: hidden; }"))).convert("RGB"), float)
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


def exercise_viewer_tools(page):
    axial = page.locator(".mpr-cell").nth(2)
    canvas = axial.locator("canvas")
    crosshair_line = axial.locator(".mpr-crosshair-v")
    before = crosshair_line.evaluate("line => parseFloat(line.style.left)")
    page.get_by_role("button", name="이동 도구", exact=True).click()
    box = canvas.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 35, y + 15, steps=4)
    page.mouse.up()
    page.wait_for_function(
        "x => Math.abs(parseFloat(document.querySelectorAll('.mpr-crosshair-v')[2].style.left) - x) < 2",
        arg=before + 35,
    )

    page.get_by_role("button", name="MPR 관심점 선택").click()
    x = crosshair_line.evaluate("line => parseFloat(line.style.left)")
    y = axial.locator(".mpr-crosshair-h").evaluate("line => parseFloat(line.style.top)")
    canvas.click(position={"x": x + 12, "y": y})
    expect(page.get_by_role("button", name="MPR 관심점 선택")).to_have_attribute("aria-pressed", "false")
    page.get_by_role("button", name="관심점 중심").click()
    expect(page.get_by_role("button", name="관심점 중심")).to_have_attribute("aria-pressed", "true")
    direction = page.get_by_label("3D 해부학 방향")
    for option in range(6):
        direction.select_option(str(option))
    volume = page.get_by_role("region", name="3D 볼륨 조작")
    volume_canvas = volume.locator("canvas")
    volume.focus()
    expect(volume).to_be_focused()
    before_rotation = volume_canvas.screenshot()
    for key in ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"):
        page.keyboard.press(key)
        after_rotation = volume_canvas.screenshot()
        assert after_rotation != before_rotation, f"3D camera did not rotate for {key}"
        before_rotation = after_rotation
    for key in ("+", "-"):
        before_zoom = volume_canvas.screenshot()
        page.keyboard.press(key)
        assert volume_canvas.screenshot() != before_zoom, f"3D zoom did not change for {key}"
    page.keyboard.press("Home")
    expect(page.get_by_role("button", name="관심점 중심")).to_have_attribute("aria-pressed", "false")
    page.get_by_role("button", name="3D 시점 초기화").click()

    pan = volume.get_by_role("button", name="3D 이동 도구")
    pan.click()
    expect(pan).to_have_attribute("aria-pressed", "true")
    before_pan = volume_canvas.screenshot()
    box = volume_canvas.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 30, y + 10, steps=4)
    page.mouse.up()
    assert volume_canvas.screenshot() != before_pan, "3D pan did not move the rendering"
    pan.click()
    page.get_by_role("button", name="3D 시점 초기화").click()
    expect(page.get_by_role("button", name="3D 절단 OFF")).not_to_be_visible()
    page.get_by_text("3D 고급 도구", exact=True).click()
    page.get_by_role("button", name="3D 절단 OFF").click()
    lower = page.get_by_label("3D 절단 X축 시작")
    lower.fill("0.1")
    page.get_by_label("3D 절단 X축 끝").fill("0.8")
    page.get_by_label("3D 절단 X축 이동").fill("0.25")
    expect(lower).to_have_value("0.25")
    page.get_by_role("button", name="절단 범위 초기화").click()
    expect(lower).to_have_value("0")
    page.get_by_label("3D 불투명도").fill("40")
    expect(page.get_by_label("3D 불투명도")).to_have_value("40")
    print("MPR pan and point pick, 3D keyboard camera, crop and opacity smoke passed.")

    def volume_luminance():
        with Image.open(BytesIO(volume_canvas.screenshot())) as rendered:
            pixels = np.asarray(rendered.convert("L"))
            height, width = pixels.shape
            return float(pixels[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4].mean())

    page.get_by_role("button", name="3D 절단 ON").click()
    page.get_by_label("3D 불투명도").fill("100")
    preset = page.get_by_label("3D 렌더링 프리셋")
    preset.select_option("default")
    expect(volume.get_by_text("3D Volume (Full)", exact=True)).to_be_visible()
    slab = page.get_by_label("Thick-Slab MPR 투영 방식")
    slab.select_option("mip")
    page.get_by_role("button", name="3D 가위 OFF").click()
    page.get_by_role("button", name="3D 시점 초기화").click()
    axial_before_cut = canvas.screenshot()
    original = volume_luminance()
    overlay = page.get_by_label("3D 볼륨 가위 자유곡선 영역")
    rect = overlay.bounding_box()
    x, y, width, height = (rect[key] for key in ("x", "y", "width", "height"))
    page.mouse.move(x + 5, y + 5)
    page.mouse.down()
    for px, py in ((width - 5, 5), (width - 5, height - 5), (5, height - 5), (5, 5)):
        page.mouse.move(x + px, y + py, steps=5)
    page.mouse.up()
    restore = page.get_by_role("button", name="가위 복원")
    expect(restore).to_be_visible()
    assert canvas.screenshot() == axial_before_cut, "3D cut changed the Axial Slab image"

    cut = volume_luminance()
    assert cut < original, f"3D scissors did not clear voxels ({original} to {cut})"
    tolerance = (original - cut) * 0.1
    slab.select_option("aip")
    volume.focus()
    page.keyboard.press("Home")
    after_slab = volume_luminance()
    assert abs(after_slab - cut) <= tolerance, (
        f"Changing the slab altered 3D voxels ({cut} to {after_slab})"
    )
    preset.select_option("ct_soft")
    expect(volume.get_by_text("3D Volume (CT-Soft)", exact=True)).to_be_visible()
    preset.select_option("default")
    expect(volume.get_by_text("3D Volume (Full)", exact=True)).to_be_visible()
    page.get_by_role("button", name="3D 시점 초기화").click()
    after_preset = volume_luminance()
    assert abs(after_preset - cut) <= tolerance, (
        f"Changing the preset altered 3D voxels ({cut} to {after_preset}, original {original})"
    )
    restore.click()
    restored = volume_luminance()
    assert abs(restored - original) <= tolerance, f"Restoring scissors produced {restored}, expected {original}"
    print("3D scissors are independent of Axial Slab and survive a 3D preset change.")


def main():
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture, sync_playwright() as playwright:
        target = register_block(fixture)
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        errors: list[str] = []
        with serve(dist, fixture) as url:
            page = browser.new_context(viewport={"width": 1440, "height": 950}).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            native_frame = open_volume(page, url, verify_native_wheel=True)
            initial_axial = page.locator(".mpr-cell").nth(2).locator("input[type=range]")
            expected_z = (native_frame - (SHAPE[0] - 1) / 2) * SPACING
            assert abs(float(initial_axial.input_value()) - expected_z) < 0.11
            page.get_by_title("보기 초기화 (0)", exact=True).click()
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
            exercise_viewer_tools(page)
            page.set_viewport_size({"width": 900, "height": 760})
            pan3d = page.get_by_role("button", name="3D 이동 도구")
            pan3d.scroll_into_view_if_needed()
            expect(pan3d).to_be_visible()
            pan3d.focus()
            expect(pan3d).to_be_focused()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Narrow viewer overflows horizontally"
            axial = page.locator(".mpr-cell").nth(2)
            slider = axial.locator("input[type=range]")
            slider.fill("0")
            mid = float(slider.input_value())
            axial.locator("canvas").hover()
            expect(axial.locator(".viewer-mouse-hint")).to_have_css("opacity", "1")
            page.mouse.wheel(0, 120)
            page.wait_for_function(
                "value => Number(document.querySelectorAll('.mpr-cell input[type=range]')[2].value) > value",
                arg=mid,
            )
            displayed = float(slider.input_value())
            k = round((displayed + (SHAPE[0] - 1) / 2 * SPACING) / SPACING)
            raw = re.compile(rf"/instances/2\.25\.8310{k:03d}/raw")
            with page.expect_response(raw, timeout=30000) as matched:
                page.get_by_role("button", name="MPR/3D", exact=True).click()
            assert matched.value.ok, "2D did not reopen the verified original from MPR"
            restored = page.locator(".image-area")
            expect(restored.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
            restored.hover()
            with page.expect_response(re.compile(rf"/instances/2\.25\.8310{k + 1:03d}/raw"), timeout=30000) as next_raw:
                page.mouse.wheel(0, 120)
            assert next_raw.value.ok, "2D wheel did not move to the next verified native slice"
            print("MPR wheel, native 2D return, and 2D native-stack wheel passed.")
        browser.close()
    assert seen == [("A", "S"), ("R", "S"), ("R", "A")], "An MPR pane is mirrored against its letters"
    assert all(abs(t - 30) < 2 for t in turned), "The panes do not turn the same way"
    assert not errors, errors
    print("MPR orientation and crosshair smoke passed.")


if __name__ == "__main__":
    main()
