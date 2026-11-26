# PACS Clinical Workstation UI Design & Developer Handoff Spec (v3 Final)

이 문서는 디자인 툴(FigCraft 또는 Figma)이 없는 프론트엔드 개발자(A 담당)도 별도 프로그램 없이 바로 React + Tailwind CSS + Cornerstone3D + VTK.js로 확정 UI를 구현할 수 있도록 정리한 개발 명세서입니다.

## 1. 시안 파일 안내 (`docs/design/`)

| 파일 | 용도 | 여는 방법 |
|---|---|---|
| `pacs_final_0_login.png` / `.svg` | Screen 0: 임상 PACS 로그인 및 보안 게이트 (라이브 인프라 상태, Firebase Auth, 401/세션 정책) | 브라우저, GitHub, Figma 드래그 임포트 |
| `pacs_final_1_workstation.png` / `.svg` | Screen 1: 2x2 MPR + 3D 워크스테이션 (메뉴바, 리본바, 환자 배너, 로그아웃) | 브라우저, GitHub, Figma 드래그 임포트 |
| `pacs_final_2_worklist.png` / `.svg` | Screen 2: 검사 목록 Worklist 및 Orthanc 보관소, 보류 검토, 감사 로그 | 브라우저, GitHub, Figma 드래그 임포트 |
| `pacs_final_3_prior_guards.png` / `.svg` | Screen 3: 1x2 동일 환자 Prior 비교 및 409/413/WebGL Fallback/로그아웃 가드 | 브라우저, GitHub, Figma 드래그 임포트 |
| `pacs_final_4_design_system.png` / `.svg` | Screen 4: 디자인 시스템, 단축키 맵, FastAPI 1:1 연동 표 | 브라우저, GitHub, Figma 드래그 임포트 |
| `pacs_clinical_design_final.fig` | Figma용 통합 디자인 파일 (실험 내보내기) | Figma 데스크톱 또는 웹 임포트 |
| `pacs_clinical_design_final.figcraft` | FigCraft 마스터 원본 파일 | FigCraft |

---

## 2. 컬러 토큰 (DICOM PS3.14 암실 판독 표준)

```ts
// tailwind.config.ts 참고 토큰
export const pacsColors = {
  viewportBg: "#000000",     // DICOM 영상 캔버스 전용 (순수 검정)
  appBg: "#080A0E",          // 앱 최외곽 배경
  menuBg: "#05070B",         // 최상단 메뉴바
  chromeBg: "#0A0D12",       // 좌우 패널, 테이블 기본 배경
  ribbonBg: "#0B0F17",       // 리본바, 상단 네비게이션
  cardBg: "#0F141D",         // 카드, 입력창, 테이블 헤더
  bannerBg: "#0F1622",       // 환자 정보 배너
  borderHairline: "#18202C", // 1px 패널 구분선
  borderControl: "#243044",  // 비활성 버튼 및 입력 테두리

  cyanPrimary: "#0EA5E9",    // Primary CTA 버튼
  cyanActive: "#38BDF8",     // 활성 뷰포트 테두리, 선택 상태, CT 배지
  cyanTintBg: "#12344C",     // 활성 도구/탭 배경
  cyanText: "#7DD3FC",       // 활성 도구 텍스트

  emerald: "#10B981",        // SHA-256 일치, 서버 검증 계측, API/Orthanc 정상
  emeraldText: "#34D399",    // Verified 텍스트
  emeraldTintBg: "#0A3628",  // Verified 배지 및 승인 버튼 배경

  amber: "#F59E0B",          // 보류(Hold), HTTP 409 충돌, BurnedInAnnotation 경고
  amberText: "#FCD34D",      // 경고 텍스트
  amberTintBg: "#2E1E0B",    // 경고 배너 및 모달 헤더 배경

  danger: "#EF4444",         // HTTP 413 차단, SOP UID 충돌, 로그아웃 테두리
  dangerText: "#FCA5A5",     // 위험 및 로그아웃 텍스트
  dangerTintBg: "#2A1215",   // 로그아웃 및 차단 버튼 배경

  purple: "#A855F7",         // Prior 과거 검사, MR 모달리티, Sagittal 기준선
  purpleText: "#C084FC",     // Prior 텍스트
  purpleTintBg: "#2E1C4A",   // Prior 배지 배경

  textPrimary: "#F8FAFC",    // 환자명, 제목
  textBody: "#CBD5E1",       // 일반 UI 텍스트
  textMuted: "#94A3B8",      // DICOM 보조 메타데이터
  textSubtle: "#64748B",     // 그룹 라벨, 힌트
};
```

---

## 3. 고정 레이아웃 치수 (`1600 x 960` 기준)

