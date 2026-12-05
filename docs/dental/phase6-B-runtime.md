# Phase 6 B — 실모델 재현과 runtime 연결 (#113)

기준 `develop@a565469e`, 브랜치 `feature/phase6-B-runtime-wiring`. 교육·연구용이며 임상 성능을 주장하지 않는다.
Phase 5 기록은 [phase5-B-inference.md](phase5-B-inference.md).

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
