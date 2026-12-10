"""Dental plugin browser smoke test (#82): real API and UI, a formula-drawn jaw, local synthetic storage.

Run after `npm run build`:
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.dental.dental_browser_smoke [IMAGE_FOLDER]
It shows that the screens and the API work together; it says nothing about clinical accuracy.
"""

from contextlib import contextmanager
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch

from fastapi.staticfiles import StaticFiles
import numpy as np
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from pydicom import dcmread
from pydicom.filewriter import dcmwrite
import uvicorn

from api.config import ApiSettings
from api.main import create_app
from dicom_input import read_dicom
from dicom_storage_flow import register_dicom_file
from experiments.dental_cpr_example import RADIUS, arch_point, jaw
from firebase_client import FirebaseRequestError
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_study
from verification.comparison_fixture import ComparisonFixture

STUDY, SERIES = "2.25.820001", "2.25.820002"
SHAPE, SPACING = (40, 96, 108), 0.6


def register_jaw(fixture):
    volume = jaw(SHAPE, SPACING)
    sample = Path(__file__).resolve().parents[2] / "samples/dicom/ct_phantom.dcm"
    for k in range(SHAPE[0]):
        ds = dcmread(sample)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.SOPInstanceUID = STUDY, SERIES, f"2.25.8210{k:03d}"
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.FrameOfReferenceUID, ds.InstanceNumber = "2.25.820003", k + 1
        ds.Rows, ds.Columns = SHAPE[1:]
        ds.PixelData = np.uint16(volume.voxels[k] + 1024).tobytes()
        ds.PixelSpacing, ds.SliceThickness = [SPACING, SPACING], SPACING
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        x, y, z = volume.origin_mm
        ds.ImagePositionPatient = [x, y, z + k * SPACING]
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        raw = stream.getvalue()
        item = read_dicom("jaw.dcm", raw)
        selected = StudyIdentity(STUDY, PatientIdentity(item.patient_issuer, item.patient_id))
        if k == 0:
            save_study("p", fixture.session, selected)
        assert register_dicom_file("p", fixture.session, fixture.root, selected, SERIES, "jaw.dcm", raw).completed
    return volume


@contextmanager
def serve(dist, fixture, plugins):
    def verify(_key, token):
        if token != fixture.session.id_token:
            raise FirebaseRequestError(401)
        return fixture.session

    app = create_app(settings=ApiSettings("p", "test", fixture.root, plugins=plugins, dental_ai_mode="mock"),
                     token_verifier=verify)
    app.mount("/", StaticFiles(directory=dist, html=True))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.socket() as listener, patch("api.routers.auth.sign_in", return_value=fixture.session):
        listener.bind(("127.0.0.1", 0))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        deadline = monotonic() + 10
        while not server.started:
            if not thread.is_alive() or monotonic() >= deadline:
                raise RuntimeError("Local PACS test server did not start")
            sleep(0.025)
        try:
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def open_volume(page, url):
    page.goto(url)
    page.get_by_role("textbox", name="이메일").fill("owner@example.com")
    page.get_by_label("비밀번호").fill("synthetic-only")
    page.get_by_role("button", name="로그인 →").click()
    page.get_by_role("row", name=re.compile(re.escape(STUDY))).get_by_role("button", name="검사 열기 →").click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=30000)
    page.get_by_role("button", name=re.compile("3D")).first.click()
    expect(page.locator(".mpr-cell .mpr-label").first).to_contain_text("Sagittal", timeout=60000)


def tap(page, locator, fraction_x, fraction_y):
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    page.mouse.click(box["x"] + box["width"] * fraction_x, box["y"] + box["height"] * fraction_y)


def mpr_position(page):
    return [float(re.search(r"\((-?[\d.]+) mm\)", page.locator(".mpr-label").nth(n).inner_text()).group(1))
            for n in range(3)]


def expert_colour(image):
    red, green, blue = np.array(image.convert("RGB"), int).transpose(2, 0, 1)
    return (green > 150) & (green - red > 80) & (green - blue > 30)


def box_pixels(page):
    """Green pixels (expert box colour) in the 3D pane."""
    return int(expert_colour(Image.open(BytesIO(page.locator(".mpr-cell").nth(3).locator("canvas").screenshot()))).sum())


