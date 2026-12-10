# PACS Clinical Workstation (교육 및 연구용 웹 PACS)

팀원 세 명(A, B, C)이 설계서(`병원영상검사시스템_팀공유_설계서`)와 공통 개발 계약, 그리고 국제 의료기기 소프트웨어 표준(IEC 62366-1, ISO 14971, IEC 81001-5-1, DICOM PS3.15, IHE BIR/KIN/ATNA, WCAG 2.1 AA)을 기준으로 개발하고 실서버에서 검증한 웹 PACS 워크스테이션 저장소입니다.

- **라이브 데모 (JCloud)**: `https://s.jedutools.io:23042/` (`202446129-pacs` 운영 웹서버, HTTP/2 및 TLS 1.3 적용, `http://` 자동 301 리다이렉트, [하드웨어 토폴로지 설계서](docs/architecture/hardware-topology.md))
- **아키텍처**: React + TypeScript + Cornerstone3D + VTK.js (`frontend/`, 6계층 FSD) / FastAPI REST API (`api/`, 9개 도메인 라우터) / Python 백엔드 코어 (`src/pacs/`, 4계층 단방향 아키텍처) / Orthanc DICOMweb / Cloud Firestore + Firebase Auth
- **JCloud 서버 간 TCP 운영 설정** — 두 서버 모두 Linux 수신 버퍼 자동 조절(`net.ipv4.tcp_moderate_rcvbuf=1`)을 사용합니다. `net.ipv4.tcp_rmem`의 상한은 두 서버 모두 6 MiB입니다. 실제 수신 버퍼 크기는 연결 상태에 따라 달라집니다.

---

## 1. 주요 기능

### 2D 임상 뷰어 및 고급 PACS 도구 15종
- **기본 조작**: W/L 조절 및 프리셋(Brain, Bone, Lung, Soft), 커서 기준 확대 및 1:1 실측, 영역 확대(Box Zoom), 자동 W/L ROI, 이동, 회전, 좌우 및 상하 반전, 멀티 뷰포트(`1x1`, `1x2`, `2x2`) 및 동기화 링크, 컬러 LUT(Grayscale, PET, Hot Iron, Rainbow, Bone, Viridis)
- **계측 및 주석**: 서버 검증 선 길이(`mm`/`px`) 및 사각형 ROI(`mm²`/`px²`), 양방향 RECIST, HU 스팟 프로브, 타원/다각형/자유곡선/폴리라인 ROI, 각도기, Cobb 각도, 심흉비(CTR), 정형외과 수직/수평 기준선, 3점 원 피팅, 매직 완드 HU 자동 ROI, 수동 스케일 보정, 척추(`C1~S1`) 및 병변(`#1~#N`) 순차 스탬프, 화살표 및 메모 커서 옆 인라인 편집기(색상, 임상 의미 태그, 더블클릭 수정), 디지털 셔터 마스킹, 주석 전체 숨김(`Shift+H`) 및 삭제 잠금, 실행 취소(`Ctrl+Z`)

### 3D / MPR 재구성 및 세그멘테이션
- **2x2 MPR 및 3D 볼륨 렌더링(VTK.js)**: Axial, Coronal, Sagittal 휠 스크롤, Thick-Slab(Single, MIP, MinIP, AIP) 두께 조절, 사선 회전 교차선(-45도 ~ +45도), 더블클릭 단독 창 최대화, 510장 대용량 CBCT `vtk-bundle` 420초 스트리밍 및 금속 아티팩트 HU 상한 보정(`CT-Bone` 프리셋 시인성 개선)
- **3D 볼륨 가위(3D Scissors) 및 브러시**: 올가미 영역 Inside/Outside 절단 및 복원, 세그멘테이션 브러시와 3D 부피(`mL`) 계산, 좌측 썸네일 클릭 시 2D 즉시 복귀

