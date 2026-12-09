"""MPR/3D viewer browser smoke test: real API and UI over a synthetic dental CBCT with metal spikes.

Run after `npm run build`:
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.frontend.mpr_viewer_smoke [SHOTS]

The volume mimics a dental CBCT whose few metal voxels (30000) dwarf the anatomy (0..2000), the case
where the MPR sections used to render black while the 3D volume stayed visible.
"""

from io import BytesIO
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from dicom_input import read_dicom
from dicom_storage_flow import register_dicom_file
from experiments.dental_cpr_example import jaw
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_study
from verification.comparison_fixture import ComparisonFixture
from verification.dental.dental_browser_smoke import serve

STUDY, SERIES = "2.25.830001", "2.25.830002"
SHAPE, SPACING = (40, 96, 108), 0.6
METAL = 30000.0
SHOTS: Path | None = None


def register_cbct(fixture):
    volume = jaw(SHAPE, SPACING)
    voxels = volume.voxels.copy()
    _, rows, cols = np.ogrid[:SHAPE[0], :SHAPE[1], :SHAPE[2]]
    soft = (rows - SHAPE[1] / 2) ** 2 + (cols - SHAPE[2] / 2) ** 2 < (SHAPE[1] * 0.45) ** 2
    voxels = np.where(soft, np.maximum(voxels, 600.0), voxels)   # soft tissue in every section
    voxels[18:22, 40:44, 50:54] = METAL          # a small implant: 64 voxels out of 414,720
    sample = Path(__file__).resolve().parents[2] / "samples/dicom/ct_phantom.dcm"
    for k in range(SHAPE[0]):
        ds = dcmread(sample)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.SOPInstanceUID = STUDY, SERIES, f"2.25.8310{k:03d}"
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.FrameOfReferenceUID, ds.InstanceNumber = "2.25.830003", k + 1
        ds.Rows, ds.Columns = SHAPE[1:]
        ds.BitsStored, ds.HighBit = 16, 15                # keep the 30000 metal value intact
        ds.PixelData = np.uint16(voxels[k] + 1024).tobytes()
        ds.PixelSpacing, ds.SliceThickness = [SPACING, SPACING], SPACING
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        for tag in ("WindowCenter", "WindowWidth"):
            if tag in ds:
                delattr(ds, tag)
        x, y, z = volume.origin_mm
        ds.ImagePositionPatient = [x, y, z + k * SPACING]
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        raw = stream.getvalue()
        item = read_dicom("cbct.dcm", raw)
        selected = StudyIdentity(STUDY, PatientIdentity(item.patient_issuer, item.patient_id))
        if k == 0:
            save_study("p", fixture.session, selected)
        assert register_dicom_file("p", fixture.session, fixture.root, selected, SERIES, "cbct.dcm", raw).completed


def open_volume(page, url):
    page.goto(url)
    page.get_by_role("textbox", name="이메일").fill("owner@example.com")
    page.get_by_label("비밀번호").fill("synthetic-only")
    page.get_by_role("button", name="로그인 →").click()
    page.get_by_role("row", name=re.compile(re.escape(STUDY))).get_by_role("button", name="검사 열기 →").click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
    page.get_by_role("button", name=re.compile("3D")).first.click()
    expect(page.locator(".mpr-cell .mpr-label").first).to_contain_text("Sagittal", timeout=60000)
    page.wait_for_timeout(1500)


def pane_image(page, n):
    return Image.open(BytesIO(page.locator(".mpr-cell").nth(n).locator("canvas").first.screenshot()))


def visible_fraction(image):
    """Share of grey pixels clearly above black: the image itself, not the coloured crosshairs or sliders."""
    r, g, b = np.asarray(image.convert("RGB"), int).transpose(2, 0, 1)
    grey = (abs(r - g) < 14) & (abs(g - b) < 14)
    return float((grey & (g > 40)).mean())


def lit_fraction(image):
    """Share of pixels with any channel clearly above black (the 3D volume is coloured)."""
    return float((np.asarray(image.convert("RGB"), int).max(axis=2) > 25).mean())


def check_sections(page, report, failures):
    for n, name in enumerate(("sagittal", "coronal", "axial")):
        share = visible_fraction(pane_image(page, n))
        report[name] = round(share, 4)
        if share <= 0.03:
            failures.append(f"{name} section is black ({share:.4f})")


