# Phase 6 B — 실모델 재현과 runtime 연결 (#113)

기준 `develop@a565469e`, 브랜치 `feature/phase6-B-runtime-wiring`. 교육·연구용이며 임상 성능을 주장하지 않는다.
Phase 5 기록은 [phase5-B-inference.md](phase5-B-inference.md).

## B6.1 — YOLO-World 인계 패키지 재현 (CT-08)

C가 넘긴 `yolo-handoff-candidate.zip`을 B의 PC에서 CPU로 다시 돌려 C의 결과와 비교했다. 결과 [b6.1-yolo-reproduction-2026-12-05.json](results/b6.1-yolo-reproduction-2026-12-05.json).

| 확인 | 결과 |
| --- | --- |
| ZIP SHA-256 | `9a60370a…c269`, #113과 같음 |
| 패키지 파일 19개(`SHA256SUMS`), `run.json`의 가중치·텍스트 특징 해시 | 모두 같음 |
| 별도 환경 | `D:/PACS-data/yolo-env`: Python 3.12, torch 2.15.0+cpu, torchvision 0.29.2+cpu, Ultralytics 8.4.225. PACS 환경과 학습 환경은 그대로 |
| 로딩 | C의 `ml_training.yolo_package.load`(해시·구조·버전 검사)로 `yoloworld-m-916793303af1-ta4ff4825` |
| 입력 | 시험 환자 12명 2,119단면. B의 전처리(`axial_mean2_p1_p99.9_u8_v1`) 결과가 C 입력과 원본 식별값이 같음 |
| 단면 결과, 점수 0.4 이상 | C 314개 = B 314개, 모두 짝지어짐. 좌표 차이 최대 0.005px, 점수 차이 최대 0.0004 |
| 단면 결과, 점수 0.001 이상 전체 | C 54,554개, B 54,546개 중 54,529개 짝지어짐. 남는 것은 점수가 거의 0인 상자뿐 |
| 3D 채점(0.4, 3D IoU 0.25) | 9/15 검출, 라벨에 없는 표시 17, 정밀도 하한 0.346, 재현율 0.600, F1 0.439, 평균 3D IoU 0.430, 크기 MAE 1.871 mm, 재현율 범위 0.400~0.833, 장비별 Kavo 2/5·Meyer 6/9·Newtom 1/1. **C의 값과 모두 같음** |

- 설정은 C의 인계 문서 그대로다: RGB PNG(k-1, k, k+1), imgsz 640, rect False, conf 0.001, NMS IoU 0.7, max_det 300, `centre_rows`로 좌표 0.5 보정. 23분(CPU).
- 차이는 C의 연구용 허용치(좌표 0.5px, 점수 0.01)보다 훨씬 작다. 팀 인수 허용치는 아직 합의 전이다.
- 시험 환자는 이미 결과를 아는 분할이다. 재현은 같은 입력에 같은 답이 나온다는 뜻이며 성능을 새로 검증한 것이 아니다.
- 패키지 안의 `cpu-example.cmd`(C의 PC 경로)는 실행하지 않고 같은 설정을 `verification/dental/yolo_reproduce.py`로 다시 만들었다. Ultralytics(AGPL-3.0)는 이 별도 환경에만 있다.

```bash
YOLO_OFFLINE=1 D:/PACS-data/yolo-env/Scripts/python.exe -I verification/dental/yolo_reproduce.py PACKAGE PREPARED C_ROWS.json OUT_ROWS.json REPORT.json
uv run --locked python -m ml_training.evaluate ARCHIVE LISTING LABELS OUT_ROWS.json OUT_3D.json --scores 0.4
```

## B6.2 — 2단계 공유 파일 연결

