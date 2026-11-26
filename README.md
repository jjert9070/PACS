# 교육용 웹 PACS (ABC 2차 통합)

팀원 세 명(A, B, C)이 설계서(`병원영상검사시스템_팀공유_설계서`)와 공통 개발 계약 R2.1을 기준으로 개발하고 검증하는 교육용 웹 PACS 뷰어 저장소다.

현재 `intergrationOfABCv2`(PR #46)에서는 Firebase 이메일 로그인, 단일 프레임 흑백 DICOM과 PNG/JPEG 원본 등록 및 재열기, 영상 처리(가우시안, 감마 보정, 임계값 분할)와 ROI 밝기 통계, **같은 환자의 두 검사 비교, 원본 좌표 기반 선과 사각형 주석 및 보정 측정, P03 처리 기록 호환성, 버전 관리 검토 저장과 재시도 복구**까지 통합되어 있다.

---

## 1. 주요 기능 (A, B, C 2차 통합)

| 담당 | 영역 | 현재 동작 |
|---|---|---|
| **A (화면과 조작)** | 두 검사 비교와 주석 UI | 같은 환자의 서로 다른 검사 두 건을 나란히 비교하고, 활성 창에서 확대, 이동, 회전(0/90/180/270도), 양축 반전 상태에서 원본 좌표 기준 선, 사각형, ROI를 조작한다. 촬영일과 영상 종류 필터에서 미상, 미조회, 조회 실패를 구분한다. |
| **B (영상 처리와 측정)** | 측정, 보정과 P03 호환성 | 원본 좌표 기준 선 길이(`px`, `mm`)와 사각형 면적(`px2`, `mm2`)을 계산한다. 단일 프레임 CT/MR과 유효한 `PixelSpacing`이 확인된 `verified` 상태에서만 물리 단위를 반환하고, `unverified`와 `unsupported`에서는 물리 값을 `null`로 유지한다. 처리 기록의 알고리즘 버전, 파라미터, 실행 환경(`environment`) 호환성을 판정한다. |
| **C (저장과 복구)** | 검토 저장, 이력과 재시도 | 원본 바이트(DICOM, PNG, JPEG)를 변경하지 않고 보존하며, 처리 결과 PNG와 불변 버전 이력을 `users/{uid}/review_records/{review_id}` 및 `versions/{operation_id}` 구조로 저장한다. 기준 버전(`expected_version`) 충돌 차단, 동일 `operation_id` 멱등 재시도, 파일 저장 실패와 DB 실패의 단계 분리, SQLite 기반 재시도 대기열을 제공한다. |

### DICOM 지원 범위
- **지원 형식**: 단일 프레임 흑백 DICOM (비압축 Little Endian, JPEG 2000 Lossless, JPEG 2000, RLE Lossless), 파일 크기 20MB 이하
- **미지원 형식**: JPEG Baseline, JPEG-LS, 컬러 DICOM, 다중 프레임 DICOM
- **식별 원칙**: 발급 주체(`issuer`) 없는 환자 입력을 차단하며, 파일명이나 이름만으로 기존 환자에게 자동 병합하지 않는다.

---

## 2. 로컬 실행 방법

### 사전 준비
- Python 3.12 및 [`uv`](https://docs.astral.sh/uv/getting-started/installation/) 설치
- 팀 개발용 Firebase 프로젝트의 Authentication(이메일/비밀번호) 및 Cloud Firestore `(default)` 준비
- [firestore.rules](firestore.rules) 검토 및 적용

### 환경 변수 (`.env`)
프로젝트 최상단 폴더에 `.env` 파일을 만들고 실제 값을 입력한다. (`.env`는 Git에 올리지 않는다.)

```env
PACS_FIREBASE_API_KEY="여기에_웹_API_키"
PACS_FIREBASE_PROJECT_ID="여기에_프로젝트_ID"
```

### 의존성 설치와 앱 실행
```bash
uv sync --locked
uv run --locked --env-file .env streamlit run app.py
```

브라우저가 자동으로 열리지 않으면 터미널에 표시되는 `Local URL`(기본 `http://127.0.0.1:8501`)로 접속한다.

---

## 3. 테스트와 형식 검증 실행

### Python 전체 자동 테스트
```bash
uv run --locked python -m unittest discover -v
```

### Lean 4 형식 명세 빌드
```bash
cd verification/lean
lake build
```

### 현재 검증 현황 (`intergrationOfABCv2`)

| 검증 항목 | 결과 | 비고 |
|---|---|---|
| **Python 자동 테스트 (Windows 로컬)** | **521개 전체 통과** | 실패 0건, 오류 0건, 건너뜀 0건 (실제 임시 파일 + 모의 Firestore HTTP) |
| **Linux CI (`PACS Streamlit CI`)** | **통과** | `ubuntu-latest`, Python 3.12, 전체 테스트 및 Streamlit 서버 기동 확인 |
| **Lean 4 형식 검증 (`verification/lean`)** | **26개 job 통과** | 12개 파일 총 **115개 정리** (`sorryAx` 0건) |

#### Lean 4 형식 명세 구성 (12개 파일, 115개 정리)
- `ReviewRecoveryRules.lean` (20개): `commit_review` 복구 상태 머신, 멱등성, 충돌 근거 역정리, `save_review` 단계 및 대기열 불변식
- `BCv2IntegrationRules.lean` (13개): 보정 상태별 물리 단위 게이팅, 비등방 `PixelSpacing` 축 순서, P03 호환성과 BC 저장 게이트
- `ABCv2IntegrationRules.lean` (14개): 같은 환자 비교 범위 동치, 조회 실패 필터 차단, 4회전 × 양축 반전 × 자르기 이산 픽셀 역변환 정확성, `accept_save` 버전 단조 증가
- 기존 1차 명세 9개 (`ABCRules`, `ARules`, `BRules`, `CRules`, `GeometryRules`, `InputPersistenceRules`, `IntegrationRules`, `StateSequences`, `StudyRecoveryRules`, 총 68개)

### 검증 범위 구분과 남은 항목
자동 시험과 Lean 4 증명은 실제 알고리즘, 실제 임시 파일(DICOM, PNG, SQLite), 모의 Firestore HTTP 경계까지를 검증한다. 아래 항목은 별도 후속 단계로 관리한다.

- **실서버 Firebase 규칙 배포 및 권한 확인**: `firestore.rules` 배포 후 본인 접근과 타인, 비로그인 거절 확인 (`AT15`, `B30`, `C34`)
- **실제 브라우저 직접 검수**: 두 독립 세션의 실서버 저장 충돌, 앱 종료 후 재실행 복원, 사람 직접 화면 배치 검수 (`A31`, `C33`)
- **실제 임상 DICOM 샘플 증빙**: 합성 외 실제 샘플의 `PixelSpacing`, 기대값과 적용 한계 기록 (`B26`)
- **3차 확장 범위**: AI 비동기 작업, 승인/반려, 보고서 작성, 모델 가중치 등록, 촬영 요청 연계 (`AT07`, `AT08`, `AT11`~`AT14`, `AT17`)

---

## 4. 주요 문서

- **A 2차 화면과 좌표 계약**: [docs/comparison-annotation-ui.md](docs/comparison-annotation-ui.md)
- **B 2차 측정과 보정, P03 호환성**: [docs/image-processing/measurement.md](docs/image-processing/measurement.md), [docs/image-processing/processing-compat.md](docs/image-processing/processing-compat.md)
- **C 2차 검토 저장 구현 현황과 응답 예시**: [docs/review-storage.md](docs/review-storage.md), [docs/handoff/c-review-results-examples.json](docs/handoff/c-review-results-examples.json)
- **DICOM 입력과 1차 ABC 화면 기록**: [docs/image-processing/dicom-input.md](docs/image-processing/dicom-input.md), [docs/patient-study-ui.md](docs/patient-study-ui.md)
- **영상 처리 실험 문서**: [docs/image-processing/gaussian.md](docs/image-processing/gaussian.md), [docs/image-processing/roi.md](docs/image-processing/roi.md)
- **수동 검증 체크리스트**: [docs/manual-bc-checklist.md](docs/manual-bc-checklist.md)

## 5. 배포와 공식 참고 자료

- 배포 대상은 전북대학교 JCloud이며, 학교 배포 지침 확정 후 실행 환경, 환경 변수 등록과 HTTPS 접속 절차를 추가한다.
- [Streamlit 공식 문서](https://docs.streamlit.io/get-started/fundamentals/main-concepts)
- [Firebase Authentication REST API](https://firebase.google.com/docs/reference/rest/auth#section-sign-in-email-password)
- [Cloud Firestore REST API와 보안 규칙](https://firebase.google.com/docs/firestore/use-rest-api)

## A React 웹 프론트엔드 (3차, 검토 중)

`frontend/`에 React + TypeScript + Cornerstone3D + VTK.js 웹 앱을 추가했습니다.
실행·API 연결 범위와 잔여 작업은 [frontend/README.md](frontend/README.md),
검증 근거는 [verification/frontend/20261124](verification/frontend/20261124)를 확인하세요.
기존 Streamlit, B/C 모듈과 Firestore 규칙은 이 프론트엔드 변경으로 수정되지 않습니다.