def saved_picture(page):
    """PNG export of the MPR/3D screen: box centre in 3D pane pixels, and how many label text pixels were drawn."""
    page.wait_for_timeout(800)
    stage, pane, label = (item.bounding_box() for item in (
        page.locator(".viewer-stage"), page.locator(".mpr-cell").nth(3).locator("canvas"), page.locator(".mpr-box-label")))
    with page.expect_download() as got:
        page.get_by_role("button", name="스냅샷").first.click()
    image = Image.open(got.value.path())
    scale = image.width / stage["width"]

    def part(box):
        x, y = box["x"] - stage["x"], box["y"] - stage["y"]
        return image.crop([round(v * scale) for v in (x, y, x + box["width"], y + box["height"])])

    rows, cols = np.nonzero(expert_colour(part(pane)))
    assert len(rows) > 100, "The expert box is missing from the PNG"
    red, _, blue = np.array(part(label).convert("RGB"), int).transpose(2, 0, 1)
    # Label text is sky blue (#7dd3fc), or pale blue (#e0f2fe) while its pane is selected.
    return (cols.mean() / scale, rows.mean() / scale), int(((blue > 180) & (blue - red >= 25)).sum())


def screen_centre(page):
    # The snapshot notice sits in the page flow and shrinks the viewer while shown; measure the
    # settled layout that the PNG was taken from.
    close = page.get_by_role("button", name="안내 닫기")
    if close.count():
        close.first.click()
        page.wait_for_timeout(800)
    pane = Image.open(BytesIO(page.locator(".mpr-cell").nth(3).locator("canvas").screenshot()))
    rows, cols = np.nonzero(expert_colour(pane))
    return cols.mean(), rows.mean()


def use_plugins(page, volume, shots):
    page.get_by_role("tab", name="치과").click()
    page.get_by_role("button", name="이 시리즈로 시작").click()
    expect(page.get_by_text("계측 결과가 없습니다.")).to_be_visible(timeout=30000)
    gap = arch_point(float(np.linspace(-1.25, 1.25, 14)[4]))
    roi = {"markups": [{"type": "ROI", "roiType": "Box", "coordinateSystem": "RAS", "coordinateUnits": "mm",
                        "center": [-gap[0], -gap[1], gap[2]], "size": [5, 4, 8],
                        "orientation": [1, 0, 0, 0, 1, 0, 0, 0, 1]}]}
    page.get_by_label("전문가 ROI (.mrk.json)").set_input_files(
        {"name": "roi.mrk.json", "mimeType": "application/json", "buffer": json.dumps(roi).encode()})
    card = page.get_by_label("계측 카드 전문가 ROI")
    expect(card).to_contain_text("축1 5.0 mm · 축2 4.0 mm · 축3 8.0 mm", timeout=30000)
    page.get_by_role("button", name="모의 예측 불러오기").click()
    expect(page.get_by_label("계측 카드 모의값 (모델 결과 아님)")).to_be_visible(timeout=30000)
    expect(page.locator(".mpr-box-label")).to_have_text("상자: 전문가 ROI 1개 · 모의값 (모델 결과 아님) 1개")
    centre, text = saved_picture(page)
    assert math.dist(centre, screen_centre(page)) < 2, (centre, screen_centre(page))
    assert text > 300, f"The box source is not written in the PNG ({text})"
    page.get_by_label("계측 카드 모의값 (모델 결과 아님)").get_by_role("button", name="목록에서 빼기").click()
    expect(page.locator(".mpr-box-label")).to_have_text("상자: 전문가 ROI 1개")
    page.wait_for_timeout(800)
    assert box_pixels(page) > 100, "The expert box is hidden in the 3D pane"
    page.reload()
    open_volume(page, page.url)
    page.get_by_role("tab", name="치과").click()
    page.get_by_role("button", name="이 시리즈로 시작").click()
    page.get_by_role("button", name="이어서 하기").click(timeout=30000)
    expect(card).to_contain_text("축1 5.0 mm · 축2 4.0 mm · 축3 8.0 mm")
    page.wait_for_timeout(800)
    assert box_pixels(page) > 100, "The restored box is not drawn"
    card.get_by_role("button", name="위치로 이동").click()
    page.wait_for_timeout(500)
    assert math.dist(mpr_position(page), gap) < 0.2, (mpr_position(page), gap)
    if shots:
        page.screenshot(path=shots / "measurement.png")

    page.get_by_role("button", name="축상 영상 열기").click()
    board = page.get_by_label("치열 곡선")
    expect(board).to_be_visible(timeout=30000)
    for angle in np.linspace(1.3, -1.3, 7):         # drawn left to right on purpose: the server must put it right
        x, y, _ = arch_point(float(angle))
        tap(page, board, ((x - volume.origin_mm[0]) / SPACING + 0.5) / SHAPE[2],
            ((y - volume.origin_mm[1]) / SPACING + 0.5) / SHAPE[1])
    expect(board.locator("circle")).to_have_count(7)
    page.get_by_label("위 mm").fill("9")
    page.get_by_label("아래 mm").fill("9")
    with page.expect_response(re.compile("dental-panorama/reconstruct$"), timeout=60000) as made:
        page.get_by_role("button", name="파노라마 만들기").click()
    made = made.value.json()
    image = page.get_by_label("파노라마 위치 선택")
    expect(image.locator("rect")).not_to_have_count(0, timeout=30000)
    expert = next(m for m in made["overlay"] if m["visible"] and m["finding_id"].startswith("expert"))
    row, col = expert["center"]
    with page.expect_response(re.compile("dental-panorama/locate$")) as located:
        tap(page, image, (col + 0.5) / made["width"], (row + 0.5) / made["height"])
    point = located.value.json()["point_lps"]
    expect(page.get_by_alt_text("선택한 위치의 치열 단면")).to_be_visible(timeout=30000)
    # Round trip of a known point, not a measure of how accurately a person clicks.
    assert math.dist(point, gap) < 1.5, (point, gap)
    assert math.dist(mpr_position(page), point) < 0.2
    assert made["spec"]["control_points"][0][0] < 0 < made["spec"]["control_points"][-1][0]
    page.get_by_label("치아 번호 (1~99)").fill("46")
    page.get_by_role("button", name="선택 위치에 번호 기록").click()
    expect(page.get_by_role("button", name="치아 46 위치로 이동")).to_be_visible()
    if shots:
        image.scroll_into_view_if_needed()
        page.screenshot(path=shots / "panorama.png")

    page.get_by_label("수정 사유").fill("합성 시험 저장")
    page.get_by_role("button", name="검토 후 저장").click()
    expect(page.get_by_text("버전 1(으)로 저장했습니다.")).to_be_visible(timeout=30000)
    return math.dist(point, gap)


