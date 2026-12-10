"""Exercise the A plugin combinations against the built viewer and local API.

Run after `npm run build` from the repository root:
python -m verification.dental.phase6_panorama_smoke
"""

from contextlib import ExitStack
from math import atan2, degrees, dist
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from verification.comparison_fixture import ComparisonFixture
from verification.dental.dental_browser_smoke import STUDY, mpr_position, register_jaw, serve, tap


MEASUREMENT = "dental-measurement"
PANORAMA = "dental-panorama"
DIST = Path(__file__).resolve().parents[2] / "frontend/dist"
CHROME = os.environ.get("PACS_E2E_BROWSER_CHANNEL", "chrome")
DESKTOP = {"width": 1440, "height": 950}


def response(page, endpoint, button, timeout=60000):
    with page.expect_response(re.compile(rf"/{endpoint}$"), timeout=timeout) as item:
        button.click()
    assert item.value.ok, (endpoint, item.value.status, item.value.text()[:600])
    return item.value.json()


def open_study(page, url, study_id=STUDY):
    page.goto(url)
    page.get_by_role("textbox", name="이메일").fill("owner@example.com")
    page.get_by_label("비밀번호").fill("synthetic-only")
    page.get_by_role("button", name="로그인 →").click()
    button = page.get_by_role("row", name=re.compile(re.escape(study_id))).get_by_role("button", name="검사 열기 →")
    expect(button).to_be_visible(timeout=60000)
    started = perf_counter()
    button.click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=120000)
    return perf_counter() - started


def open_mpr(page):
    started = perf_counter()
    page.get_by_role("button", name="MPR/3D", exact=True).click()
    for index, title in enumerate(("Sagittal", "Coronal", "Axial", "3D Volume")):
        expect(page.locator(".mpr-cell .mpr-label").nth(index)).to_contain_text(title, timeout=120000)
    return perf_counter() - started


def open_dental(page, enabled):
    tab = page.get_by_role("tab", name="치과")
    if not enabled:
        expect(tab).to_have_count(0)
        return None
    tab.click()
    return response(page, "plugins/findings/load", page.get_by_role("button", name="이 시리즈로 시작"), 120000)["source"]


def measure(page):
    expect(page.get_by_text("계측 결과가 없습니다.")).to_be_visible()
    response(page, "dental-measurement/analyze", page.get_by_role("button", name="모의 예측 불러오기"))
    expect(page.get_by_label("계측 카드 모의값 (모델 결과 아님)")).to_be_visible()
    expect(page.locator(".mpr-box-label")).to_contain_text("모의값 (모델 결과 아님) 1개")


def reconstruct(page, source, *, axial_index=None, timeout=60000, correct=False):
    open_guide = page.get_by_role("button", name="축상 영상 열기")
    response(page, "dental-panorama/guide", open_guide, timeout)
    if axial_index is not None:
        field = page.get_by_label("축상 단면")
        if field.input_value() != str(axial_index + 1):
            with page.expect_response(re.compile(r"/dental-panorama/guide$"), timeout=timeout) as updated:
                field.fill(str(axial_index + 1))
                field.press("Tab")
            assert updated.value.ok, updated.value.status
    automatic = response(page, "dental-panorama/auto-curve", page.get_by_role("button", name="자동 곡선 추출"), timeout)
    assert automatic["status"] == "ok", automatic.get("fallback")
    points = page.get_by_label("치열 곡선").locator("circle")
    expect(points).to_have_count(len(automatic["control_points"]))
    expect(page.get_by_text("자동 곡선 후보", exact=False)).to_be_visible()
    if correct:
        centre = points.nth(points.count() // 2)
        centre.scroll_into_view_if_needed()
        box = centre.bounding_box()
        assert box
        x = box["x"] + box["width"] / 2
        y = box["y"] + box["height"] / 2
        old = centre.get_attribute("cx")
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 4, y, steps=3)
        page.mouse.up()
        expect(centre).not_to_have_attribute("cx", old)
        expect(points).to_have_count(len(automatic["control_points"]))
    page.get_by_label("위 mm").fill("8")
    page.get_by_label("아래 mm").fill("8")
    return build_panorama(page, source, timeout)


def build_panorama(page, source, timeout=60000):
    made = response(page, "dental-panorama/reconstruct", page.get_by_role("button", name="파노라마 만들기"), timeout)
    assert made["source"]["source_snapshot_id"] == source["source_snapshot_id"]
    assert made["source"]["series_uid"] == source["series_uid"]
    assert made["valid_fraction"] > 0.5
    expect(page.get_by_alt_text("재구성한 파노라마")).to_be_visible()
    return made


def navigate(page, made):
    image = page.get_by_label("파노라마 위치 선택")
    with page.expect_response(re.compile(r"/dental-panorama/locate$"), timeout=60000) as item:
        tap(page, image, 0.53, 0.50)
    assert item.value.ok, item.value.text()[:600]
    found = item.value.json()
    assert found["sampling_id"] == made["sampling_id"]
    assert found["series_uid"] == made["source"]["series_uid"]
    expect(page.get_by_alt_text("선택한 위치의 치열 단면")).to_be_visible(timeout=60000)
    point = found["point_lps"]
    error = dist(mpr_position(page), point)
    assert error < 0.2, (mpr_position(page), point)
    page.get_by_role("region", name="3D 볼륨 조작").focus()      # 3D 도구는 3D 뷰를 고르면 상단 툴바에 나온다
    focus = page.get_by_role("button", name="관심점 중심")
    focus.click()
    expect(focus).to_have_attribute("aria-pressed", "true")
    centre = [float(v) for v in re.findall(r"-?[\d.]+", focus.get_attribute("title").split("LPS:")[1])]
    assert dist(centre, point) < 0.2, (centre, point)
    return error


