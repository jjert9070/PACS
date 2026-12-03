"""Read-only loopback dashboard for a local training run. Never serves weights or original data."""

import argparse
import csv
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


HTML = """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>PACS 실시간 학습</title><style>
:root{color-scheme:dark;--bg:#0b111b;--panel:#151f2e;--line:#2e3d52;--ink:#eff5fc;--muted:#adbbce;--accent:#6be3b4}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:1rem/1.6 system-ui,sans-serif}
main{max-width:1440px;margin:auto;padding:clamp(1rem,3vw,2.5rem)}header{display:flex;justify-content:space-between;align-items:center;gap:1rem;flex-wrap:wrap}
h1{font-size:clamp(1.7rem,3vw,2.5rem);margin:0}h2{font-size:1.15rem;margin:0}p{margin:.5rem 0;color:var(--muted)}
.tag{color:var(--accent);border:1px solid var(--line);border-radius:2rem;padding:.4rem 1rem}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:1rem;margin:1.5rem 0}
.card,.panel{background:var(--panel);border:1px solid var(--line);border-radius:1rem;padding:1rem}.value{font-size:1.6rem;font-weight:650;color:var(--ink)}
.layout{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(20rem,1fr);gap:1rem}.panel{min-width:0}.photo{width:100%;max-height:70vh;object-fit:contain;background:black;border-radius:.5rem;margin-top:1rem}
.wide{margin-top:1rem}.graph{width:100%;background:white;border-radius:.5rem;margin-top:1rem}.validation{max-height:60vh}progress{width:100%;height:.8rem;accent-color:var(--accent)}
button{font:inherit;background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:.5rem;padding:.4rem .8rem;cursor:pointer}button:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
@media(max-width:850px){.layout{grid-template-columns:1fr}.cards{grid-template-columns:repeat(2,1fr)}}
</style><main><header><div><p>LOCAL GPU / PYTORCH</p><h1>치아 결손 검출 모델 학습</h1></div><span class="tag" id="state">연결 중</span></header>
<p id="modelName">모델 정보 확인 중 / 학습 50명 / 검증 13명</p>
<div class="cards"><div class="card"><p>현재 에폭</p><div class="value" id="epoch">—</div></div><div class="card"><p>전체 진행률</p><div class="value" id="percent">—</div></div><div class="card"><p>최근 검증 mAP50</p><div class="value" id="map">—</div></div><div class="card"><p>최근 검증 재현율</p><div class="value" id="recall">—</div></div></div>
<progress id="bar" value="0" max="100" aria-label="학습 진행률"></progress><p id="detail"></p>
<div class="layout wide"><section class="panel"><header><h2>실제 학습 배치 사진</h2><button id="refresh">지금 새로고침</button></header>
<p>상자는 전문가 정답입니다. 모델의 예측 상자가 아닙니다.</p><img class="photo" id="train" alt="최근 실제 학습 배치와 전문가 정답 박스"><p id="photoTime">최근 저장본 확인 중</p></section>
<section class="panel"><h2>실제 검증 사진 비교</h2><p>정답과 모델 예측의 고정 비교 자료입니다.</p><img class="photo validation" id="validation" src="/images/validation" alt="정답과 모델 예측 비교"><p id="validationCaption">모델 정보 확인 중</p></section></div>
<section class="panel wide"><h2>Loss와 실제 검증 성능</h2><img class="graph" id="curves" alt="학습 Loss와 검증 mAP 그래프"><p>검증 수치는 에폭 종료 후 갱신됩니다. 일반 분류 Accuracy와 다른 검출 지표입니다. 불완전 라벨로 정밀도와 mAP 해석에 한계가 있습니다.</p></section>
<p>이 PC에서만 열리는 읽기 전용 화면입니다. 시험 12명과 보정 9명은 학습에 사용하지 않습니다. 화면은 5초마다 확인하며 사진은 실제 저장 시각이 바뀔 때 갱신합니다.</p></main>
<script>
let lastPhoto=0;const el=id=>document.getElementById(id);const pct=n=>(100*n).toFixed(2)+'%';
async function update(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error('연결 실패');const d=await r.json();
el('state').textContent=d.finished?(d.pipeline_stage==='evaluating_ensemble'?'모델 학습 완료 / 앙상블 비교 중':(d.stop_reason==='early_stopping'?'정상 종료 (조기 종료)':'학습 완료')):(d.stale?'업데이트 지연 확인 필요':'학습 기록 연결됨');el('epoch').textContent=d.epoch+' / '+d.epochs_planned;el('percent').textContent=d.percent.toFixed(2)+'%';el('bar').value=d.percent;
el('modelName').textContent=d.architecture+' / RTX 5060 Laptop / 학습 50명 / 검증 13명';
el('validationCaption').textContent=d.ensemble_examples?'왼쪽부터 정답, YOLO12m, YOLO-World, 앙상블입니다.':'기존 YOLO12m의 고정 검증 사진입니다. 새 YOLO-World 또는 앙상블의 결과가 아닙니다.';
el('map').textContent=d.metrics?pct(d.metrics.map50):'검증 대기';el('recall').textContent=d.metrics?pct(d.metrics.recall):'검증 대기';
el('detail').textContent=d.step+' / '+d.total+' 배치 완료 · 최근 검증 '+d.completed_epochs+'에폭 · 배치 크기 '+d.batch_size;
if(d.finished)el('detail').textContent+=' / 학습 종료 / 최고 검증 모델: '+d.best_epoch+'에폭';
if(d.photo&&d.photo.time!==lastPhoto){el('train').src='/images/training?v='+d.photo.time;lastPhoto=d.photo.time;}
el('photoTime').textContent=d.photo?'사진 저장: '+new Date(d.photo.time*1000).toLocaleString('ko-KR')+' · '+d.photo.age+'초 전 · 학습 배치 '+d.photo.batch:'아직 저장된 배치 사진 없음';
el('curves').src='/images/curves?v='+d.curves_time;
}catch(e){el('state').textContent='연결 확인 필요';el('detail').textContent=e.message;}}
el('refresh').onclick=update;update();setInterval(update,5000);
</script></html>""".replace(
    "YOLO12m ·", "YOLO12m /"
).replace(
    " · ", " / "
)


