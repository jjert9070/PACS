# 치과 플러그인 연동 (#82)

기준 설계 #78, B 결과 형식은 [b-contract-draft.md](b-contract-draft.md). 교육·연구용이며 합성 자료와 로컬 축소 작업본 2건으로 확인했다.

## 켜고 끄기

| 환경 변수 | 값 | 기본 |
| --- | --- | --- |
| `PACS_PLUGINS` | `dental-measurement`, `dental-panorama`를 쉼표로 나열 | 비어 있음(모두 끔) |
| `PACS_DENTAL_AI_MODE` | `off`, `mock`, `precomputed` | `off` |
| `PACS_DENTAL_PREDICTION_DIR` | `precomputed`에서 읽을 폴더 | 없음 |

서버를 다시 시작하면 적용된다. 꺼진 플러그인은 화면에 나타나지 않고 API를 직접 불러도 404 `plugin_disabled`이다.
플러그인이 시작할 때 오류를 내면 그 플러그인만 꺼진다. 같은 프로세스이므로 실행 중 장애까지 격리하지는 않는다.
꺼진 동안 저장해도 그 플러그인이 저장해 둔 부분은 바뀌지 않는다.

## API

모두 기존 Bearer 인증과 원본 검증(`load_series_volume_with_meta`)을 쓴다. 응답에는 `request_id`, 시리즈, 원본 식별값이 있고
화면은 현재 값과 다르면 버린다. 볼륨을 여는 요청은 프로세스당 1건이며 10초 안에 차례가 오지 않으면 429 `busy`이다.

| 경로 (`/api/v1/plugins`) | 용도 |
| --- | --- |
| `GET /` | 활성 목록 |
| `POST /source` | 원본 식별값과 기하 |
| `POST /dental-measurement/analyze` | `expert_label`, `manual`, `ai` |
| `POST /dental-panorama/guide` | 곡선을 그릴 축상 투영 |
| `POST /dental-panorama/auto-curve` | 축상 MIP 자동 치열 곡선 후보 추출 (실패 시 수동 fallback 반환) |
| `POST /dental-panorama/reconstruct` | 파노라마와 결손 표시 |
| `POST /dental-panorama/locate` | 클릭 위치 → LPS, 사용한 깊이, 단면 |
| `POST /findings/load`, `/findings/save` | 결과 복원, 버전 저장 |

오류는 `{code, message}`이다. 원본 불일치와 버전 충돌은 409, 잘못된 값은 422이다. 파노라마는 서버 메모리에 사용자·시리즈별로
보관(64MB)하며 만료되면 404 `artifact_expired`, 등록된 원본이 바뀌면 409 `source_changed`이다.

## AI 예측 연결

PACS는 AI 라이브러리를 불러오지 않는다. 별도 학습 환경이 원본 식별값 이름의 JSON(`<sha256>.json`)을 남기면 읽는다.

```json
{"schema": "dental_predictions_v1", "model_version": "...", "preprocessing_version": "...",
 "source_snapshot_id": "sha256:...", "findings": ["SpatialFinding"]}
```

- 파일이 없거나 형식·원본이 다르면 `unavailable`을 돌려주고 수동·전문가 ROI는 계속 쓸 수 있다.
- `mock-`으로 시작하는 버전은 모의값이다. 화면에 "모의값 (모델 결과 아님)"으로 나오고 파일 경로로는 들어올 수 없다.
- 클라이언트가 만든 값이나 고친 값은 AI 예측으로 저장할 수 없다.
- 검출 점수는 계측 오차와 따로 표시하고 오차 범위는 "미산출"이다.

## 저장

Firestore `users/{uid}/dental_findings/{key}`이며 2D 주석(`viewer_overlays`)과 분리했다. 원본이 바뀌면 다른 문서가 된다.
기준 버전이 다르면 409, 같은 작업 ID와 같은 내용의 재시도는 저장된 영수증으로 답한다. 모든 버전을 `versions`에 남긴다.
**`firestore.rules`의 새 규칙을 배포하기 전에는 저장과 불러오기가 거절된다.** 규칙은 로컬 Firestore 에뮬레이터(firebase-tools 15.37.0)에서 실제 저장 코드로 28개 항목을 확인했다: `verification/dental/firestore_rules_check.py`. 운영 규칙은 배포하거나 확인하지 않았다.

## B 데이터 코드 (#81)

`ml_training/dental_data.py`: 환자 단위 분할, ROI → 슬라이스 사각형, 슬라이스 검출 → LPS 박스, 3D IoU·정밀도·재현율·크기 MAE.
실제 자료 결과와 모델 명세는 [b-ai-experiment.md](b-ai-experiment.md). 병합한 박스는 영상 축에 맞춰지므로 기울어진 공간은 크게 나온다.

## 확인 방법

```bash
uv run --locked python -m unittest tests.test_plugins_api tests.test_dental_training_data tests.test_dental_auto_arch
uv run --locked python verification/dental/evaluate_auto_arch.py
cd frontend && npm test && npm run build && cd ..
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.dental.dental_browser_smoke
PACS_E2E_BROWSER_CHANNEL=chrome uv run --locked --with playwright==1.65.2 python -m verification.frontend.mpr_orientation_smoke
```

## 자동 치열 곡선 추출 평가

`plugins/dental_panorama/auto_arch.py`(`mip_polar_v1`)는 축상 슬랩 MIP에서 극좌표 구간화와 공간 응집 필터로 치열 곡선 후보를 추출한다. 추출에 실패하면 `status: "unavailable"`과 `fallback: {use: "manual"}`을 반환해 화면에서 바로 수동 입력 및 수정으로 이어갈 수 있으며, 성공한 경우에도 제어점을 끌어 수동 보정할 수 있다.

- 평가 스크립트: `verification/dental/evaluate_auto_arch.py`, 결과: [auto-arch-eval-2026-12-02.json](results/auto-arch-eval-2026-12-02.json)
- 합성 CBCT 기준 8개 양성 시나리오(표준, 좁은 아치, 넓은 아치, 단일 및 이중 결손 공백, 가우시안 잡음, 금속 아티팩트, 12도 기울어진 축상 면)에서 추출 성공률 100%(8/8), 음성 및 비축상 4개 시나리오에서 수동 fallback 전환율 100%(4/4)를 기록했다.
- 좌표 투영 오차는 전체 평균 깊이 오차 0.0793 mm, 최대 깊이 오차 0.4588 mm, 2D에서 3D 및 2D 왕복 최대 오차 0.0 mm였다. 이는 결정론적 합성 자료 기준이며 실제 임상 CBCT 성능으로 해석하지 않는다.

## 한계

- 실제 CBCT는 64M 복셀을 넘고 PatientID가 없어 PACS에 등록할 수 없다. 로컬 축소 작업본 2건(M01, K01)으로만 화면을 확인했다.
- 저장하지 않은 계측과 곡선은 이 기기의 브라우저에 사용자별로 보관하고, 다시 열 때 이어서 할지 묻는다. 로그아웃 때 지울 수 있다. 다른 기기로는 옮겨지지 않는다.
- JCloud, 실제 iPad·Android, 동시 사용 부하는 확인하지 않았다.