def check_measurement_overlay(page, source, made):
    points = made["spec"]["control_points"]
    a, b = points[len(points) // 2 - 1 : len(points) // 2 + 1]
    for axis, x, y in zip("XYZ", a, b):
        page.get_by_label(f"중심 {axis}").fill(f"{(x + y) / 2:.3f}")
    page.get_by_label("Z축 회전 각도").fill(f"{degrees(atan2(b[1] - a[1], b[0] - a[0])):.2f}")
    response(page, "dental-measurement/analyze", page.get_by_role("button", name="박스 추가"))
    manual = page.get_by_label("계측 카드 수동")
    for name in ("근원심", "협설", "높이"):
        expect(manual).to_contain_text(name)
    rebuilt = build_panorama(page, source)
    visible = [mark for mark in rebuilt["overlay"] if mark["visible"]]
    assert visible, "An arch-aligned box must project onto the panorama"
    expect(page.get_by_label("파노라마 위치 선택").locator("rect")).to_have_count(len(visible))
    expect(page.locator(".mpr-box-label")).to_contain_text("모의값")
    return rebuilt


def run_matrix(browser, fixture, screenshot_dir=None):
    for plugins in ((), (MEASUREMENT,), (PANORAMA,), (MEASUREMENT, PANORAMA)):
        print(f"Starting {plugins}", flush=True)
        with serve(DIST, fixture, plugins) as url, browser.new_context(viewport=DESKTOP) as context:
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            first = open_study(page, url)
            mpr = open_mpr(page)
            source = open_dental(page, plugins)
            print(f"{plugins}: 2D {first:.2f}s, MPR {mpr:.2f}s", flush=True)
            if MEASUREMENT in plugins:
                measure(page)
            else:
                expect(page.get_by_text("3D 결손 공간 계측", exact=True)).to_have_count(0)
                expect(page.locator(".mpr-box-label")).to_have_count(0)
            if PANORAMA in plugins:
                made = reconstruct(page, source, correct=plugins == (PANORAMA,))
                if MEASUREMENT in plugins:
                    made = check_measurement_overlay(page, source, made)
                error = navigate(page, made)
                print(f"  CPR → MPR difference {error:.3f} mm, 3D centre OK", flush=True)
                page.get_by_label("치아 번호 (1~99)").fill("46")
                page.get_by_role("button", name="선택 위치에 번호 기록").click()
                expect(page.get_by_role("button", name="치아 46 위치로 이동")).to_be_visible()
                if screenshot_dir:
                    page.screenshot(path=screenshot_dir / f"{'-'.join(plugins)}.png")
                if plugins == (PANORAMA,):
                    check_viewer_modes(page)
            else:
                expect(page.get_by_text("파노라마 (CPR)", exact=True)).to_have_count(0)
            assert not errors, errors


def check_viewer_modes(page):
    page.locator(".mpr-cell").nth(3).focus()
    for key, title in zip("1234", ("Sagittal", "Coronal", "Axial", "3D Volume")):
        page.keyboard.press(key)
        expect(page.locator(".mpr-cell.mpr-selected .mpr-label").first).to_contain_text(title)
    page.get_by_role("button", name="MPR/3D", exact=True).click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=60000)
    open_mpr(page)
    page.get_by_role("tab", name="치과").click()
    expect(page.get_by_role("button", name="치아 46 위치로 이동")).to_be_visible()
    expect(page.get_by_alt_text("재구성한 파노라마")).to_be_visible()
    expect(page.get_by_label("파노라마 위치 선택").locator("circle")).to_have_count(1)
    expect(page.get_by_alt_text("선택한 위치의 치열 단면")).to_be_visible()
    print("  1–4 pane selection and 2D return with retained CPR selection passed", flush=True)


def check_fallback(playwright, fixture):
    with serve(DIST, fixture, ()) as url:
        browser = playwright.chromium.launch(channel=CHROME, args=["--disable-webgl"])
        try:
            page = browser.new_page(viewport=DESKTOP)
            open_study(page, url)
            assert page.evaluate("!document.createElement('canvas').getContext('webgl2')")
            page.get_by_role("button", name="MPR/3D", exact=True).click()
            expect(page.locator(".fallback-volume img")).to_be_visible(timeout=60000)
            page.get_by_label("MPR 평면").select_option("sagittal")
            expect(page.get_by_alt_text(re.compile(r"^sagittal orthogonal"))).to_be_visible(timeout=60000)
            page.get_by_role("button", name="MPR/3D", exact=True).click()
            expect(page.locator(".dicom-overlay.top-right")).to_contain_text("SHA-256 확인", timeout=60000)
            print("WebGL 2 disabled: server MPR and verified original 2D return passed", flush=True)
        finally:
            browser.close()


def main(screenshot_dir=None):
    with ExitStack() as stack:
        root = stack.enter_context(TemporaryDirectory())
        fixture = stack.enter_context(ComparisonFixture(root))
        stack.enter_context(patch("dental_finding_store._request", side_effect=fixture.cloud.reviews))
        register_jaw(fixture)
        playwright = stack.enter_context(sync_playwright())
        browser = playwright.chromium.launch(channel=CHROME)
        stack.callback(browser.close)
        print(f"Chrome {browser.version}", flush=True)
        run_matrix(browser, fixture, screenshot_dir)
        check_fallback(playwright, fixture)


if __name__ == "__main__":
    import sys

    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    main(folder)