def latest_photo(run):
    pictures = list((run / "run").glob("train_batch*.jpg"))
    return max(pictures, key=lambda p: p.stat().st_mtime) if pictures else None


def _read_csv_rows(csv_path):
    if not csv_path.exists():
        return []
    with csv_path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def status(run):
    progress = json.loads((run / "progress.json").read_text(encoding="utf-8"))
    rows = _read_csv_rows(run / "run/results.csv")
    row = rows[-1] if rows else None
    completion_path = run / "candidate.json"
    completion = (
        json.loads(completion_path.read_text(encoding="utf-8"))
        if completion_path.exists()
        else {}
    )
    finished = completion.get("training_completed", False)
    experiment_path = run / "experiment.json"
    experiment = (
        json.loads(experiment_path.read_text(encoding="utf-8"))
        if experiment_path.exists()
        else {}
    )
    planned = experiment.get("epochs_planned", completion.get("epochs_planned", 100))
    per_epoch = max(1, experiment.get("batches_per_epoch", 325))
    pipeline_path = run.parent / "pipeline.json"
    pipeline = (
        json.loads(pipeline_path.read_text(encoding="utf-8"))
        if pipeline_path.exists()
        else {}
    )
    step = (
        int(
            completion["epochs_completed"]
            * progress["total"]
            / max(1, completion["epochs_planned"])
        )
        if finished
        else progress["step"]
    )
    photo = latest_photo(run)
    stamp = photo.stat().st_mtime if photo else 0
    return {
        "epoch": completion["epochs_completed"]
        if finished
        else min(planned, int(max(0, step - 1) // per_epoch) + 1),
        "architecture": experiment.get(
            "architecture", completion.get("architecture", run.name)
        ),
        "epochs_planned": planned,
        "batch_size": experiment.get("batch_size", 5),
        "pipeline_stage": pipeline.get("stage"),
        "ensemble_examples": (run.parent / "comparison/examples.png").exists(),
        "step": step,
        "total": progress["total"],
        "percent": 100 * step / progress["total"],
        "finished": finished,
        "stop_reason": completion.get("stop_reason"),
        "best_epoch": completion.get("best_epoch"),
        "completed_epochs": int(row["epoch"]) if row else 0,
        "metrics": {
            "map50": float(row["metrics/mAP50(B)"]),
            "recall": float(row["metrics/recall(B)"]),
        }
        if row
        else None,
        "photo": {
            "time": stamp,
            "age": int(time.time() - stamp),
            "batch": int(re.search(r"batch(\d+)", photo.name)[1]),
        }
        if photo
        else None,
        "stale": not finished
        and time.time() - (run / "training.log").stat().st_mtime > 180,
        "curves_time": (run / "learning-curves.png").stat().st_mtime
        if (run / "learning-curves.png").exists()
        else 0,
    }


def serve(run, comparison, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") not in (
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            ):
                self.send_error(403)
                return
            route = urlsplit(self.path).path
            try:
                if route == "/":
                    body, kind = HTML.encode("utf-8"), "text/html; charset=utf-8"
                elif route == "/api/status":
                    body, kind = (
                        json.dumps(status(run), allow_nan=False).encode(),
                        "application/json",
                    )
                elif route in (
                    "/images/training",
                    "/images/curves",
                    "/images/validation",
                ):
                    path = {
                        "/images/training": latest_photo(run),
                        "/images/curves": run / "learning-curves.png",
                        "/images/validation": run.parent / "comparison/examples.png"
                        if (run.parent / "comparison/examples.png").exists()
                        else comparison,
                    }[route]
                    if path is None:
                        self.send_error(404)
                        return
                    body, kind = (
                        path.read_bytes(),
                        "image/jpeg" if path.suffix == ".jpg" else "image/png",
                    )
                else:
                    self.send_error(404)
                    return
            except (OSError, ValueError, KeyError):
                self.send_error(503, "training output not ready")
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    print(f"Local training dashboard: http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("comparison", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    serve(args.run, args.comparison, args.port)