### 치과 CBCT 플러그인 (Phase 5: 자동 파노라마 및 결손 치아 계측)
- **자동 치열 파노라마(CPR)**: 축상 단면에서 9점 치열 곡선 자동 추출 및 수동 편집, 곡면 파노라마 재구성, 파노라마 클릭 시 3D MPR 교차선 즉시 이동, 치아 번호(`36` 등) 위치 메모 기록
- **결손 치아 3D 계측 및 검토 흐름**: 치열 곡선 기준 근원심, 협설, 높이(`mm`) 자동 표기, 보정 상태(`미산출` 또는 `모의 보정`) 명시, 원본 AI 제안 카드를 보존하면서 수동 수정본 카드를 별도로 추가 및 사유 기반 버전 저장 (`PACS_PLUGINS` 기본 비활성, 교육 및 연구용)

![치과 CBCT 3D/MPR, 자동 치열 파노라마(CPR), 결손 치아 계측 카드 실서버 시연 화면 (합성 팬텀 DENTAL-30F-001)](docs/images/dental-cbct-live-demo.png)

### 임상 워크플로, 저장, 복구 및 연동
- **판독 보고서 및 불변 버전 이력**: 대표 프레임 고정, 소견/결론 작성, 자동 로컬 초안 보존(`DraftStore`), 409 버전 충돌 보호, 동일 `operation_id` 멱등 재시도, 불변 스냅샷 재열기(`Rev 1`, `Rev 2`), 한글(`NanumGothic`) 지원 PDF 반출
- **DICOM PS3.15 비식별 반출 및 IHE ATNA 감사 추적**: 허용 목록 기반 PHI 태그 제거, 4종 UID 재발급, `BurnedInAnnotation` 2단계 육안 확인 경고, `SHA-256` 해시 대조 및 불변 감사 로그 조회
- **Orthanc DICOMweb 연동 및 HTTP/2 AIMD Selective Repeat 전송**: QIDO-RS(검사, 시리즈, 인스턴스 검색), STOW-RS(DICOM 업로드), WADO-RS(원본 가져오기 및 타 발행처 충돌 보호). 다중 DICOM 업로드(`Register.tsx`, `W = 4..12`)와 시리즈 썸네일 다운로드(`SourcePicker.tsx`, `W = 4..10`)에 애플리케이션 계층 Selective Repeat ARQ + AIMD 가변 윈도우를 적용하여, `ACK` 성공 시 윈도우를 점진적으로 확장하고 `429`/`502`/`503`/`504` 실패 시 즉시 절반 축소 후 실패 프레임만 선택 재전송합니다.
- **가용성 및 보안 방어**: 최상위 및 3D 독립 React `ErrorBoundary`, Nginx TLS 1.3 + HTTP/2 및 보안 헤더 4종(`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`), 숨김 파일(`/.env`) 404 차단, FastAPI IP/메서드별 슬라이딩 윈도우 Rate Limiter(DoS 방어), 메모리 전용 인증 토큰, Firestore 소유자 격리 및 스키마 규칙([firestore.rules](firestore.rules))

### DICOM 일괄 등록 및 중단 후 재개

1. **DICOM 등록**에서 같은 환자, 검사, 시리즈에 속한 비식별 DICOM 원본 전체를 선택한 뒤 **검사 및 선택한 원본 등록**을 누릅니다. 첫 등록에서 전체 파일을 선택해야 서버가 예정 장수를 알 수 있습니다.
2. 등록 화면에서 저장된 원본 수와 남은 파일 수를 확인합니다. 예를 들어 `27/510개 원본 저장`은 510장 중 27장이 검사에 연결됐다는 뜻입니다.
3. 연결이 끊기거나 브라우저를 닫았다면 같은 계정으로 다시 접속해 동일한 원본을 선택하고 등록을 실행합니다. 서버가 SOP Instance UID와 SHA-256으로 이미 저장된 원본을 확인해 빠진 파일만 전송합니다. 일시적인 요청 제한 응답을 받으면 서버가 지정한 시간 뒤 해당 파일을 한 번 자동 재시도합니다.
4. 검사 화면에서 부분 등록된 원본은 2D로 확인할 수 있습니다. MPR/3D는 예정된 원본의 등록이 모두 끝난 뒤 열립니다. 예정 장수 기록이 없는 이전 검사에서 이 기능을 사용하려면 전체 원본을 한 번 선택해야 합니다.