1. **상단 크롬 (총 `118px`, 스크롤 고정)**
   - **Menu Bar (`28px`, `#05070B`)**: 앱 로고, `파일(F)`, `편집(E)`, `보기(V)`, `도구(T)`, `MPR/3D(M)`, `비교(C)`, `보고서(R)`, `감사(A)`, `도움말(H)` + 우측 `FastAPI 200`, `Orthanc Online`, 사용자명(`Dr. Admin`), **`로그아웃`** 버튼(`#2A1215` 배경 / `#EF4444` 테두리).
   - **Ribbon Bar (`54px`, `#0B0F17`)**: 6개 기능 그룹과 하단 그룹 라벨
     - 그룹 1: 레이아웃 / Hanging Protocol (`2x2 MPR + 3D`, `1x2 Prior 비교`)
     - 그룹 2: 윈도우 프리셋 (`[1] Brain`, `[2] Bone`, `[3] Lung`, `[4] Soft`)
     - 그룹 3: 탐색 및 슬라이스 동기화 (`[C] Crosshairs`, `[W] W/L`, `[Z] Zoom`, `[P] Pan`)
     - 그룹 4: 계측 및 HU 분석 (`[L] Length`, `[R] ROI`, `[A] Angle`)
     - 그룹 5: MPR / 3D / 재생 (`[M] MIP`, `[Space] Cine`, `[0] Reset`)
     - 그룹 6: 보고서 및 안전 반출 (`판독 보고서 PDF 출력`, `비식별 사본 반출`)
   - **Patient Banner (`34px`, `#0F1622`, 좌측 `4px` `#38BDF8` 액센트 바)**:
     - 환자명, `PatientID`, 성별/나이/생년월일, `MRN`, `Accession`, 검사명, 처방의, 우측 `Prior 검사` 배지, `판독 상태 (Rev)` 배지.
2. **작업 영역 (`height: calc(100vh - 118px)`)**
   - **좌측 시리즈 썸네일 패널 (`190px`, `#0A0D12`)**: `현재 검사` / `Orthanc` 탭, 드래그 앤 드롭 시리즈 썸네일 카드, Prior 검사 그룹.
   - **중앙 2x2 뷰포트 캔버스 (`flex: 1`, 순수 `#000000`, 화면 70% 이상 확보)**:
     - 활성 뷰포트 테두리 `1.5px solid #38BDF8`, 비활성 `1px solid #18202C`.
     - 4코너 DICOM 오버레이 + 중앙 4변 해부학 방향 표지(`A/P/R/L/S/I`) + 물리 `10 cm` 스케일 바.
   - **우측 판독/계측/감사 패널 (`291px`, `#0A0D12`)**: `측정 추적`, `판독 보고서`, `감사 / 반출` 탭.

---

## 4. 판독실 키보드 단축키 및 마우스 매핑

| 입력 | 동작 |
|---|---|
| `1` / `2` / `3` / `4` | W/L 프리셋: Brain (`40/80`), Bone (`400/1800`), Lung (`-600/1500`), Soft (`40/400`) |
| `W` / `Z` / `P` / `C` | Window/Level 드래그, Zoom, Pan, 3D Crosshairs 동기화 |
| `L` / `R` / `A` / `H` | Length(mm), Elliptical ROI(mm2/HU), Angle, Line HU Profile |
| `M` / `Space` / `I` / `0` | Slab MIP 토글(5/10mm), Multi-Frame Cine 재생/일시정지, Invert 반전, Reset |
| 마우스 휠 / 우클릭 드래그 / 중클릭 | 슬라이스 스크롤 / 빠른 W/L 조절 / Pan 이동 |

---

## 5. 프론트엔드 ↔ FastAPI 백엔드 1:1 연동 및 필수 안전 가드

라이브 Swagger 문서: `http://s.jedutools.io:20203/docs` (35개 라우트, 33개 Firebase Bearer 보호)

| 화면 / 기능 | 프론트엔드 라이브러리 | FastAPI 엔드포인트 | 필수 가드 (Lean 4 검증 규칙) |
|---|---|---|---|
| 인증 및 메뉴바 로그아웃 | Firebase Web SDK | `Authorization: Bearer <idToken>` | 로그아웃 시 토큰 즉시 파기, 미저장 초안 확인 모달, `401` 시 초안 로컬 보존 |
| Worklist 및 Orthanc | React Table + TanStack Query | `GET /api/v1/studies`, `POST /api/v1/dicomweb/studies`, `GET /api/v1/dicomweb/studies` | 20 MB 초과 시 `HTTP 413` 토스트 차단, 보류(`HOLD`) 승인/반려 |
| 2x2 MPR + 3D 뷰포트 | Cornerstone3D + VTK.js | `GET /api/v1/series/{id}/vtk-bundle`, `POST /api/v1/mpr/fallback` | WebGL 불가 시 2D Fallback 자동 전환 배너, 파생 뷰 라벨 표시 |
| 계측 및 HU 프로파일 | Cornerstone3D Tools + Chart | `POST /api/v1/measurements/evaluate`, `POST /api/v1/measurements/line-profile` | `PixelSpacing` 미존재 시 `mm` 표기 금지 (`px`만 표기) |
| 구조화 판독 보고서 및 PDF | React Form + Conflict Modal | `POST /api/v1/reports`, `POST /api/v1/reports/{id}/pdf` | `HTTP 409` 충돌 시 작성 중 초안 보존 및 최신 Rev 비교/병합 모달 |
| 비식별 반출 및 감사 로그 | Blob Download + Audit Feed | `POST /api/v1/export/anonymize`, `GET /api/v1/audit/events` | `BurnedInAnnotation=YES` 차단, 미기록 시 시각 검수 경고 표시 |
