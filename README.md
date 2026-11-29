# PACS Clinical Workstation (교육 및 연구용 웹 PACS)

팀원 세 명(A, B, C)이 설계서(`병원영상검사시스템_팀공유_설계서`)와 공통 개발 계약, 그리고 국제 의료기기 소프트웨어 표준(IEC 62366-1, ISO 14971, IEC 81001-5-1, DICOM PS3.15, IHE BIR/KIN/ATNA, WCAG 2.1 AA)을 기준으로 개발하고 실서버에서 검증한 웹 PACS 워크스테이션 저장소입니다.

- **라이브 데모 (JCloud)**: `http://s.jedutools.io:20203/`
- **아키텍처**: React + TypeScript + Cornerstone3D + VTK.js (`frontend/`) / FastAPI REST API (`api/`) / Orthanc DICOMweb / Cloud Firestore + Firebase Auth / Python B, C 검증 코어

---

## 1. 주요 기능

### 2D 임상 뷰어 및 고급 PACS 도구 15종
- **기본 조작**: W/L 조절 및 프리셋(Brain, Bone, Lung, Soft), 커서 기준 확대 및 1:1 실측, 영역 확대(Box Zoom), 자동 W/L ROI, 이동, 회전, 좌우 및 상하 반전, 멀티 뷰포트(`1x1`, `1x2`, `2x2`) 및 동기화 링크, 컬러 LUT(Grayscale, PET, Hot Iron, Rainbow, Bone, Viridis)
- **계측 및 주석**: 서버 검증 선 길이(`mm`/`px`) 및 사각형 ROI(`mm²`/`px²`), 양방향 RECIST, HU 스팟 프로브, 타원/다각형/자유곡선/폴리라인 ROI, 각도기, Cobb 각도, 심흉비(CTR), 정형외과 수직/수평 기준선, 3점 원 피팅, 매직 완드 HU 자동 ROI, 수동 스케일 보정, 척추(`C1~S1`) 및 병변(`#1~#N`) 순차 스탬프, 화살표 및 메모 커서 옆 인라인 편집기(색상, 임상 의미 태그, 더블클릭 수정), 디지털 셔터 마스킹, 주석 전체 숨김(`Shift+H`) 및 삭제 잠금, 실행 취소(`Ctrl+Z`)

### 3D / MPR 재구성 및 세그멘테이션
- **2x2 MPR 및 3D 볼륨 렌더링(VTK.js)**: Axial, Coronal, Sagittal 휠 스크롤, Thick-Slab(Single, MIP, MinIP, AIP) 두께 조절, 사선 회전 교차선(-45도 ~ +45도), 더블클릭 단독 창 최대화
- **3D 볼륨 가위(3D Scissors) 및 브러시**: 올가미 영역 Inside/Outside 절단 및 복원, 세그멘테이션 브러시와 3D 부피(`mL`) 계산, 좌측 썸네일 클릭 시 2D 즉시 복귀

### 임상 워크플로, 저장, 복구 및 연동
- **판독 보고서 및 불변 버전 이력**: 대표 프레임 고정, 소견/결론 작성, 자동 로컬 초안 보존(`DraftStore`), 409 버전 충돌 보호, 동일 `operation_id` 멱등 재시도, 불변 스냅샷 재열기(`Rev 1`, `Rev 2`), 한글(`NanumGothic`) 지원 PDF 반출
- **DICOM PS3.15 비식별 반출 및 IHE ATNA 감사 추적**: 허용 목록 기반 PHI 태그 제거, 4종 UID 재발급, `BurnedInAnnotation` 2단계 육안 확인 경고, `SHA-256` 해시 대조 및 불변 감사 로그 조회
- **Orthanc DICOMweb 연동**: QIDO-RS(검사, 시리즈, 인스턴스 검색), STOW-RS(DICOM 업로드), WADO-RS(원본 가져오기 및 타 발행처 충돌 보호), 다중 DICOM 파일 일괄 업로드
- **가용성 및 보안 방어**: 최상위 및 3D 독립 React `ErrorBoundary`, FastAPI IP/메서드별 슬라이딩 윈도우 Rate Limiter(DoS 방어), 메모리 전용 인증 토큰, Firestore 소유자 격리 및 스키마 규칙([firestore.rules](firestore.rules))

---

## 2. 로컬 실행 방법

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

## 3. 테스트 및 형식 검증

Python 회귀 테스트는 `tests/`에 모여 있으며, 저장소 루트의 공용 모듈은 레거시 Streamlit과 FastAPI 양쪽에서 사용하므로 기존 경로를 유지합니다. 기능 모듈을 옮길 때는 해당 테스트와 호출부를 함께 이동하고 두 실행 경로를 검증합니다. 향후 AI 기능은 `api/features/ai/`와 `frontend/src/features/ai/` 경계에 두고, API 계약을 통해 연결합니다. AI 결과는 원본 DICOM이나 기존 주석·보고서를 직접 변경하지 않는 별도 제안으로 취급하고, 출처와 모델 버전을 보존하며 사용자 확인을 거치도록 설계합니다.

