# Phase 5 B — 실제 추론 연결 (#105)

기준 커밋 `7ead87f`(공통 계약 PR #103). 교육·연구용이며 임상 성능을 주장하지 않는다. 시험은 모두 합성 볼륨과 가짜 worker로 했다.

## 지금 된 것

| WBS | 내용 | 위치 |
| --- | --- | --- |
| B1.1 | 세 검출기(mock, precomputed, runtime)가 `detect(volume) -> list[SpatialFinding]`과 `dental_predictions_v1`을 그대로 따른다. C의 `write_predictions` 출력이 파일 경로와 live 경로에서 같은 결과로 읽힌다. | `tests/test_dental_runtime.py` `ContractTests` |
| B1.2 | `RuntimeDetector`: 주입한 worker가 돌려준 결과만 검사해서 보여 준다. Core에 torch를 넣지 않는다. | `plugins/dental_measurement/runtime.py` |
| B1.3 | 모델 버전, 전처리 버전, 가중치 SHA-256, 원본 스냅샷을 확인한다. 파일과 live 결과는 같은 검사 함수 `read_predictions`를 쓴다. | `detector.py`, `runtime.py` |

- 기존 `PrecomputedDetector`도 같은 검사 함수를 쓰도록 바꿨다. 동작은 그대로이고, 하나만 더 엄격해졌다. **상자가 없는 모의 버전 파일**은 전에는 "0건"으로 통과했는데, 이제 거절된다.
- 모델 카드(`ModelCard`)는 `mock-` 버전과 잘못된 SHA-256 형식을 받지 않는다.

## 오류 코드

모든 실패는 `DetectorUnavailable(code)`이다. 기존 API는 이 예외를 `status: "unavailable"`과 수동 fallback으로 바꾼다. 실패를 빈 결과로 보여 주지 않는다.

| code | 언제 | 결과 |
| --- | --- | --- |
| (없음) | worker가 정상 응답, 상자 0개 | 빈 목록. "찾은 것 없음"이며 실패가 아니다 |
| `model_missing` | 가중치 파일이 없음 | worker를 부르지 않는다 |
| `model_mismatch` | 가중치 SHA-256이 기록과 다름 | worker를 부르지 않는다 |
| `volume_too_large` | 복셀 수가 한도 초과 | worker를 부르지 않는다 |
| `inference_running` | 같은 원본의 추론이 진행 중 | 중복 실행 방지 |
| `inference_busy` | 동시 실행 한도 초과 | 줄 세우지 않고 바로 거절 |
| `inference_timeout` | 제한 시간 초과 | 늦게 온 답은 버린다. 자리는 worker가 실제로 끝날 때 반납 |
| `inference_failed` | worker 예외 | 원인 메시지는 화면에 내보내지 않는다 |
| `prediction_invalid` | 형식, 모델·전처리 버전, 원본, 좌표, 중복 ID, 64건 초과, 모의 버전 | 거절 |

## 시험

```bash
uv run --locked python -m unittest tests.test_dental_runtime tests.test_plugins_api tests.test_dental_measurement tests.test_architecture_boundaries
```

- `tests/test_dental_runtime.py` 12개: 정상 1건·여러 건·0건, 잘못된 답 18가지, 가중치 누락·변경, worker 실패 후 수동 계측 유지, 시간 초과·늦은 답·중복·동시 실행, 볼륨 한도.
- 코드를 일부러 망가뜨린 7가지(전처리 검사 제거, 모델 버전 검사 제거, 중복 방지 제거, 시간 초과 제거, 가중치 검사 제거, 실패를 답으로 처리, 모의 버전 허용)를 시험이 모두 잡는 것을 확인했다.

## 추론 프로세스와 축 이름 (B 영역, PR #107)

PM과 합의해 B 영역 부분만 이 브랜치에 넣고, 공유 파일 연결은 이 PR이 병합된 뒤 별도 PR로 낸다.

| WBS | 이 브랜치에 들어간 것 | 시험 |
| --- | --- | --- |
| B1.4 (부품) | `worker.py`의 `ProcessWorker`·`build_runtime`: `workers/dental_inference.py`를 별도 프로세스로 실행해 C의 전처리·모델·3D 병합을 그대로 호출한다. 시간 초과 시 하위 프로세스까지 종료하고, Linux에서는 `RLIMIT_AS`로 메모리를 제한한다. `RuntimeDetector`는 같은 원본의 결과를 캐시해 다시 추론하지 않는다. | `tests/test_dental_wiring.py` |
| B1.5 (부품) | 실패를 `inference_failed`, `inference_timeout`, `model_missing`, `model_mismatch`, `worker_missing`으로 나눈다. 정상 0건은 빈 목록이다. | `tests/test_dental_wiring.py` |
| B2.2 | 화면에 저장·작성된 치열 곡선이 있으면 상자에 가장 가까운 곡선 구간의 방향(근원심)과 곡선의 `up`(높이)으로 축 이름을 붙인다. 모든 축이 20° 안일 때만이며 "(치열 곡선 기준)"을 붙인다. 파노라마 코드는 가져오지 않는다. | `DentalPanel.test.tsx` |
| B3.1 (부품) | `describe`가 보정을 받아 카드에 오차 범위를 붙일 수 있다. 실제로 적용하는 것은 라우터 연결 뒤다. | `tests/test_dental_b2.py` |

- `workers/`는 PACS가 별도 프로세스로만 실행하는 스크립트다. `api/`, `plugins/`, `src/`는 가져오지 않는다(`tests/test_architecture_boundaries.py` 통과).
- 공유 파일은 바꾸지 않았다. 기본값 `PACS_PLUGINS` 꺼짐과 `off`·`mock`·`precomputed` 동작은 그대로이고, `runtime` 모드는 라우터 연결 전에는 켜지지 않는다.
- 실제 Faster R-CNN 가중치로 새 경로(`build_runtime` → 프로세스 → C 후처리)를 시험 환자 2명에 돌려 학습 환경 결과와 같음을 확인했다.
- 한계: Windows에는 메모리 상한이 없다(시간 상한과 프로세스 종료는 동작). JCloud 루트 디스크(6GiB)에는 torch 환경을 둘 공간이 부족할 수 있다.

### 다음 PR (공유 파일, 승인 대기)

`api/config.py`(runtime 설정), `api/plugins_router.py`(추론기 하나와 보정 연결), `deploy/jcloud/.env.example`, `frontend/src/features/dental/draftStore.ts`(보정 카드 임시 저장). 이것이 들어가면 B1.4, B1.5, BT-03, B3.1이 서비스에서 동작한다.

### 처음 제안 (참고)

1. `api/config.py`: `PACS_DENTAL_AI_MODE=runtime`과 모델 카드 위치(`run.json`, `SHA256SUMS`, 가중치 경로) 설정. 기본값은 계속 `off`.
2. `plugins/dental_measurement/detector.py`의 `build_detector`에 `runtime` 추가. 라우터가 요청마다 새로 만들지 않도록 프로세스당 하나를 둔다(중복·동시 실행 한도가 공유되어야 함). 이 부분만 `api/plugins_router.py` 변경이 필요하다.
3. worker 규격(C와 합의): 별도 Python 환경의 프로세스. 입력은 PACS가 연 볼륨의 임시 파일(npz)과 모델 카드, 출력은 `dental_predictions_v1` JSON. 사용자 입력을 쉘 명령에 넣지 않고 정해진 경로만 읽는다. 시간과 메모리 상한은 프로세스 쪽에서 강제한다(스레드는 강제 종료할 수 없음).
4. 새 상태 코드(`inference_timeout` 등)를 화면 문구에 연결하는 것은 `dental.ts` 공유 파일 변경이다. → 서버가 원인 문구를 함께 보내므로 `dental.ts` 변경 없이 해결했다.

## B2 — 3D 계측 카드

| WBS | 내용 | 근거 |
| --- | --- | --- |
| B2.1 | 기존 3D 상자 표시와 축별 길이·부피 계측을 재사용했다(새로 만들지 않음). 실제 예측 경로와 모의 상자 모두 카드와 3D 화면에 나온다. | `tests/test_dental_measurement.py`, `tests/test_plugins_api.py`, `verification/dental/dental_browser_smoke.py` |
| B2.2 | `anatomy.axis_names`: 치열 접선과 높이 방향이 주어지고 모든 상자 축이 20° 안에 있을 때만 근원심·협설·높이라 부른다. 아니면 축1·축2·축3. | `plugins/dental_measurement/anatomy.py`, `tests/test_dental_b2.py` |
| B2.3 | 카드는 검출 점수를 "계측 오차 아님"으로 따로 쓰고, 오차 범위는 보정이 있을 때만 쓴다. 신경관까지의 뼈 높이 기능은 없다. | `DentalPanel.tsx`, `DentalPanel.test.tsx` |
| B2.4 | `calibration.py`: 보정 파일이 같은 모델·전처리·계측 방법이고, 점수 구간의 환자 수가 최소 이상일 때만 오차 범위를 붙인다. 그 밖에는 `not_computed`. 모의 보정 파일(`docs/handoff/b-mock-calibration.json`)은 `allow_mock`일 때만 읽히고 "모의 보정 (실제 보정 아님)"으로 표시된다. | `plugins/dental_measurement/calibration.py`, `tests/test_dental_b2.py`, `DentalPanel.test.tsx` |

- 보정 파일 형식(`dental_calibration_v1`)은 **제안**이다. 계약 §3의 calibration.json에 맞춰 C와 확정해야 한다.
- 화면에는 축 이름을 아직 바꾸지 않았다. 치열 접선은 A의 곡선에서 와야 하고, 카드에 새 필드를 더하는 것은 공유 계약 변경이다.
- 실제 API는 아직 보정을 적용하지 않는다(라우터가 보정 파일을 모름). 그래서 지금 실서비스 카드는 모두 "오차 범위 미산출"이다.
- 보정된 카드를 기기에 임시 저장하는 경로(`draftStore.ts`)는 오차 범위가 없는 카드만 받는다. 보정이 실제로 연결될 때 함께 바꿔야 한다.
- 일부러 망가뜨린 8가지 중 7가지를 시험이 잡았다. 남은 하나(수동 상자에 보정 적용)는 수동 상자가 검출 점수를 가질 수 없어 앞에서 이미 걸러진다.

## B3 — 사용자 검토

| WBS | 내용 | 근거 |
| --- | --- | --- |
| B3.1 | 카드에 보정 버전·표본 수와 함께 오차 범위를 쓰고, 보정이 낮은 신뢰도라고 한 카드를 맨 위에 둔다. 보정이 없으면 "미산출"이며 낮은 신뢰도로 치지 않는다. | `DentalPanel.tsx` `errorRange`, `reviewFirst` |
| B3.2 | AI·전문가 카드의 "고쳐서 수동으로 추가": 원본 값을 수동 박스 칸에 넣고, 고친 상자는 **새 수동 카드**로 추가된다. 원본 AI 카드(모델 버전·점수)는 그대로 남는다. 저장은 수정 사유가 있어야 되고, 저장된 버전과 사유가 확정 기록이다. Z축으로만 돈 상자만 고칠 수 있고, 기울어진 상자는 거절한다. | `DentalPanel.tsx`, `DentalPanel.test.tsx` |
| B3.3 | 기존 저장 API 재사용: 버전 충돌(409), 같은 저장 재시도, 사유 필수, 위조된 AI 결과 거절, 다른 사용자 차단. 저장된 `SpatialFinding`은 `findings/load`로 A의 파노라마가 같은 원본일 때만 그린다. | `tests/test_plugins_api.py` `StorageApiTests`, `PanoramaApiTests`, `tests/test_dental_b3.py` |

- BT-06: AI 원본과 수동 수정본을 함께 저장하고 다시 열면 출처·모델 버전·사유가 그대로다. 수동 상자를 AI 결과로 바꿔 저장하면 422, 늦은 저장은 409, 다른 사용자의 조회·덮어쓰기는 막힌다(`tests/test_dental_b3.py`).
- BT-07: 분석 중 여러 번 눌러도 요청은 하나, 다른 시리즈·다른 원본·이전 요청의 늦은 답은 버리고, 패널을 닫은 뒤 온 답도 버린다. 파노라마(안 4)를 끈 상태에서도 계측·저장이 된다(`DentalPanel.test.tsx`). 서버는 두 번째 무거운 요청에 429를 준다(`test_plugins_api.py`).
- 확정은 별도 상태가 아니라 **사유가 있는 저장 버전**이다. 확정 상태를 따로 두려면 저장 계약 변경이 필요하다.
- B3.1은 실제 API가 보정 파일을 읽지 않아 실서비스에서는 아직 나타나지 않는다.

## B4 — 독립 검증

| WBS | 내용 | 근거 |
| --- | --- | --- |
| B4.1 | 합성 정답 상자(비등방 간격·회전·칠한 팬텀), 잘못된 좌표·원본·축·단위, 정상 0건, 가짜 worker 실패·시간 초과 | `tests/test_dental_measurement.py`, `tests/test_dental_runtime.py`, `tests/test_dental_b2.py`, `tests/test_plugins_api.py` |
| B4.2 | 새 가중치 없이 Chrome에서 끝까지 시연: 예측 불러오기 → 카드·3D 상자·출처 글자 → 고쳐서 수동 추가 → 사유 저장 → 새 창에서 다시 열기. mock은 "모의값 (모델 결과 아님)", precomputed는 "AI 예측"과 버전으로 표시된다 | `verification/dental/b_review_demo.py`, 결과 [b-review-demo-2026-12-02.json](results/b-review-demo-2026-12-02.json) |
| B4.3 | 파노라마(안 4)를 끈 상태에서도 같은 흐름이 통과. unittest·Vitest·경계 검사·Chrome 치과·MPR 시험 통과 | 같은 결과 파일(`panorama_on: false`), 커밋별 시험 기록 |

```bash
cd frontend && PACS_FIREBASE_PROJECT_ID=p npm run build && cd ..
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.dental.b_review_demo OUT.json
```

- precomputed 시연의 예측 파일은 **알고 있는 상자로 직접 만든 파일**이다. 파일 경로가 작동함을 보이는 것이며 모델 결과가 아니다. 버전 이름도 `synthetic-precomputed-demo-v1`로 구분했다.
- 실제 모델 예측으로 같은 API를 거친 대조는 Phase 4의 시험 환자 12명 결과(12/12 일치)가 있다([ai-baseline-2026-12-01.json](results/ai-baseline-2026-12-01.json)).
- 화면 캡처 파일은 저장소에 넣지 않았다. 필요하면 시연 스크립트로 다시 만든다.

## BT-08 — 학습 환경과 서비스 경로의 같은 입력 비교

Phase 4에서 학습한 기준 모델 `frcnn-r18fpn-scratch-9bbbca1ce379`(가중치 SHA-256 `9bbbca1c…2962`, 기록과 일치)로 했다. 이 가중치는 Git 밖(`D:/PACS-data/dental-runs/final`)에 있다.

- 서비스 경로: PACS가 연 볼륨 → `RuntimeDetector`(가중치 해시 확인) → 별도 torch 환경의 하위 프로세스(`verification/dental/train_env_worker.py`, C의 `build_model`·`detect` 그대로) → C의 후처리(`findings_from_rows`, 문턱 0.3) → 엄격한 결과 검사.
- 학습 경로: 12월 1일 `ml_training/detect.py`가 만든 시험 환자 출력.
- 결과: 시험 환자 **12명 모두 같음**. 원시 행 638개의 최대 차이 0, 3D 상자 33개 = 33개, 중심·크기·점수 차이 0. 환자당 약 10~16초(CPU). 결과 [bt08-runtime-vs-training-2026-12-02.json](results/bt08-runtime-vs-training-2026-12-02.json).
- 같은 CPU, 같은 스레드 수에서 잰 값이다. 다른 PC나 GPU에서는 부동소수 차이가 날 수 있어, 허용 오차는 C와 정해야 한다.
- 원본은 MD5가 확인된 전체 ZIP(`D:/PACS/Dataset_repaired.zip`)에서 다시 열었고, 12명 모두 학습 때와 원본 식별값이 같았다.
- 하위 프로세스 방식은 시험용이다. 실제 worker 규격(입출력 파일, 시간·메모리 상한)은 C·PM과 합의해야 한다.
- C가 YOLO-World로 모델을 바꾸면 같은 비교를 그 모델로 다시 해야 한다. 어댑터는 결과 형식만 보므로 그대로 쓸 수 있다.

```bash
uv run --locked python -m verification.dental.runtime_vs_training ARCHIVE LISTING RUN_DIR DETECTIONS.json TRAIN_ENV_PYTHON OUT.json
```

## 아직 안 된 것

- B1.4: 프로세스 메모리 상한은 worker 규격이 정해져야 한다. 지금은 복셀 수 한도만 있다.
- B1.5, BT-03: 상태 구분은 검출기에서 끝났지만, API와 화면에서 실패 원인을 보여 주는 것은 위 연결 승인 뒤에 한다.
- C가 새로 인계할 모델(YOLO-World 등)로의 비교는 인계 뒤에 한다.
- 코드 작성과 시험에 Claude Code를 사용했다.
