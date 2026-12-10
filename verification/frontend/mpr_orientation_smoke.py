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


# Same anatomy stored with rows and columns reversed (IOP -1,0,0 / 0,-1,0), so 3D letters must not follow the storage order.
FLIPPED_STUDY, FLIPPED_SERIES = "2.25.840001", "2.25.840002"


def register_block(fixture, flipped=False):
    """One bright block at the patient's right, front and head side of a centred volume. Returns its LPS centre."""
    voxels = np.full(SHAPE, 1024, np.uint16)
    block = tuple(slice(*edge) for edge in ((25, 35), (12, 36), (13, 40)))
    voxels[block] = 2024
    z, y, x = (-(n - 1) / 2 * SPACING for n in SHAPE)
    centre = tuple(c + (edge.start + edge.stop - 1) / 2 * SPACING for c, edge in zip((x, y, z), block[::-1]))
    study, series, sop = (FLIPPED_STUDY, FLIPPED_SERIES, "2.25.8410") if flipped else (STUDY, SERIES, "2.25.8310")
    sample = Path(__file__).resolve().parents[2] / "samples/dicom/ct_phantom.dcm"
    for k in range(SHAPE[0]):
        ds = dcmread(sample)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.SOPInstanceUID = study, series, f"{sop}{k:03d}"
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.FrameOfReferenceUID, ds.InstanceNumber = study + ".3", k + 1
        ds.Rows, ds.Columns = SHAPE[1:]
        ds.PixelData = (voxels[k][::-1, ::-1] if flipped else voxels[k]).copy().tobytes()
        ds.PixelSpacing, ds.SliceThickness = [SPACING, SPACING], SPACING
        ds.ImageOrientationPatient = [-1, 0, 0, 0, -1, 0] if flipped else [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [-x, -y, z + k * SPACING] if flipped else [x, y, z + k * SPACING]
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        raw = stream.getvalue()
        item = read_dicom("block.dcm", raw)
        selected = StudyIdentity(study, PatientIdentity(item.patient_issuer, item.patient_id))
        if k == 0:
            save_study("p", fixture.session, selected)
        assert register_dicom_file("p", fixture.session, fixture.root, selected, series, "block.dcm", raw).completed
    return centre


def shown_frame(page):
    """Index of the native slice shown in 2D, read from the highlighted instance card (…<SOP tail>)."""
    return int(re.search(r"8[34]10(\d{3})", page.locator(".instance-card.selected").first.inner_text()).group(1))


def wait_frame(page, frame):
    # Neighbouring slices are prefetched, so a step may not make a new network request: watch the shown slice instead.
    expect(page.locator(".instance-card.selected").first).to_contain_text(f"{frame:03d}", timeout=30000)


def open_volume(page, url, verify_native_wheel=False, study=STUDY):
    page.goto(url)
    page.get_by_role("textbox", name="이메일").fill("owner@example.com")
    page.get_by_label("비밀번호").fill("synthetic-only")
    page.get_by_role("button", name="로그인 →").click()
    native = re.compile(r"/instances/2\.25\.8[34]10(\d{3})/raw")
    with page.expect_response(native, timeout=30000) as original:
        page.get_by_role("row", name=re.compile(re.escape(study))).get_by_role("button", name="검사 열기 →").click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
    native_frame = int(native.search(original.value.url).group(1))
    if verify_native_wheel:
        canvas = page.locator(".image-area")
        expect(canvas.locator(".viewer-mouse-hint")).to_contain_text("슬라이스 이동", timeout=30000)
        canvas.hover()
        direction = 1 if native_frame + 1 < SHAPE[0] else -1
        assert shown_frame(page) == native_frame
        native_frame += direction
        page.mouse.wheel(0, 120 * direction)
        wait_frame(page, native_frame)
        expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
    page.get_by_role("button", name=re.compile("3D")).first.click()
    expect(page.locator(".mpr-cell .mpr-label").first).to_contain_text("Sagittal", timeout=60000)
    return native_frame


def select_pane(page, pane):
    """Select an MPR/3D view the way a keyboard user does; the top toolbar then shows that view's tools."""
    if pane == 3:
        page.get_by_role("region", name="3D 볼륨 조작").focus()
    else:
        page.locator(".mpr-cell").nth(pane).locator("input[type=range]").focus()
    expect(page.locator(".volume-ribbon-tools")).to_have_attribute("data-pane", str(pane))


def cube_view(page, word):
    """Turn the 3D camera with the orientation cube until the face named `word` (e.g. "앞(A)") faces the viewer."""
    cube = page.get_by_role("group", name="3D 방향 큐브와 회전 링")
    for _ in range(4):
        exact = cube.get_by_role("button", name=f"{word}에서 보기", exact=True)
        if exact.count():
            exact.click()
            page.wait_for_timeout(300)
            return
        partial = cube.locator(f'polygon[aria-label*="{word}"]')
        (partial if partial.count() else cube.locator("polygon.cube-edge")).first.click()
        page.wait_for_timeout(300)
    raise AssertionError(f"The cube never showed {word}")


def cube_label_x(page, label):
    """Horizontal screen side (-1 left, +1 right) of a cube letter, or 0 when that face is hidden."""
    letter = page.locator(f'.orientation-label[data-label="{label}"]')
    if not letter.count():
        return 0
    box, cube = letter.bounding_box(), page.locator(".orientation-cube").bounding_box()
    return 1 if box["x"] + box["width"] / 2 > cube["x"] + cube["width"] / 2 else -1


def block_side_3d(page):
    """Horizontal side (-1 left, +1 right) of the brightest 3D voxels."""
    canvas = page.get_by_role("region", name="3D 볼륨 조작").locator(".vtk-host canvas")
    image = np.array(Image.open(BytesIO(canvas.screenshot())).convert("L"), float)
    image = image[30:-40, 20:-130]                     # leave out the label, the bottom bar and the cube
    cols = np.nonzero(image > np.percentile(image, 99.5))[1]
    return -1 if cols.mean() < image.shape[1] / 2 else 1


def check_cube_letters(page):
    """The block sits at the patient's right. From the front it must appear on the screen left, under the R side."""
    select_pane(page, 3)
    page.get_by_label("3D 렌더링 프리셋").select_option("default")
    cube_view(page, "앞(A)")
    front = block_side_3d(page)
    cube_view(page, "앞(A)·오른쪽(R)")
    diagonal = (cube_label_x(page, "R"), cube_label_x(page, "A"))
    cube_view(page, "뒤(P)")
    back = block_side_3d(page)
    return front, diagonal, back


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

    select_pane(page, 2)
    page.get_by_role("button", name="관심점 선택", exact=True).click()
    x = crosshair_line.evaluate("line => parseFloat(line.style.left)")
    y = axial.locator(".mpr-crosshair-h").evaluate("line => parseFloat(line.style.top)")
    canvas.click(position={"x": x + 12, "y": y})
    expect(page.get_by_role("button", name="관심점 선택", exact=True)).to_have_attribute("aria-pressed", "false")
    select_pane(page, 3)
    page.get_by_role("button", name="관심점 중심").click()
    expect(page.get_by_role("button", name="관심점 중심")).to_have_attribute("aria-pressed", "true")
    for word in ("앞(A)", "오른쪽(R)", "뒤(P)", "왼쪽(L)", "위(S)", "아래(I)"):
        cube_view(page, word)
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
    page.get_by_title("3D 시점 초기화", exact=True).click()

    pan = page.get_by_role("button", name="3D 이동 도구")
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
    page.get_by_role("button", name="3D 회전 도구").click()
    page.get_by_title("3D 시점 초기화", exact=True).click()
    page.get_by_role("button", name="절단 범위 OFF").click()
    expect(page.get_by_label("절단 범위 좌우 시작")).to_be_visible()
    page.get_by_role("button", name="상하", exact=True).click()
    expect(page.get_by_label("절단 범위 좌우 시작")).to_have_count(0)
    page.get_by_role("button", name="좌우", exact=True).click()
    lower = page.get_by_label("절단 범위 좌우 시작")
    lower.fill("0.1")
    page.get_by_label("절단 범위 좌우 끝").fill("0.8")
    page.get_by_label("절단 범위 좌우 이동").fill("0.25")
    expect(lower).to_have_value("0.25")
    page.get_by_role("button", name="절단 범위 초기화").click()
    expect(lower).to_have_value("0")
    select_pane(page, 2)
    expect(page.get_by_role("button", name=re.compile("^절단 범위"))).to_have_count(0)
    select_pane(page, 3)
    page.get_by_label("3D 불투명도").fill("40")
    expect(page.get_by_label("3D 불투명도")).to_have_value("40")
    print("MPR pan and point pick, 3D keyboard camera, crop and opacity smoke passed.")

    def volume_luminance():
        with Image.open(BytesIO(volume_canvas.screenshot())) as rendered:
            pixels = np.asarray(rendered.convert("L"))
            height, width = pixels.shape
            return float(pixels[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4].mean())

    page.get_by_role("button", name="절단 범위 ON").click()
    page.get_by_label("3D 불투명도").fill("100")
    preset = page.get_by_label("3D 렌더링 프리셋")
    preset.select_option("default")
    expect(volume.get_by_text("3D Volume (Full)", exact=True)).to_be_visible()
    slab = page.get_by_label("Thick-Slab MPR 투영 방식")
    select_pane(page, 2)
    slab.select_option("mip")
    select_pane(page, 3)
    page.get_by_role("button", name="영역 지우기 OFF").click()
    page.get_by_title("3D 시점 초기화", exact=True).click()
    axial_before_cut = canvas.screenshot()
    original = volume_luminance()
    overlay = page.get_by_label("3D 볼륨 가위 자유곡선 영역")
    rect = overlay.bounding_box()
    pane_before_cut = volume.bounding_box()
    x, y, width, height = (rect[key] for key in ("x", "y", "width", "height"))
    page.mouse.move(x + 5, y + 5)
    page.mouse.down()
    for px, py in ((width - 5, 5), (width - 5, height - 5), (5, height - 5), (5, 5)):
        page.mouse.move(x + px, y + py, steps=5)
    page.mouse.up()
    restore = page.get_by_role("button", name="지운 영역 복원")
    expect(restore).to_be_visible()
    pane_after_cut = volume.bounding_box()
    for edge in ("y", "height"):
        assert abs(pane_before_cut[edge] - pane_after_cut[edge]) <= 1, (
            f"Showing the scissors restore button moved the volume pane: {edge} "
            f"{pane_before_cut[edge]} to {pane_after_cut[edge]}"
        )
    assert canvas.screenshot() == axial_before_cut, "3D cut changed the Axial Slab image"

    cut = volume_luminance()
    assert cut < original, f"3D scissors did not clear voxels ({original} to {cut})"
    tolerance = (original - cut) * 0.1
    select_pane(page, 2)
    slab.select_option("aip")
    select_pane(page, 3)
    page.keyboard.press("Home")
    after_slab = volume_luminance()
    assert abs(after_slab - cut) <= tolerance, (
        f"Changing the slab altered 3D voxels ({cut} to {after_slab})"
    )
    preset.select_option("ct_soft")
    expect(volume.get_by_text("3D Volume (CT-Soft)", exact=True)).to_be_visible()
    preset.select_option("default")
    expect(volume.get_by_text("3D Volume (Full)", exact=True)).to_be_visible()
    page.get_by_title("3D 시점 초기화", exact=True).click()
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
        register_block(fixture, flipped=True)
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        errors: list[str] = []
        with serve(dist, fixture) as url:
            page = browser.new_context(viewport={"width": 1440, "height": 950}).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            native_frame = open_volume(page, url, verify_native_wheel=True)
            initial_axial = page.locator(".mpr-cell").nth(2).locator("input[type=range]")
            expected_z = (native_frame - (SHAPE[0] - 1) / 2) * SPACING
            assert abs(float(initial_axial.input_value()) - expected_z) < 0.11
            select_pane(page, 2)                     # the 3D view is selected on open; reset the sections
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
            select_pane(page, 3)
            page.get_by_label("3D 렌더링 프리셋").select_option("ct_soft")      # rebuilds the scene
            expect_crosshair(page, "turned -45, scene rebuilt", -45)
            select_pane(page, 2)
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
            select_pane(page, 3)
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
            page.get_by_role("button", name="MPR/3D", exact=True).click()
            wait_frame(page, k)                                  # 2D reopens the original at the MPR axial slice
            restored = page.locator(".image-area")
            expect(restored.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
            expect(restored.locator(".viewer-mouse-hint")).to_contain_text("슬라이스 이동", timeout=30000)
            restored.hover()
            page.mouse.wheel(0, 120)
            wait_frame(page, k + 1)
            expect(restored.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
            print("MPR wheel, native 2D return, and 2D native-stack wheel passed.")
            letters = {}
            for name, study in (("stored", STUDY), ("flipped", FLIPPED_STUDY)):
                cube_page = browser.new_context(viewport={"width": 1440, "height": 950}).new_page()
                cube_page.on("pageerror", lambda e: errors.append(str(e)))
                open_volume(cube_page, url, study=study)
                letters[name] = check_cube_letters(cube_page)
                cube_page.context.close()
            print("3D block side from front, (R, A) cube letter sides, block side from back:", letters)
        browser.close()
    assert seen == [("A", "S"), ("R", "S"), ("R", "A")], "An MPR pane is mirrored against its letters"
    assert all(abs(t - 30) < 2 for t in turned), "The panes do not turn the same way"
    for name, (front, diagonal, back) in letters.items():
        assert front == -1 and back == 1, f"{name}: the patient's right is not on the screen left from the front"
        assert diagonal == (-1, 1), f"{name}: cube letters R/A do not match the camera"
    assert not errors, errors
    print("MPR orientation, crosshair and 3D orientation cube smoke passed.")


if __name__ == "__main__":
    main()