def main(shots):
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture, sync_playwright() as playwright, \
            patch("dental_finding_store._request", side_effect=fixture.cloud.reviews):
        volume = register_jaw(fixture)
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        errors: list[str] = []

        def visit(url, work):
            context = browser.new_context(viewport={"width": 1440, "height": 950})
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            open_volume(page, url)
            result = work(page)
            context.close()
            return result

        def reopened(page, device_note=False):
            page.get_by_role("tab", name="치과").click()
            page.get_by_role("button", name="이 시리즈로 시작").click()
            expect(page.get_by_text("저장 버전 1")).to_be_visible(timeout=30000)
            assert page.get_by_role("button", name="이어서 하기").count() == 0
            expect(page.get_by_label("계측 카드 전문가 ROI")).to_be_visible()
            page.get_by_role("button", name="저장된 곡선 열기").click()
            expect(page.get_by_label("치열 곡선").locator("circle")).to_have_count(7, timeout=30000)
            note = page.get_by_role("button", name="치아 46 위치로 이동")
            expect(note).to_have_count(int(device_note))
            if device_note:
                note.click()
                page.wait_for_timeout(300)

        def tabs(page):
            page.wait_for_timeout(1500)
            return page.get_by_role("tab", name="치과").count()

        with serve(dist, fixture, ("dental-measurement", "dental-panorama")) as url:
            def use_and_reopen(page):
                error = use_plugins(page, volume, shots)
                target = mpr_position(page)
                open_volume(page, url)
                reopened(page, device_note=True)
                assert math.dist(mpr_position(page), target) < 0.2
                return error

            error_mm = visit(url, use_and_reopen)
            visit(url, reopened)
        for plugins in ((), ("dental-measurement",), ("dental-panorama",)):
            with serve(dist, fixture, plugins) as url:
                def check(page):
                    assert tabs(page) == bool(plugins)
                    if plugins:
                        page.get_by_role("tab", name="치과").click()
                        page.get_by_role("button", name="이 시리즈로 시작").click()
                        expect(page.get_by_role("button", name="검토 후 저장")).to_be_visible(timeout=30000)
                        assert page.get_by_text("3D 결손 공간 계측").count() == ("dental-measurement" in plugins)
                        assert page.get_by_text("파노라마 (CPR)").count() == ("dental-panorama" in plugins)

                visit(url, check)
        browser.close()
        assert not errors, errors
    print(f"Dental smoke passed (radius {RADIUS} mm jaw): projected-centre round trip {error_mm:.3f} mm, "
          "saved, reopened, tooth note restored in the same profile and absent in a new profile, 4 ON/OFF.")


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    main(folder)