로컬 Chrome과 격리 API에서 510장 중 27장을 저장한 뒤 연결을 끊어 시험했습니다. 새 세션에서 부분 등록 표시와 MPR/3D 차단을 확인했고, 남은 483장만 전송해 전체 등록과 축소 해상도 MPR/3D 표시를 확인했습니다. 운영망 전송 시간과 파노라마 연동 검증은 [이슈 #126](https://github.com/jjert9070/PACS/issues/126)에서 추적합니다.

---

## 2. 소프트웨어 아키텍처 (Software Architecture)

본 저장소는 높은 응집도와 낮은 결합도, 단방향 의존성 흐름, 관심사의 분리(SoC) 원칙에 따라 백엔드 4계층 구조와 프론트엔드 6계층 FSD(Feature-Sliced Design) 구조로 설계되었습니다.

### 백엔드 4계층 아키텍처 (`src/pacs/` 및 `api/`)

의존성은 항상 **`shared -> infra -> domains -> api`** 단방향으로만 흐르며, 하위 계층이 상위 계층을 참조하거나 모듈 간 순환 참조가 발생하지 않도록 엄격히 분리되어 있습니다.

```text
src/pacs/
├── shared/               # 1계층: 공통 식별자, 좌표계, 기본 이미지/뷰어 코어 (4개 모듈)
├── infra/                # 2계층: Firebase, Firestore, Orthanc DICOMweb, 로컬 저장소, PDF 생성 (7개 모듈)
├── domains/              # 3계층: 7개 비즈니스 도메인
│   ├── audit/            #   IHE ATNA 감사 로그
│   ├── dicom/            #   DICOM 파싱, 비식별화, 인스턴스/시리즈 저장 및 등록
│   ├── imaging/          #   영상 처리, ROI, 선 프로파일, 계측, MPR 볼륨, VTK 핸드오프
│   ├── overlay/          #   뷰어 오버레이 상태 저장
│   ├── report/           #   판독 보고서 저장 및 보류 해결 이력
│   ├── review/           #   검토 계약, 주석, 커밋, 재시도 및 검증
│   └── study/            #   환자/검사 저장, 필터, 비교 상태, 링크 복구
└── legacy_streamlit/     # 과제 제출 호환용 레거시 Streamlit UI 격리 (13개 모듈)

api/                      # 4계층: FastAPI 웹 어댑터 계층
├── main.py               #   75줄 앱 팩토리 및 라우터 조립기
├── deps.py               #   공통 의존성 및 인증 컨텍스트
├── plugins_router.py     #   플러그인 API 라우터 (plugins/ 연동)
└── routers/              #   9개 도메인 라우터 (admin, auth, dicom, imaging, orthanc, overlays, patients, reports, reviews)
```

- **레거시 Streamlit 격리 및 호환성 유지**: 기존 Streamlit UI 모듈은 `src/pacs/legacy_streamlit/`에 완전히 격리되어 FastAPI와 코어 도메인에서 참조할 수 없습니다. 저장소 루트에는 재수출(re-export) 호환 심(shim)을 유지하므로 과제 제출 및 기존 검증용 `streamlit run app.py` 실행 경로도 그대로 동작합니다.

### 프론트엔드 6계층 FSD 아키텍처 (`frontend/src/`)

의존성은 항상 **`shared -> entities -> features -> widgets -> pages -> app`** 단방향으로만 흐르며, 동일 계층 슬라이스(`features/*`, `widgets/*`, `pages/*`) 간의 교차 임포트를 금지합니다.

```text
frontend/src/
├── shared/               # 1계층: 공용 API 클라이언트(api/), UI 프리미티브(ui/: Dialog, ErrorBoundary), 공용 유틸(lib/: geometry3d 등)
├── entities/             # 2계층: 5개 핵심 도메인 모델 (dicom, measurement, report, session, study)
├── features/             # 3계층: 9개 독립 기능 슬라이스 (admin, archive, dental, overlays, processing, reports, viewer-2d, viewer-3d, worklist)
├── widgets/              # 4계층: 조합 UI 블록 (login, workstation-dialogs)
├── pages/                # 5계층: 페이지 오케스트레이션 (workstation/)
├── app/                  # 6계층: 최상위 앱 셸 (App.tsx)
└── main.tsx              # React 진입점 (src/ 루트 유일 실행 파일)
```

### CI 자동 아키텍처 경계 검증

리팩토링으로 확립한 계층 경계가 향후 개발 과정에서 무너지지 않도록 Python과 TypeScript 모두에 자동화된 경계 검사를 CI에 연결했습니다.

- **Python 경계 테스트 ([tests/test_architecture_boundaries.py](tests/test_architecture_boundaries.py))**: `shared -> infra -> domains -> api` 단방향 의존성, `api/` 및 코어 모듈의 `legacy_streamlit` 임포트 차단, `api/routers/` 간 상호 참조 및 전체 순환 의존성 0건을 검증합니다.
- **TypeScript 경계 검사 ([frontend/scripts/check-boundaries.mjs](frontend/scripts/check-boundaries.mjs))**: `npm run lint:boundaries`로 실행되며 `.github/workflows/pacs-web-ci.yml`에서 자동 수행됩니다. 6계층 전체(64개 모듈)의 상향 임포트 금지, 동급 슬라이스 교차 임포트 금지, 정적 및 동적 `import()` 순환 의존성 0건, `frontend/src/` 루트 잔존 파일 차단을 강제합니다.

---

## 3. 로컬 실행 방법

### 사전 준비
- Python 3.12 및 [`uv`](https://docs.astral.sh/uv/getting-started/installation/)
- Node.js 20+ (웹 프론트엔드 빌드 및 실행)
- Firebase 프로젝트 (Authentication 이메일/비밀번호, Cloud Firestore `(default)`, [firestore.rules](firestore.rules) 적용)
- (선택) Orthanc 서버 (DICOMweb 플러그인 활성화)

### 환경 변수 (`.env`)
프로젝트 최상단에 `.env` 파일을 생성합니다. (`.env`는 Git에 커밋하지 않습니다.)

```env
PACS_FIREBASE_API_KEY="여기에_웹_API_키"
PACS_FIREBASE_PROJECT_ID="여기에_프로젝트_ID"
PACS_ORTHANC_DICOMWEB_URL="http://127.0.0.1:8042/dicom-web"
```

### 백엔드(FastAPI) 및 프론트엔드(React) 실행
```bash
# 1) Python 의존성 설치 및 FastAPI 백엔드 실행
uv sync --locked
uv run --locked --env-file .env uvicorn api.main:app --host 127.0.0.1 --port 8000

# 2) 프론트엔드 실행 (별도 터미널)
cd frontend
npm install
npm run dev
```

*(레거시 Streamlit 프로토타입 실행: `uv run --locked --env-file .env streamlit run app.py`)*

---

## 4. 테스트 및 형식 검증

Python 회귀 테스트는 `tests/`에 모여 있으며, 저장소 루트의 호환 심을 통해 레거시 Streamlit과 FastAPI 양쪽 실행 경로를 모두 검증합니다. 향후 AI 기능은 `plugins/` 또는 `api/routers/`와 `frontend/src/features/` 경계에 두고 API 계약을 통해 연결합니다. AI 결과는 원본 DICOM이나 기존 주석과 보고서를 직접 변경하지 않는 별도 제안으로 취급하고, 출처와 모델 버전을 보존하며 사용자 확인을 거치도록 설계합니다.

```bash
# 프론트엔드 아키텍처 경계 검증 (6계층 FSD, 순환 의존성 검사)
cd frontend
npm run lint:boundaries

# 프론트엔드 단위, 접근성(WCAG 2.1 AA), 복구(ErrorBoundary) 테스트
npx vitest run

# 프론트엔드 프로덕션 빌드 및 TypeScript 타입 검사
npx tsc --noEmit
npm run build

# Python 아키텍처 경계 테스트 및 전체 백엔드/코어 회귀 테스트 (794개)
uv run --locked python -m unittest tests/test_architecture_boundaries.py -v
uv run --locked python -m unittest discover -v

# Lean 4 형식 명세 검증 (180개 정리)
cd verification/lean
lake build
```

---

## 5. 검증 현황 요약

| 검증 영역 | 범위 및 결과 | 상세 문서 |
|---|---|---|
| **소프트웨어 아키텍처 경계 검증** | 백엔드 4계층(`src/pacs/`, `api/`) 회귀 및 경계 테스트 **PASS**, 프론트엔드 6계층 FSD(64개 모듈) 0 위반/0 순환 및 26개 파일 195개 테스트 **PASS** | [test_architecture_boundaries.py](tests/test_architecture_boundaries.py), [check-boundaries.mjs](frontend/scripts/check-boundaries.mjs) |
| **HTTP/2 + AIMD Selective Repeat 전송 최적화** | JCloud HTTP/2 실측 벤치마크(`W = 2..16`)에서 최적점 `W = 12` 확인(24프레임 `4.44초`, `5.41 req/s`, 순차 대비 약 7.8배 단축), 50프레임 스트레스 `8.99초`(`5.56 req/s`, 오류 0건), 1시간 장기 안정성 및 RBAC/예외 DICOM 차단 **PASS** | [hardware-topology.md](docs/architecture/hardware-topology.md), [selectiveRepeat.ts](frontend/src/shared/api/selectiveRepeat.ts) |
| **JCloud 2서버 하드웨어 토폴로지 및 포트 보안** | 운영 웹서버(`202446129-pacs`, 4 vCPU/4 GiB/20 GiB)와 고용량 처리 서버(`202446129`, 16 vCPU/32 GiB/20+10 GiB) 분리, 양 서버 `ufw` 기본 차단 적용 및 백엔드 89개 테스트 통과 | [hardware-topology.md](docs/architecture/hardware-topology.md) |
| **JCloud 서버 간 WADO-RS 전송** | 치과 CBCT 510장, 복부 CT 950장, 흉부 CT 396장, JPEG 압축 컬러 초음파 120프레임을 TCP/TLS 1.3으로 전송했습니다. 측정한 응답 96건에서 DICOM 원본 SHA-256이 모두 일치했습니다. 복부 CT에서 2 MiB 고정은 자동 조절 대비 첫 시험에서 7.0% 느렸고 추가 시험에서 5.7% 빨랐습니다. 이처럼 고정값의 개선이 반복되지 않아 자동 조절을 운영 설정으로 확정했습니다. | [시험 조건과 전체 실측 결과](docs/architecture/hardware-topology.md#5-성능-실측-및-설계-근거) |
| **라이브 실사 QA 및 국제표준 검증** | 2D/3D 전 기능, IEC 62366-1 uFMEA(U-01~U-07), WCAG 2.1 AA, 정전 및 서버 다운 복구(RTO `966 ms`), DoS `429` 차단, DICOM PS3.15 비식별화, IHE ATNA 감사 로그, PDF `pdfcraft` 검수, Orthanc QIDO/STOW/WADO 전 항목 **PASS** (실전 결함 13건 발견 및 수정) | [live-standards-dr-qa-report.md](docs/usability/live-standards-dr-qa-report.md) |
| **뷰어 편집과 내보내기** | 로컬 합성 Enhanced CT에서 Alt 올가미 부분 삭제와 실행 취소, 3D 가위 절단 입력과 복원, CSV/SR JSON과 2D/3D PNG 파일을 확인했다. 실기기와 JCloud 로그인 후 재검증은 인수인계 체크리스트를 참조한다. | [뷰어 검증 기록 및 인수인계](docs/verification/viewer-object-editing-2026-11-29.md) |
| **IEC 62366-1 사용적합성 및 uFMEA** | 의료기기 사용 오류 7대 시나리오 정의 및 UI 위험 통제 적용 | [PACS_IEC62366_1_Usability_and_uFMEA.md](docs/usability/PACS_IEC62366_1_Usability_and_uFMEA.md) |
| **상용 PACS 기능 근거 문서** | INFINITT, Sectra, Philips Vue, RadiAnt, Horos/OsiriX, OHIF/Cornerstone3D, 3D Slicer 공식 문서 기반 기능 설계 | [pacs-viewer-tools-evidence.md](docs/design/pacs-viewer-tools-evidence.md) |
| **Lean 4 형식 검증** | 임상 안전, 역할 권한, 프레임/ROI 계약, 복구 상태 머신, Orthanc DICOMweb 브리지 총 **180개 정리** 증명 | `verification/lean/` |

---

## 6. 주요 문서 인덱스

- [뷰어 편집 검증 기록 및 다음 담당자 체크리스트](docs/verification/viewer-object-editing-2026-11-29.md)
- **국제표준, 재난 복구, 취약점 라이브 검증 보고서**: [docs/usability/live-standards-dr-qa-report.md](docs/usability/live-standards-dr-qa-report.md)
- **IEC 62366-1 사용적합성 및 ISO 14971 uFMEA 보고서**: [docs/usability/PACS_IEC62366_1_Usability_and_uFMEA.md](docs/usability/PACS_IEC62366_1_Usability_and_uFMEA.md)
- **상용 PACS 뷰어 도구 공식 근거**: [docs/design/pacs-viewer-tools-evidence.md](docs/design/pacs-viewer-tools-evidence.md)
- **상용 웹 PACS 아키텍처, 하드웨어 토폴로지 및 JCloud 배포 가이드**: [docs/architecture/commercial-web-pacs.md](docs/architecture/commercial-web-pacs.md), [docs/architecture/hardware-topology.md](docs/architecture/hardware-topology.md), [docs/deploy/jcloud-deployment.md](docs/deploy/jcloud-deployment.md)
- **측정, 보정 및 영상 처리 문서**: [docs/image-processing/measurement.md](docs/image-processing/measurement.md), [docs/image-processing/profile-export-mpr.md](docs/image-processing/profile-export-mpr.md)
- **검토 및 보고서 저장 계약**: [docs/review-storage.md](docs/review-storage.md), [docs/comparison-annotation-ui.md](docs/comparison-annotation-ui.md)

---

## 7. 교육 및 연구용 고지

본 프로젝트는 대학 팀프로젝트 과제 제출과 대학 연구를 위해 개발한 웹 PACS 워크스테이션이며, 임상 진단용 의료기기로 인허가되지 않았습니다. 실제 임상 환경 적용 시 DICOM PS3.14 GSDF 모니터 캘리브레이션, 병원 물리 보안/UPS 인프라, 대표 사용자 대상 IEC 62366-1 총괄평가 및 규제 인허가 절차가 별도로 필요합니다.

## 8. 오픈소스 라이선스 및 저작권 고지

- [제3자 소프트웨어, 모델 및 데이터 고지](THIRD_PARTY_NOTICES.md)
- [웹 배포에 포함되는 프런트엔드 라이선스 원문](frontend/public/third-party-notices.txt)