def check_snapshot(page, report, failures):
    stage = page.locator(".viewer-stage").bounding_box()
    try:
        with page.expect_download(timeout=15000) as got:
            page.get_by_role("button", name="스냅샷").first.click()
    except Exception:
        failures.append("snapshot did not download")
        return
    image = Image.open(got.value.path())
    if SHOTS:
        image.save(SHOTS / "snapshot.png")
    scale = image.width / stage["width"]
    for n in range(4):
        box = page.locator(".mpr-cell").nth(n).locator("canvas").first.bounding_box()
        x, y = box["x"] - stage["x"], box["y"] - stage["y"]
        part = image.crop([round(v * scale) for v in (x, y, x + box["width"], y + box["height"])])
        share = lit_fraction(part) if n == 3 else visible_fraction(part)
        report[f"snapshot_pane{n}"] = round(share, 4)
        if share <= (0.001 if n == 3 else 0.02):
            failures.append(f"pane {n} is empty in the snapshot ({share:.4f})")


def label_mm(page, n):
    return float(re.search(r"\((-?[\d.]+) mm\)", page.locator(".mpr-label").nth(n).inner_text()).group(1))


def check_wheel(page, report, failures):
    """Wheel over each section moves that section, and only that one."""
    for n in range(3):
        cell = page.locator(".mpr-cell").nth(n)
        box = cell.bounding_box()
        before = [label_mm(page, k) for k in range(3)]
        page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.4)
        for _ in range(3):
            page.mouse.wheel(0, 120)
            page.wait_for_timeout(150)
        page.wait_for_timeout(300)
        after = [label_mm(page, k) for k in range(3)]
        report[f"wheel{n}"] = (before[n], after[n])
        if after[n] == before[n] or any(after[k] != before[k] for k in range(3) if k != n):
            failures.append(f"wheel on section {n} moved {before} -> {after}")


def brightness_3d(page):
    found = re.search(r"3D 밝기 (\d+)%", page.locator(".ribbon").inner_text())
    return int(found.group(1)) if found else None


def select_pane(page, pane):
    if pane == 3:
        page.get_by_role("region", name="3D 볼륨 조작").focus()
    else:
        page.locator(".mpr-cell").nth(pane).locator("input[type=range]").focus()
    expect(page.locator(".volume-ribbon-tools")).to_have_attribute("data-pane", str(pane))


def check_toolbar(page, report, failures):
    """The top toolbar shows only the selected view's tools; the 3D pane keeps only 전체 맞춤 at the bottom."""
    ribbon = page.locator(".ribbon")
    seen = {}
    for pane in (2, 0, 3):
        select_pane(page, pane)
        seen[pane] = {
            "W/L": ribbon.get_by_role("button", name="밝기·대비 (W/L) 도구").count(),
            "section brightness": ribbon.get_by_label("선택한 단면 화면 밝기 보정").count(),
            "slab": ribbon.get_by_label("Thick-Slab MPR 투영 방식").count(),
            "3D opacity": ribbon.get_by_label("3D 불투명도").count(),
            "crop": ribbon.get_by_role("button", name=re.compile("^절단 범위")).count(),
            "erase": ribbon.get_by_role("button", name=re.compile("^영역 지우기")).count(),
            "rotate": ribbon.get_by_role("button", name="3D 회전 도구").count(),
        }
    report["toolbar"] = seen
    expected = {
        2: {"W/L": 1, "section brightness": 1, "slab": 1, "3D opacity": 0, "crop": 0, "erase": 0, "rotate": 0},
        0: {"W/L": 1, "section brightness": 1, "slab": 0, "3D opacity": 0, "crop": 0, "erase": 0, "rotate": 0},
        3: {"W/L": 0, "section brightness": 0, "slab": 0, "3D opacity": 1, "crop": 1, "erase": 1, "rotate": 1},
    }
    if seen != expected:
        failures.append(f"toolbar per view {seen}")
    if page.get_by_text("3D 고급 도구").count():
        failures.append("the 3D advanced bundle is still shown")
    bottom = [b.inner_text() for b in page.locator(".mpr-3d-controls button").all()]
    report["3d_bottom_bar"] = bottom
    if bottom != ["전체 맞춤"]:
        failures.append(f"3D bottom bar holds {bottom}")


def check_cursors(page, report, failures):
    """Section cursors match the 2D viewer: W/L disc, zoom-in, grab."""
    select_pane(page, 2)
    canvas = page.locator(".mpr-cell").nth(2).locator("canvas").first
    found = {}
    for key, name in (("q", "window"), ("w", "zoom"), ("e", "pan")):
        page.keyboard.press(key)
        found[name] = canvas.evaluate("c => getComputedStyle(c).cursor")[:40]
    page.keyboard.press("q")
    report["cursors"] = found
    if "url(" not in found["window"] or "zoom-in" not in found["zoom"] or "grab" not in found["pan"]:
        failures.append(f"section cursors differ from 2D: {found}")


