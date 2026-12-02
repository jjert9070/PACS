# Phase 5 — 치과 CBCT 공통 계약 v1.0 (팀 합의안)
기준 develop: 8eebc8cad1c7d11ee59a74829ecac379688800fd. 작성 2026-12-02. 관련 #78, #75, #73, PR #91/#92/#102. 상태: 제안(세 명 검토 후 동결). 목표 통합 12/13.
원안: 지성의 「치과 CBCT 특화 기능 후보 기획안 7종」(11/28), 안 1 p.3, 안 4 pp.4–5, 일정 p.8. 교육·연구용이며 임상 성능을 주장하지 않는다.

## 1. 요구사항 및 책임
| ID | 목표 | 책임 |
|---|---|---|
| F1.1 | 실제 AI 검출→3D 박스 | C 학습, B 추론 |
| F1.2 | 근원심·협설 폭·높이(mm) 및 3D 계측 카드 | B; 해부학적 방향 확인 전에는 축별 길이로 표기 |
| F1.3 | 장비/금속 아티팩트/검출 점수에 따른 오차 범위, 낮은 신뢰도 우선 확인 | C 보정, B UI |
| F1.4 | 수정·사유 기록·확정·저장/복원 | B |
| F4.1 | axial MIP→Threshold→자동 치열 곡선→CPR | A |
| F4.2 | 결손 박스 투영, 클릭→치열 수직 단면 및 3D 위치 | A |
| F4.3 | 치아 번호 수동 기록, 탐색 시간·상하악 혼동 비교 | A |
안 4는 별도 학습 불필요. 신경관까지의 뼈 높이 및 치료 계획 제외. 파노라마 정답 영상이 없어 화질은 정성 평가.

## 2. 작업 분리 및 공유 파일
| 담당 | 브랜치 | 독점 영역 |
|---|---|---|
| A 지후 (@idiotot) | feature/A-dental-auto-panorama | plugins/dental_panorama/, frontend/src/features/dental/PanoramaSection.tsx, A 전용 테스트/문서 |
| B 지성 (@JiseongParkk) | feature/B-dental-ai-inference | plugins/dental_measurement/, DentalPanel.tsx 계측 영역, B 전용 테스트/문서 |
| C 정주 (@jjert9070), PM | feature/C-dental-ai-training | ml_training/, C 전용 학습·평가 테스트/문서 |
공유 파일 plugins/contracts.py, api/plugins_router.py, plugins/manager.py, plugins/finding_store.py, frontend/src/features/dental/{dental.ts,useDental.ts}, DentalPanel 공통 연결점, 환경 설정, firestore.rules는 PM 조율 및 별도 승인 PR. A/B는 독립 알고리즘과 테스트 harness를 먼저 구현하고 공유 파일 패치는 기능별로 분리한다. 계약을 변경하지 않는 개발은 즉시 진행. 기존 PACS Core 구조 변경 금지(치명적 결함은 별도 fix).
세 작업 브랜치는 동일 계약 커밋에서 시작한다. 계약 PR 승인 및 병합 후 최신 develop을 각 브랜치에 merge(강제 push 금지). 작업 PR 대상 develop, CI 통과 및 리뷰 필수. 계약 변경은 합의와 별도 PR; 기존 이슈/브랜치 보존.

