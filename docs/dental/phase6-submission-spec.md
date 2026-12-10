# Phase 6 최종 제출 명세서 및 교육/연구용 한계 보고 (C6.4)

- 관련 이슈: #114 (상위 #111, 상세 설계서 #78)
- 목표 제출일: 2026-12-13 (3인 학부 Term Project: A 지후, B 지성, C/PM 정주)

---

## 1. 최종 구현 및 제출 범위

본 프로젝트는 기존 웹 PACS의 아키텍처 리팩토링과 안정화를 기반으로, 상세 설계서 #78에서 선정한 **치과 CBCT 특화 기능 2종(안 1 + 안 4)**을 최소 Microkernel 플러그인 구조로 통합했습니다.

1. **기존 PACS Core (React + TypeScript + Cornerstone3D + VTK.js / FastAPI / Python 4계층 / Orthanc / Firestore)**
   - 백엔드 4계층(`shared -> infra -> domains -> api`), 프론트엔드 6계층 FSD(`shared -> entities -> features -> widgets -> pages -> app`)
   - CI 자동 아키텍처 경계 검증(`tests/test_architecture_boundaries.py`, `frontend/scripts/check-boundaries.mjs`)
   - 2D 뷰어 도구 15종(선택 모드 핸들/전체 이동, 지우개 드래그 삭제, 주석 잠금/숨기기, 수동 스케일 보정), 2x2 MPR 및 3D 볼륨 가위/브러시, 불변 버전 판독 보고서(PDF 반출), DICOM PS3.15 비식별 반출, IHE ATNA 감사 로그
2. **안 1 — 3D 결손 공간 계측 및 신뢰도 검토 워크플로 (`plugins/dental_measurement/`)**
   - 별도 프로세스 추론 어댑터(`RuntimeDetector`, `workers/`), 결과 검증(`SpatialFinding` v1, DICOM LPS mm, 원본 일치 검증), 치열 곡선 기준 근원심/협설/높이 축 표기, 보정 상태(`not_computed` 또는 `모의 보정`) 명시, 원본 AI 카드 보존 + 수동 수정본 추가 및 사유 기반 불변 버전 저장
3. **안 4 — 자동 치열 곡선 추출 및 CPR 파노라마 재구성 (`plugins/dental_panorama/`)**
   - 축상 단면 가이드에서 치열 곡선 자동 추출(실패 시 수동 점 편집), 곡면 파노라마(CPR) 재구성, 파노라마 클릭 시 3D MPR 교차선 이동, 치아 번호 메모 기록, 안 1 결손 결과 선택적 오버레이

---

## 2. 실행 경로 및 교수 확인 필요 항목 (#78 Phase 0 잔여)

| 실행 경로 | 실행 명령 / 접속 주소 | 상태 |
|---|---|---|
| **메인 웹 워크스테이션 (React + FastAPI)** | <https://s.jedutools.io:23042/> (로컬: `uvicorn api.main:app` + `npm run dev`) | 배포 및 라이브 검증 완료 |
| **레거시 Streamlit 호환 경로** | `uv run --locked --env-file .env streamlit run app.py` | `src/pacs/legacy_streamlit/` 격리 및 루트 호환 심 유지, CI 통과 |

- **교수 확인 필요 항목**: 최종 제출 시 메인 React + FastAPI 웹 워크스테이션 제출 허용 여부와 레거시 `streamlit run app.py` 동시 제출 요건을 최종 확인합니다.

---

## 3. 교육 및 연구용 한계 (필수 명시)

- 본 시스템은 **학부 교육 및 연구용 프로토타입**이며 임상 진단, 치료 계획 수립, 임플란트 식립 위치 결정 용도로 사용할 수 없습니다.
- **표본 및 평가 한계**: ScienceDB V2 비식별 환자 분할(train 50 / validation 13 / calibration 9 / 고정 test 12명, ROI 15개) 기준이며, 고정 시험 12명은 이전 baseline 평가에도 사용된 분할이므로 새로운 블라인드 외부 시험으로 주장하지 않습니다.
- **보정 미산출 (`calibration.json: not_computed`)**: 보정 분할(9명, ROI 13개)의 표본 부족 및 검증된 금속 아티팩트 라벨 미확보로 조건별 90% 신뢰구간 보정을 산출하지 않았습니다. UI와 API 모두에서 **검출 점수는 계측 오차 범위나 보정된 확률이 아님**을 명시합니다.
- **범위 제외**: 임플란트 안전 거리, 골밀도(HU 기반 치료 판단), 치료 추천, Tufts 2D 파노라마 AI 기능은 이번 학기 범위에서 제외했습니다.
- **데이터 보안**: 원본 DICOM 영상, 모델 가중치(`.pt`), 실제 환자 예측 JSON, API 비밀키는 Git 저장소에 포함하지 않았습니다.

---

## 4. 주요 PR 및 검증 증빙 인덱스

| 구분 | PR / 커밋 | 핵심 내용 |
|---|---|---|
| 아키텍처 리팩토링 | PR #95 ~ #100 (`6f07a47f`) | 백엔드 4계층, 프론트엔드 6계층 FSD, 자동 경계 검사, README 갱신 |
| 라이브 QA 7건 수정 | PR #102 (`8eebc8ca`) | 선택 모드 편집, 지우개 드래그, 주석 잠금/숨기기, 수동 스케일, 오버레이 403 수정 |
| Phase 5 공통 계약 | PR #103 (`7ead87f9`) | A/B/C 파일 경계, `SpatialFinding` v1 및 공유 파일 통제 계약 |
| Phase 5 C (학습/인계) | PR #109 (`674930b1`) | GPU 학습 런타임, 체크포인트 재개, YOLO-World/Faster R-CNN 비교, 인계 패키지 |
| Phase 5 A (파노라마) | PR #108 (`93f81172`) | 자동 치열 추출, CPR 위치 응답 보호, 치아 번호 메모, 실데이터 검증 |
| Phase 5 B (계측/검토) | PR #107 (`6858a1ee`) | `RuntimeDetector`, `workers/`, 치열 축 이름, 보정 카드, 수정본 저장, BT-08 |
| 실서버 시연 문서화 | PR #110 (`a565469e`) | `firestore.rules` 배포 후 `DENTAL-30F-001` 실서버 시연 스크린샷 `README.md` 반영 |
| Phase 6 통합 마스터 | #111 (#112 A, #113 B, #114 C) | B 2단계 공유 파일 PR, `CT-08` 재현, 4조합 E2E, 최종 배포 및 #78 마감 |