def cube_state(page):
    svg = page.get_by_role("group", name="3D 방향 큐브와 회전 링")
    return svg.get_attribute("data-camera-up"), svg.get_attribute("data-camera-right")


def check_cube(page, report, failures):
    """Cube face click turns the camera; dragging the ring rolls it clockwise; a mouse rotation updates the cube."""
    select_pane(page, 3)
    cube = page.get_by_role("group", name="3D 방향 큐브와 회전 링")
    front = cube.get_by_role("button", name="앞(A)에서 보기", exact=True)
    if not front.count():
        cube.locator('polygon[aria-label*="앞(A)"]').first.click()
        page.wait_for_timeout(300)
    front.click()
    page.wait_for_timeout(400)
    report["cube_front"] = cube_state(page)
    up0, right0 = ([float(v) for v in part.split(",")] for part in cube_state(page))
    if not np.allclose(up0, [0, 0, 1], atol=0.01) or not np.allclose(right0, [1, 0, 0], atol=0.01):
        failures.append(f"front view camera up/right {cube_state(page)}")
    s_box = page.locator('.orientation-label[data-label="S"]')
    ring = page.locator(".orientation-ring").bounding_box()
    cx, cy, r = ring["x"] + ring["width"] / 2, ring["y"] + ring["height"] / 2, ring["width"] / 2 - 1
    page.mouse.move(cx, cy - r)
    page.mouse.down()
    for step in range(1, 10):                     # a quarter turn clockwise, from 12 to 3 o'clock
        angle = step / 9 * 1.5708
        page.mouse.move(cx + r * np.sin(angle), cy - r * np.cos(angle))
        page.wait_for_timeout(16)
    page.mouse.up()
    page.wait_for_timeout(400)
    rolled = cube_state(page)
    if SHOTS:
        page.locator(".mpr-cell").nth(3).screenshot(path=SHOTS / "cube-rolled.png")
    report["cube_ring_quarter"] = rolled
    up = [float(v) for v in rolled[0].split(",")]
    # Rolling the image clockwise by 90°: the patient's head (S, +Z) now points to the screen right.
    right = [float(v) for v in rolled[1].split(",")]
    if not (right[2] > 0.9 and abs(up[2]) < 0.2):
        failures.append(f"ring drag did not roll clockwise: up {up} right {right}")
    page.locator(".mpr-3d-controls").get_by_role("button", name="전체 맞춤").click()
    before = cube_state(page)
    box = page.locator(".mpr-cell").nth(3).bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.6)
    page.mouse.down()
    for step in range(1, 12):
        page.mouse.move(box["x"] + box["width"] * 0.3 + step * 10, box["y"] + box["height"] * 0.6)
        page.wait_for_timeout(16)
    page.mouse.up()
    page.wait_for_timeout(400)
    if cube_state(page) == before:
        failures.append("mouse rotation did not update the cube")
    if s_box.count() == 0 and page.locator(".orientation-label").count() == 0:
        failures.append("cube shows no letters")


def check_crop_plane(page, report, failures):
    """Pick an axis first, move its start: the volume is cut and the active plane is drawn in yellow."""
    select_pane(page, 3)
    canvas = page.locator(".mpr-cell").nth(3).locator("canvas").first
    yellow = lambda: float(((lambda a: (a[..., 0] > 200) & (a[..., 1] > 150) & (a[..., 2] < 90))(
        np.asarray(Image.open(BytesIO(canvas.screenshot())).convert("RGB"), int))).mean())
    before = np.asarray(Image.open(BytesIO(canvas.screenshot())).convert("L").resize((160, 120)), int)
    page.get_by_role("button", name="절단 범위 OFF").click()
    page.get_by_role("button", name="상하", exact=True).click()
    page.get_by_label("절단 범위 상하 시작").fill("0.5")
    page.wait_for_timeout(500)
    if SHOTS:
        page.screenshot(path=SHOTS / "mpr-crop.png")
    after = np.asarray(Image.open(BytesIO(canvas.screenshot())).convert("L").resize((160, 120)), int)
    report["crop_changed"] = round(float((abs(after - before) > 20).mean()), 4)
    report["crop_yellow"] = round(yellow(), 5)
    if report["crop_changed"] < 0.005:
        failures.append("crop range did not cut the volume")
    if report["crop_yellow"] < 0.0005:
        failures.append("the active crop plane is not drawn")
    page.get_by_role("button", name="절단 범위 ON").click()
    page.wait_for_timeout(300)
    if yellow() > 0.0002:
        failures.append("the crop plane stays after turning crop off")