## 3. 기존 계약 동결
- Volume: src/pacs/domains/imaging/mpr_volume.py 재사용; 배열 (slice,row,column), affine 사용. DICOM LPS mm. size_mm는 전체 변 길이, axes_lps는 행별 직교 단위벡터. spacing 중복 적용 금지. RAS→LPS x/y 부호 변환.
- SpatialFinding: plugins/contracts.py의 schema_version=1, coordinate_system=DICOM_LPS_MM. 모든 키 필수(선택값 null): finding_id, series_uid, frame_of_reference_uid, source_snapshot_id, center_mm, size_mm, axes_lps, source, region, model_version, detector_score, schema_version, coordinate_system. source는 expert_label/manual/ai_prediction. AI만 버전과 0~1 score를 가진다. volume_snapshot_id(), require_same_source(), placement() 재사용.
- Detector: detect(volume: Volume) -> list[SpatialFinding]. 기존 MockDetector, PrecomputedDetector 유지. 신규 RuntimeDetector는 제안; 별도 추론 환경으로 Core에 torch 의존성을 강제하지 않는다. B는 C 없이 fake worker/fixture로 검증.
- 모델 baseline: torchvision Faster R-CNN, ResNet18 layer3 + FPN64, GroupNorm, 기존 build_model() 재사용. model.pt=state_dict, run.json=버전/환경/해시. 전처리 axial_mean2_p1_p99.9_u8_v1 (2배 블록 평균, 1~99.9 백분위 uint8, 인접 축상 3장 k-1,k,k+1, 경계 clamp, float32 /255 및 기존 모델 내부 정규화). 출력 [k,row0,col0,row1,col1,score]; ml_training/predictions.py로 3D 병합 및 원본 LPS 변환. 모델 구조 변경 시 A/B/C 합의 전 기존 형식 유지.
- 예측 JSON dental_predictions_v1: 정확히 schema, model_version, preprocessing_version, source_snapshot_id, findings 키. 파일명 <snapshot hex>.json; 1MB/64 findings 제한. 빈 배열은 정상 0건, missing/invalid/off는 실패. mock- 버전은 실제 예측 파일에 금지. 실제 모델과 모의 결과 구분. 원본이 변경되면 이전 결과 폐기.
- 모델/데이터 위치는 팀 승인된 Git 외부 저장소. 모델 인계: model.pt, run.json, SHA256SUMS, metrics.json, 전처리·병합/threshold·실행 환경·커밋 SHA, 실제 예측 JSON 예제. CPU 로딩 가능한 state_dict, weights_only=True, map_location 지정. Colab 데이터 이용 조건 확인. 데이터·토큰·가중치 Git 금지.
- 오차 보정은 별도 메타데이터(calibration.json 제안; 기존 SpatialFinding 키에 추가 금지). 최소 모델 버전/보정 버전/축 정의/조건/표본수/절대오차 분위수/적중률 평가 기록. 계약 동결 시 세부 구조 공동 확인. 표본 부족 시 not_computed, null 오차; score를 확률/오차로 해석 금지. 90% coverage는 목표이지 보장 아님. 검증/보정/시험 환자 분리, 시험 재사용으로 튜닝 금지; 이미 본 시험은 탐색 결과로 표시하고 새 독립 시험 확보 여부 명시.

## 4. API 및 독립 개발 fixture
기존 /api/v1/plugins/{source,dental-measurement/analyze,dental-panorama/guide,dental-panorama/auto-curve,dental-panorama/reconstruct,dental-panorama/locate,findings/load,findings/save} 유지. 인증/권한/request_id/source snapshot 검사 및 늦은 응답 폐기. 기존 오류 409 원본/버전 충돌, 422 입력, 429 busy, 404 비활성/만료. 상태 추가는 공동 합의. 현재 PACS_PLUGINS 기본 off, PACS_DENTAL_AI_MODE=off/mock/precomputed; runtime 추가는 B의 제안 구현. 모의 결과 저장/시연 시 실제 AI로 표시 금지.
공통 fixture는 기존 tests/dental_fixtures.py, docs/handoff/b-dental-contract-examples.json, MockDetector 사용. 기존 fixture를 고정 계약 커밋에서 공유하며 실제 환자 없이 재현. 정상 box, 빈 findings, 잘못된 source, 잘못된 축/단위, 모델 누락, 지연/실패, 파노라마 추출 실패를 각 담당이 독립 테스트. C는 합성/비식별 CBCT와 기존 학습 데이터로 PACS 없이 실행. B는 fake worker와 mock/precomputed로 안 1 실행. A는 mock 결손 박스 또는 빈 결과로 안 4 실행. A는 B/C의 모델이나 API 구현 완료를 기다리지 않는다.

## 5. 통합 및 검증 게이트
- 12/2~3 계약 합의, 기존 모델 확보 및 GPU smoke test; 12/3~9 세 브랜치 독립 개발; 12/10~12 통합·실데이터 검증; 12/13 통합 목표(제안 일정).
- C→B 모델 인계 전에도 B/A PR 개발 진행. 실제 가중치 인계 후 동일 입력의 학습/서비스 추론 비교. 안 1→안 4는 SpatialFinding만 공유, 직접 import 금지.
- 두 플러그인 각각 ON/OFF 4조합, 실데이터와 합성 E2E, 저장·재열기·권한·원본·실기기·동시 요청, 전체 CI. JCloud 디스크 확보/백업/롤백/보안 규칙 확인 후 배포.
- 안 1 평가: 환자 단위 recall, precision 하한(불완전 라벨), F1, 3D IoU, 축별 MAE, 조건별 coverage 및 저신뢰 그룹 오차 비교. 안 4: 자동 추출 성공률, 전문가 박스 투영 오차(독립 참조), 탐색 시간, 턱 혼동 오류, 화질 정성 평가.
- 학습 지연 시 기존 검증된 baseline; runtime 지연 시 실제 사전 계산 예측(실시간으로 홍보 금지); 자동 CPR 실패 시 수동 fallback. 자동화 미완료 또는 신뢰도 미산출은 명시. #78의 기존 미완료 항목은 확인 후에만 체크.
- 최종 승인: C PM, A/B 본인 코드 설명 및 증빙. 교수 제출 기술 스택 확인 및 교육용 한계 명시.
