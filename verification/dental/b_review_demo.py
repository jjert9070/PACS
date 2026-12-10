"""#105 B4.2/B4.3, #113 B6.4: the whole plan 1 flow in Chrome, mock and precomputed, panorama on and off.

B6.4 adds: the card says the error range is not computed and the score is not a measurement error, and a stale
window that saves after another window is refused (409 stale_version) without losing the first save.

Run after `npm run build` (frontend built with PACS_FIREBASE_PROJECT_ID=p):
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.dental.b_review_demo OUT.json
Synthetic jaw and local fake storage only. The precomputed file is written here from a known box: it shows the
file path works, it is not a model result.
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
from urllib.request import Request, urlopen

from fastapi.staticfiles import StaticFiles
import numpy as np
from PIL import Image
from playwright.sync_api import expect, sync_playwright
import uvicorn

from api.config import ApiSettings
from api.main import create_app
from experiments.dental_cpr_example import arch_point
from firebase_client import FirebaseRequestError
from dicom_input import read_dicom
from plugins.contracts import OrientedBox, SpatialFinding
from plugins.dental_measurement.runtime import PREPROCESSING_VERSION
from verification.comparison_fixture import ComparisonFixture
import verification.dental.dental_browser_smoke as smoke

DEMO_VERSION = "synthetic-precomputed-demo-v1"


@contextmanager
def serve(dist, fixture, plugins, mode, folder):
    def verify(_key, token):
        if token != fixture.session.id_token:
            raise FirebaseRequestError(401)
        return fixture.session

    settings = ApiSettings("p", "test", fixture.root, plugins=plugins, dental_ai_mode=mode,
                           dental_prediction_dir=folder)
    app = create_app(settings=settings, token_verifier=verify)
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


def opened_source(url, fixture):
    """The originals as the PACS opened them (its own snapshot), asked through the real API."""
    sample = read_dicom("x.dcm", (Path(__file__).resolve().parents[2] / "samples/dicom/ct_phantom.dcm").read_bytes())
    body = {"study_id": smoke.STUDY, "series_uid": smoke.SERIES, "issuer": sample.patient_issuer,
            "patient_id": sample.patient_id, "request_id": "demo"}
    request = Request(url + "/api/v1/plugins/source", json.dumps(body).encode(), method="POST",
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + fixture.session.id_token})
    with urlopen(request, timeout=60) as answer:
        return json.loads(answer.read())


def write_prediction(folder, source):
    """A known box at one tooth gap, bound to the originals the PACS opened."""
    gap = arch_point(float(np.linspace(-1.25, 1.25, 14)[4]))
    box = OrientedBox((float(gap[0]), float(gap[1]), float(gap[2])), (5.0, 4.0, 8.0),
                      ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))
    snapshot = source["source_snapshot_id"]
    finding = SpatialFinding("demo-1", source["series_uid"], source["frame_of_reference_uid"], snapshot,
                             box.center_mm, box.size_mm, box.axes_lps, "ai_prediction", None, DEMO_VERSION, 0.82)
    data = {"schema": "dental_predictions_v1", "model_version": DEMO_VERSION,
            "preprocessing_version": PREPROCESSING_VERSION, "source_snapshot_id": snapshot,
            "findings": [finding.to_dict()]}
    (folder / (snapshot.removeprefix("sha256:") + ".json")).write_text(json.dumps(data), encoding="utf-8")


def red_pixels(page):
    """Pixels of the AI box colour in the 3D pane."""
    shot = page.locator(".mpr-cell").nth(3).locator("canvas").screenshot()
    red, green, blue = np.array(Image.open(BytesIO(shot)).convert("RGB"), int).transpose(2, 0, 1)
    return int(((red > 180) & (red - green > 100) & (red - blue > 60)).sum())


def review(page, label):
    """Load predictions, check the card and 3D label, edit one box into a manual copy, save with a reason."""
    page.get_by_role("tab", name="치과").click()
    page.get_by_role("button", name="이 시리즈로 시작").click()
    expect(page.get_by_text("계측 결과가 없습니다.")).to_be_visible(timeout=30000)
    page.get_by_role("button", name=re.compile("(모의 예측|AI 예측) 불러오기")).click()
    card = page.get_by_label(f"계측 카드 {label}")
    expect(card).to_be_visible(timeout=30000)
    text = card.inner_text()
    box_label = page.locator(".mpr-box-label").inner_text()
    page.wait_for_timeout(800)
    pixels = red_pixels(page)
    card.get_by_role("button", name="고쳐서 수동으로 추가").click()
    page.get_by_label("크기 축1").fill("4")
    page.get_by_role("button", name="박스 추가").click()
    expect(page.get_by_label("계측 카드 수동")).to_be_visible(timeout=30000)
    page.get_by_label("수정 사유").fill("시연: 축1 수정")
    page.get_by_role("button", name="검토 후 저장").click()
    expect(page.get_by_text("버전 1(으)로 저장했습니다.")).to_be_visible(timeout=30000)
    return {"card_text": " ".join(text.split()), "box_label": box_label, "red_box_pixels": pixels,
            "manual_card": " ".join(page.get_by_label("계측 카드 수동").inner_text().split())}


def start(page):
    """A second window that opens the review before the first window saves."""
    page.get_by_role("tab", name="치과").click()
    page.get_by_role("button", name="이 시리즈로 시작").click()
    expect(page.get_by_text("계측 결과가 없습니다.")).to_be_visible(timeout=30000)


def stale_save(page):
    """That window now saves its own box: the server must refuse it as stale."""
    page.get_by_role("button", name="현재 MPR 위치를 중심으로").click()
    page.get_by_role("button", name="박스 추가").click()
    expect(page.get_by_label("계측 카드 수동")).to_be_visible(timeout=30000)
    page.get_by_label("수정 사유").fill("시연: 늦은 저장")
    with page.expect_response(re.compile("findings/save$")) as answer:
        page.get_by_role("button", name="검토 후 저장").click()
    expect(page.get_by_text("다른 창에서 먼저 저장했습니다")).to_be_visible(timeout=30000)
    return {"stale_save_status": answer.value.status, "stale_save_code": answer.value.json()["detail"]["code"]}


def reopened(page, label):
    page.get_by_role("tab", name="치과").click()
    page.get_by_role("button", name="이 시리즈로 시작").click()
    expect(page.get_by_text("저장 버전 1")).to_be_visible(timeout=30000)
    return {"ai_card_back": page.get_by_label(f"계측 카드 {label}").count() == 1,
            "manual_card_back": page.get_by_label("계측 카드 수동").count() == 1,
            "panorama_section": page.get_by_text("파노라마 (CPR)").count()}


def main(out):
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    runs = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("PACS_E2E_BROWSER_CHANNEL"))
        for mode, label in (("mock", "모의값 (모델 결과 아님)"), ("precomputed", "AI 예측")):
            for plugins in (("dental-measurement", "dental-panorama"), ("dental-measurement",)):
                with TemporaryDirectory() as root, TemporaryDirectory() as predictions, \
                        ComparisonFixture(root) as fixture, \
                        patch("dental_finding_store._request", side_effect=fixture.cloud.reviews):
                    smoke.register_jaw(fixture)
                    with serve(dist, fixture, plugins, mode, Path(predictions)) as url:
                        write_prediction(Path(predictions), opened_source(url, fixture))
                        errors = []
                        result = {"mode": mode, "panorama_on": "dental-panorama" in plugins}
                        stale_context = browser.new_context(viewport={"width": 1440, "height": 950})
                        stale = stale_context.new_page()
                        stale.on("pageerror", lambda e: errors.append(str(e)))
                        smoke.open_volume(stale, url)
                        start(stale)
                        for step in (review, reopened):
                            context = browser.new_context(viewport={"width": 1440, "height": 950})
                            page = context.new_page()
                            page.on("pageerror", lambda e: errors.append(str(e)))
                            smoke.open_volume(page, url)
                            result.update(step(page, label))
                            context.close()
                            if step is review:
                                result.update(stale_save(stale))
                                stale_context.close()
                        result["page_errors"] = errors
                runs.append(result)
                print(json.dumps(result, ensure_ascii=False), flush=True)
        browser.close()
    for run in runs:
        assert run["red_box_pixels"] > 50 and not run["page_errors"], run
        assert run["ai_card_back"] and run["manual_card_back"], run
        assert run["panorama_section"] == int(run["panorama_on"]), run
        assert ("모의값" in run["box_label"]) == (run["mode"] == "mock"), run
        assert (DEMO_VERSION in run["card_text"]) == (run["mode"] == "precomputed"), run
        assert math.isclose(float(re.search(r"축1 ([\d.]+) mm", run["manual_card"]).group(1)), 4.0), run
        assert "오차 범위 미산출" in run["card_text"] and "(계측 오차 아님)" in run["card_text"], run
        assert (run["stale_save_status"], run["stale_save_code"]) == (409, "stale_version"), run
    Path(out).write_text(json.dumps({"runs": runs, "data": "synthetic jaw, local fake storage",
                                     "precomputed_file": "written from a known box, not a model result"},
                                    ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"B review demo passed: {len(runs)} runs (mock/precomputed x panorama on/off).")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "b-review-demo.json")