PM 사전 승인 범위(#113)의 공유 파일 4개만 바꿨다. `contracts.py`, `dental.ts`, `useDental.ts`, `firestore.rules`, API 응답 필드는 그대로다.

| 파일 | 변경 |
| --- | --- |
| `api/config.py` | `PACS_DENTAL_AI_MODE=runtime`과 `PACS_DENTAL_MODEL_DIR`, `PACS_DENTAL_WORKER_PYTHON`, `PACS_DENTAL_RUNTIME_FACTOR`, `PACS_DENTAL_RUNTIME_MIN_SCORE`, `PACS_DENTAL_RUNTIME_TIMEOUT_S`, `PACS_DENTAL_RUNTIME_MEMORY_MB`, `PACS_DENTAL_CALIBRATION_FILE` 설정. 기본값은 그대로 `off`, 플러그인 꺼짐 |
| `api/plugins_router.py` | 서버당 `RuntimeDetector` 하나(동시 실행·중복·캐시 공유), 분석과 저장 확인이 같은 검출기 사용, 승인된 보정 파일이 있으면 카드에 오차 범위 적용(모의 보정은 `mock` 모드에서만) |
| `deploy/jcloud/.env.example` | 위 설정의 예시와 설명 |
| `frontend/src/features/dental/draftStore.ts` | 보정된 카드를 기기에 임시 저장할 때 오차 범위·보정 버전·표본 수를 함께 검사. 보정 없는 카드는 `not_computed`만 허용 |

- runtime 추론은 `workers/dental_inference.py`를 별도 프로세스로 실행한다. `api/`, `plugins/`, `src/`는 `workers/`를 가져오지 않는다.
- 실패는 `inference_failed`, `inference_timeout`, `model_missing`, `model_mismatch`, `worker_missing`, `detector_off`로 나뉘어 `status: unavailable`, 원인 문구, `use: manual`로 돌아간다. 수동·전문가 계측은 계속 된다.
- JCloud는 PM 결정([phase6-model-license-decision.md](phase6-model-license-decision.md))대로 `precomputed`로 운영하고, runtime은 로컬·발표용 PC에서 쓴다.

### 시험

| 명령 | 결과 |
| --- | --- |
| `uv run --locked python -m unittest tests.test_architecture_boundaries` | 통과 |
| `cd frontend && npm run lint:boundaries` | 통과 |
| `tests/test_dental_wiring.py` | 별도 프로세스 5개(Linux 전용 메모리 시험 1개 포함) + API 4개: runtime 카드는 실제 예측이고 저장 때 다시 추론하지 않음, 실패·시간 초과는 원인과 함께 수동 전환, 설정 없으면 꺼짐, 보정은 맞는 예측에만 |
| `DentalPanel.test.tsx` | 보정 카드 임시 저장 검사 |

## B6.3 — 실모델 runtime 추론 검증

`verification/dental/runtime_real_check.py`로 두 모델의 실제 가중치를 서비스 경로(`build_runtime` → `RuntimeDetector` → `workers/` 별도 프로세스 → C의 후처리 → 엄격한 결과 검사)에 넣었다. 시험 환자 N09, K11(PACS가 여는 2배 축소 작업본, 계수 1). 결과 [b6.3-runtime-real-2026-12-05.json](results/b6.3-runtime-real-2026-12-05.json).

추론 단계는 모델 폴더의 `run.json`으로 고른다. Faster R-CNN은 `workers/dental_torch_rows.py`(학습 환경), YOLO-World(`schema: dental_yoloworld_candidate_v1`)는 `workers/dental_yolo_rows.py`(YOLO 환경, C의 `yolo_package.load`와 `centre_rows` 그대로)다. 두 단계 모두 입력은 축소 볼륨, 출력은 `[k,row0,col0,row1,col1,score]`이다. 모델이 자기 점수 기준을 기록하면(YOLO 0.4) 그것을 쓴다.

| 확인 | Faster R-CNN (`frcnn-…9bbbca1ce379`, 0.3) | YOLO-World (`yoloworld-m-…ta4ff4825`, 0.4) |
| --- | --- | --- |
| 모델 담당자 기록과 비교 | N09 1=1, K11 1=1 상자, 차이 0 | N09 2=2, K11 7=7 상자, 중심 0.0002 mm·크기 0.0004 mm·점수 0.0001 이하 |
| 첫 추론 / 캐시 응답 | 13~21초 / 0.02초, 같은 결과 | 124~182초 / 0.15~0.18초, 같은 결과 |
| 2초 제한 | `inference_timeout`(2.6초), 남은 worker 프로세스 0 | `inference_timeout`(2.8초), 남은 worker 프로세스 0 |
| 다른 원본의 결과 | `prediction_invalid`로 거절 | `prediction_invalid`로 거절 |
| 가중치 4바이트 변경 | 실행 전 `model_mismatch` | 실행 전 `model_mismatch` |
| 추론 환경 없음 | `worker_missing` | `worker_missing` |
| 실패 뒤 수동 계측 | 4.0·3.0·5.0 mm 그대로 | 4.0·3.0·5.0 mm 그대로 |

- 메모리 상한(`RLIMIT_AS`)은 Linux에서만 걸린다. `tests/test_dental_wiring.py`의 Linux 전용 시험이 PR #117 CI(Ubuntu)에서 실행되어 통과했다(CI skip 18, Windows skip 19).
- YOLO 결과의 아주 작은 차이는 C의 GPU 결과와 B의 CPU 결과 차이다(B6.1).
- 시간은 이 PC(CPU 4스레드) 기준이다. JCloud는 PM 결정대로 `precomputed`로 운영한다.

## B6.4 — 보정 표기와 검토 저장 E2E

`verification/dental/b_review_demo.py`를 Chrome으로 실행했다. 안 1만 켬(`dental-measurement`)과 둘 다 켬, 각각 mock과 precomputed, 모두 4가지가 통과했다. 결과 [b6.4-review-demo-2026-12-05.json](results/b6.4-review-demo-2026-12-05.json).

- 예측 불러오기 → 카드에 "오차 범위 미산출"과 "검출 점수 … (계측 오차 아님)" 표시 → "고쳐서 수동으로 추가"로 수정본 추가(AI 원본 카드 유지) → 사유 입력 후 저장(버전 1) → 새 창에서 다시 열기: AI 원본과 수정본 모두 복원.
- 저장 전에 먼저 열어 둔 다른 창이 늦게 저장하면 HTTP 409 `stale_version`으로 거절되고 "다른 창에서 먼저 저장했습니다"가 표시된다. 앞의 저장은 그대로다.
- 합성 턱뼈와 로컬 가짜 저장소로 했다. precomputed 파일은 알려진 상자로 만든 합성 파일이며 모델 결과가 아니다. 실제 모델 결과는 B6.3에서 확인했다.