def check_side_panels(page, report, failures, label):
    """Left and right panels hide independently, reopen from the ribbon, and the image area grows."""
    stage = page.locator(".viewer-stage")
    widths = [stage.bounding_box()["width"]]
    page.get_by_role("button", name="좌측 검사 목록 숨기기").click()
    expect(page.locator(".series-panel")).to_have_count(0)
    expect(page.locator(".reading-panel").first).to_be_visible()
    page.wait_for_timeout(300)
    widths.append(stage.bounding_box()["width"])
    page.get_by_role("button", name="우측 작업 패널 숨기기").click()
    page.wait_for_timeout(300)
    widths.append(stage.bounding_box()["width"])
    page.get_by_role("button", name="좌측 검사 목록 열기").click()
    expect(page.locator(".series-panel")).to_be_visible()
    page.get_by_role("button", name="우측 작업 패널 열기").click()
    page.wait_for_timeout(300)
    widths.append(stage.bounding_box()["width"])
    report[f"panels_{label}"] = [round(w) for w in widths]
    if not (widths[1] > widths[0] + 100 and widths[2] > widths[1] + 150 and abs(widths[3] - widths[0]) < 2):
        failures.append(f"{label}: image area did not follow panels {widths}")


def check_3d_drag(page, report, failures):
    """After picking W/L for a section, Q then a left drag in the 3D pane rotates it and keeps its brightness."""
    section = page.locator(".mpr-cell").nth(2).bounding_box()
    page.mouse.click(section["x"] + 20, section["y"] + section["height"] - 40)
    page.keyboard.press("q")                      # sections: W/L
    cell = page.locator(".mpr-cell").nth(3)
    box = cell.bounding_box()
    page.mouse.click(box["x"] + 30, box["y"] + 60)
    page.keyboard.press("q")                      # 3D: rotate
    expect(page.get_by_role("button", name="3D 회전 도구")).to_have_attribute("aria-pressed", "true")
    start = brightness_3d(page)
    before = np.asarray(pane_image(page, 3).convert("L").resize((160, 120)), int)
    x, y = box["x"] + box["width"] * 0.35, box["y"] + box["height"] * 0.45
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 16):
        page.mouse.move(x + step * 8, y + step * 2)
        page.wait_for_timeout(16)
    page.mouse.up()
    page.wait_for_timeout(600)
    after = np.asarray(pane_image(page, 3).convert("L").resize((160, 120)), int)
    changed = float((abs(after - before) > 20).mean())
    report["drag3d_changed"] = round(changed, 4)
    report["brightness3d"] = (start, brightness_3d(page))
    if brightness_3d(page) != start:
        failures.append(f"3D left drag changed brightness {start} -> {brightness_3d(page)}")
    if changed < 0.005:
        failures.append(f"3D left drag did not rotate the volume ({changed:.4f})")


def main(shots):
    global SHOTS
    SHOTS = shots
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    report: dict = {}
    failures: list[str] = []
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture, sync_playwright() as playwright, \
            patch("dental_finding_store._request", side_effect=fixture.cloud.reviews):
        register_cbct(fixture)
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        errors: list[str] = []
        with serve(dist, fixture, ()) as url:
            context = browser.new_context(viewport={"width": 1440, "height": 950}, accept_downloads=True)
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            open_volume(page, url)
            if shots:
                page.screenshot(path=shots / "mpr-open.png")
            check_sections(page, report, failures)
            check_snapshot(page, report, failures)
            check_wheel(page, report, failures)
            check_3d_drag(page, report, failures)
            check_toolbar(page, report, failures)
            check_cursors(page, report, failures)
            check_cube(page, report, failures)
            check_crop_plane(page, report, failures)
            check_side_panels(page, report, failures, "mpr")
            page.get_by_role("button", name="MPR/3D", exact=True).click()
            expect(page.locator(".image-area").first).to_be_visible(timeout=30000)
            check_side_panels(page, report, failures, "2d")
            if shots:
                page.screenshot(path=shots / "mpr-after-checks.png")
            context.close()
        browser.close()
    print(report)
    assert not errors, errors
    assert not failures, failures
    print("MPR viewer smoke passed")


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    main(folder)