```bash
# 프론트엔드 단위, 접근성(WCAG 2.1 AA), 복구(ErrorBoundary) 테스트
cd frontend
npx vitest run

# 프론트엔드 프로덕션 빌드 및 TypeScript 타입 검사
npm run build

# Python 백엔드 및 B/C 코어 테스트
uv run --locked python -m unittest discover -v

# Lean 4 형식 명세 검증 (180개 정리)
cd verification/lean
lake build
```

---

## 4. 검증 현황 요약

| 검증 영역 | 범위 및 결과 | 상세 문서 |
|---|---|---|
| **라이브 실사 QA 및 국제표준 검증** | 2D/3D 전 기능, IEC 62366-1 uFMEA(U-01~U-07), WCAG 2.1 AA, 정전 및 서버 다운 복구(RTO `966 ms`), DoS `429` 차단, DICOM PS3.15 비식별화, IHE ATNA 감사 로그, PDF `pdfcraft` 검수, Orthanc QIDO/STOW/WADO 전 항목 **PASS** (실전 결함 13건 발견 및 수정) | [live-standards-dr-qa-report.md](docs/usability/live-standards-dr-qa-report.md) |
| **뷰어 편집과 내보내기** | 로컬 합성 Enhanced CT에서 Alt 올가미 부분 삭제와 실행 취소, 3D 가위 절단 입력과 복원, CSV/SR JSON과 2D/3D PNG 파일을 확인했다. 실기기와 JCloud 로그인 후 재검증은 인수인계 체크리스트를 참조한다. | [뷰어 검증 기록 및 인수인계](docs/verification/viewer-object-editing-2026-11-29.md) |
| **IEC 62366-1 사용적합성 및 uFMEA** | 의료기기 사용 오류 7대 시나리오 정의 및 UI 위험 통제 적용 | [PACS_IEC62366_1_Usability_and_uFMEA.md](docs/usability/PACS_IEC62366_1_Usability_and_uFMEA.md) |
| **상용 PACS 기능 근거 문서** | INFINITT, Sectra, Philips Vue, RadiAnt, Horos/OsiriX, OHIF/Cornerstone3D, 3D Slicer 공식 문서 기반 기능 설계 | [pacs-viewer-tools-evidence.md](docs/design/pacs-viewer-tools-evidence.md) |
| **Lean 4 형식 검증** | 임상 안전, 역할 권한, 프레임/ROI 계약, 복구 상태 머신, Orthanc DICOMweb 브리지 총 **180개 정리** 증명 | `verification/lean/` |

---

## 5. 주요 문서 인덱스

- [뷰어 편집 검증 기록 및 다음 담당자 체크리스트](docs/verification/viewer-object-editing-2026-11-29.md)

- **국제표준, 재난 복구, 취약점 라이브 검증 보고서**: [docs/usability/live-standards-dr-qa-report.md](docs/usability/live-standards-dr-qa-report.md)
- **IEC 62366-1 사용적합성 및 ISO 14971 uFMEA 보고서**: [docs/usability/PACS_IEC62366_1_Usability_and_uFMEA.md](docs/usability/PACS_IEC62366_1_Usability_and_uFMEA.md)
- **상용 PACS 뷰어 도구 공식 근거**: [docs/design/pacs-viewer-tools-evidence.md](docs/design/pacs-viewer-tools-evidence.md)
- **상용 웹 PACS 아키텍처 및 JCloud 배포 가이드**: [docs/architecture/commercial-web-pacs.md](docs/architecture/commercial-web-pacs.md), [docs/deploy/jcloud-deployment.md](docs/deploy/jcloud-deployment.md)
- **측정, 보정 및 영상 처리 문서**: [docs/image-processing/measurement.md](docs/image-processing/measurement.md), [docs/image-processing/profile-export-mpr.md](docs/image-processing/profile-export-mpr.md)
- **검토 및 보고서 저장 계약**: [docs/review-storage.md](docs/review-storage.md), [docs/comparison-annotation-ui.md](docs/comparison-annotation-ui.md)

---

## 6. 교육 및 연구용 고지

본 프로젝트는 교육 및 연구 목적의 웹 PACS 워크스테이션이며, 임상 진단용 의료기기로 인허가되지 않았습니다. 실제 임상 환경 적용 시 DICOM PS3.14 GSDF 모니터 캘리브레이션, 병원 물리 보안/UPS 인프라, 대표 사용자 대상 IEC 62366-1 총괄평가 및 규제 인허가 절차가 별도로 필요합니다.
