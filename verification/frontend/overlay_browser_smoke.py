"""Browser smoke test against the real PACS API and local synthetic storage."""

from contextlib import contextmanager
from pathlib import Path
import os
import re
import socket
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch

from fastapi.staticfiles import StaticFiles
from playwright.sync_api import expect, sync_playwright
import uvicorn

from api.config import ApiSettings
from api.main import create_app
from firebase_client import FirebaseRequestError
from verification.comparison_fixture import ComparisonFixture


@contextmanager
def serve(dist, fixture):
    def verify(_api_key, token):
        if token != fixture.session.id_token:
            raise FirebaseRequestError(401)
        return fixture.session

    app = create_app(
        settings=ApiSettings(
            firebase_project_id="p",
            firebase_api_key="test",
            local_storage_dir=fixture.root,
        ),
        token_verifier=verify,
    )
    app.mount("/", StaticFiles(directory=dist, html=True))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.socket() as listener, patch("api.routers.auth.sign_in", return_value=fixture.session):
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started:
                if not thread.is_alive() or monotonic() >= deadline:
                    raise RuntimeError("Local PACS test server did not start")
                sleep(0.025)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError("Local PACS test server did not stop")


def open_study(page, base_url, study_id):
    page.goto(base_url)
    page.get_by_role("textbox", name="이메일").fill("owner@example.com")
    page.get_by_label("비밀번호").fill("synthetic-only")
    page.get_by_role("button", name="로그인 →").click()
    worklist_row = page.get_by_role("row", name=re.compile(re.escape(study_id)))
    worklist_row.get_by_role("button", name="검사 열기 →").click()
    expect(page.locator(".dicom-overlay.top-right")).to_contain_text("원본 DICOM · SHA-256 확인")
    expect(page.get_by_text(re.compile(r"프레임 1/1.*로드됨 1/1"))).to_be_visible()
    return page.locator("svg.canvas-overlay")


def main():
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    with (
        TemporaryDirectory() as root,
        ComparisonFixture(root) as fixture,
        serve(dist, fixture) as url,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        study_id = fixture.contexts[0]["study_id"]
        first = browser.new_context(viewport={"width": 1280, "height": 900})
        page = first.new_page()
        overlay = open_study(page, url, study_id)
        page.get_by_role("button", name="그리기", exact=True).click()
        page.get_by_role("menuitem", name="펜 그리기 (F)").click()
        box = overlay.bounding_box()
        assert box is not None, "The image overlay is not visible"
        x = box["x"] + box["width"] / 2
        y = box["y"] + box["height"] / 2
        save_path = re.compile(r"/api/v1/overlays/save$")
        with page.expect_response(save_path) as initial_save:
            page.mouse.move(x - 30, y + 40)
            page.mouse.down()
            page.mouse.move(x + 30, y + 40, steps=4)
            page.mouse.up()
        assert initial_save.value.ok
        first_drawing = initial_save.value.json()["drawings"][0]
        color = first_drawing["color"]
        pen = overlay.locator(f'path[stroke="{color}"]')
        expect(pen).to_have_count(1)
        original_path = pen.get_attribute("d")
        blocked_saves = []
        page.on("request", lambda r: blocked_saves.append(r.url) if save_path.search(r.url) else None)

        page.keyboard.press("Shift+H")
        image = page.locator(".image-area")
        expect(image).to_have_attribute("data-tool", "select")
        hidden_toggle = page.get_by_role("button", name="주석 숨김 중 (편집하려면 다시 표시)")
        expect(hidden_toggle).to_be_visible()
        for shortcut in ("f", "t", "l", "x", "Delete", "Control+z", "Control+y"):
            page.keyboard.press(shortcut)
        expect(hidden_toggle).to_be_visible()
        expect(image).to_have_attribute("data-tool", "select")
        page.mouse.move(x - 20, y)
        page.mouse.down()
        page.mouse.move(x + 20, y, steps=4)
        page.mouse.up()
        expect(pen).to_have_count(0)
        page.get_by_role("button", name="그리기", exact=True).click()
        expect(page.get_by_role("menuitem", name="펜 그리기 (F)")).to_be_disabled()
        expect(page.get_by_role("menuitem", name="돋보기 (M)")).to_be_enabled()
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="계측", exact=True)).to_be_disabled()
        expect(page.get_by_role("button", name="실행 취소", exact=True)).to_be_disabled()
        page.get_by_role("tab", name="측정 추적").click()
        expect(page.get_by_role("button", name=re.compile(r"펜.*삭제"))).to_be_disabled()
        expect(page.get_by_role("button", name="현재 프레임 전체 초기화")).to_be_disabled()
        assert not blocked_saves, "A hidden annotation action attempted to save"

        hidden_toggle.click()
        expect(pen).to_have_count(1)
        expect(pen).to_have_attribute("d", original_path)
        page.keyboard.press("f")
        expect(image).to_have_attribute("data-tool", "pen")
        with page.expect_response(save_path) as saving:
            page.mouse.move(x - 30, y)
            page.mouse.down()
            page.mouse.move(x, y - 20, steps=4)
            page.mouse.move(x + 30, y, steps=4)
            page.mouse.up()
        result = saving.value
        assert result.ok, f"Overlay save returned HTTP {result.status}"
        saved = result.json()
        assert saved["status"] == "saved"
        assert len(saved["drawings"]) == 2 and saved["drawings"][0] == first_drawing
        expect(pen).to_have_count(2)
        first.close()

        second = browser.new_context(viewport={"width": 1280, "height": 900})
        page = second.new_page()
        with page.expect_response(re.compile(r"/api/v1/overlays/load$")) as loading:
            overlay = open_study(page, url, study_id)
        result = loading.value
        assert result.ok, f"Overlay reload returned HTTP {result.status}"
        loaded = result.json()
        assert loaded["overlay_key"] == saved["overlay_key"]
        assert loaded["drawings"] == saved["drawings"]
        expect(overlay.locator(f'path[stroke="{color}"]').first).to_be_visible()
        second.close()
        browser.close()
    print("Browser smoke passed: bulk hide blocked shortcuts, pointer and annotation controls; showing restored the unchanged original, and both drawings reopened.")


if __name__ == "__main__":
    main()
