# PACS 웹 워크스테이션 국제표준, 재난 복구 및 취약점 실사용 검증 보고서

- **작성일**: 2026-11-27
- **검증 대상**: PACS Clinical Workstation (React + TypeScript + Cornerstone3D + VTK.js + FastAPI + Orthanc DICOMweb + Cloud Firestore)
- **실서버 환경**: JCloud (`http://s.jedutools.io:20203/`, Nginx + `pacs-api.service` + Orthanc)
- **기준 커밋 및 PR**: `c64167a` (PR #64 `feature/viewer-clinical-tools` -> `develop`, Issue #65)
- **적용 국제 표준**: IEC 62366-1:2015 (+AMD1:2020), ISO 14971, IEC 62304, IEC 81001-5-1, IEC 80001-1, ISO/IEC 27799, HIPAA Security Rule (45 CFR 164.308(a)(7)), DICOM PS3.14 / PS3.15, IHE BIR / KIN / ATNA, WCAG 2.1 AA / WAI-ARIA

---

## 1. 검증 목적 및 방법론

기존 자동화 단위 테스트(Vitest, Python unittest)와 형식 검증(Lean 4 180개 정리)만으로는 실제 브라우저 렌더링, 좁은 해상도 레이아웃, JCloud 리눅스 서버 환경(폰트, 게이트웨이 502, 프로세스 중지), JavaScript와 Python 간 JSON 직렬화 차이를 모두 잡아내기 어렵다.

이에 본 검증은 **실제 배포된 JCloud 서버와 브라우저에서 직접 버튼을 클릭하고 장애를 주입(Fault Injection)하는 실사 방식**으로 수행했다.

- **검증 데이터**:
  - 3D 다중 슬라이스 보정 CT 팬텀 `DEMO-3D-001` (`PACS-DEMO`, 12 슬라이스, `128x128`, `PixelSpacing 1.0/1.0 mm`, `verified`)
  - 미보정 합성 영상 `SYN-0001` (`PACS-EDU-SYNTH`, `256x256`, `unverified`)
  - Orthanc 다중 슬라이스 검사 `SYN-3D-001` (24 인스턴스) 및 비식별 반출 파일 `DEID-3927440b11d6`

---

## 2. 국제표준 항목별 실사 검증 결과 요약

| 표준 영역 | 세부 검증 항목 | 최종 결과 | 주요 실측 근거 |
|---|---|---|---|
| **IHE BIR / 임상 뷰어 2D 및 3D** | 기본 조작, 고급 임상 도구 15종, MPR/3D, 3D 볼륨 가위, 썸네일 즉시 2D 복귀 | **PASS** | 15종 도구와 Thick-Slab(MIP/MinIP/AIP), 사선 교차선, 3D 가위 17포인트 절단 및 복원 통과 |
| **IEC 62366-1 / ISO 14971 (uFMEA U-01~U-07)** | 반전 경고 배지, 미보정 단위 차단 및 `(참고)` 표기, 2D/3D 모드 격리, 알림 3단계 분리, 2단계 초기화 확인, 주석 잠금 삭제 차단 | **PASS** | U-01 반전 배지와 `'A'` 표지 5.2 px 분리, U-02 미보정 `mm` 차단, U-04 잠금 시 `×` 비활성화 및 삭제 차단 확인 |
| **WCAG 2.1 AA / WAI-ARIA** | 건너뛰기 링크, 랜드마크, `menubar` 및 `tablist` 화살표 키 탐색, `aria-modal="true"`, 800x760 좁은 창 레이아웃 | **PASS** | 상위 60개 버튼 무명 버튼 0건, `ArrowRight` 탭 이동, 모달 `aria-modal="true"`, 800px 하단 HUD 높이 `39.6 px` 유지 |
| **HIPAA / ISO 27799 / IEC 80001-1 (재난 및 정전 복구)** | 시나리오 A(PC 정전 강제 새로고침), 시나리오 B(저장 중 API 서버 중지 502 및 재기동 재시도), 시나리오 D(서버 백업 SHA-256 및 RTO 실측) | **PASS** | 정전 후 미저장 초안과 클라우드 주석 8건 100% 복원, `pacs-api.service` 중지 502 시 텍스트 보존, 재기동 RTO **`966 ms`**, 백업 SHA-256 검증 통과, 복구 후 `같은 요청 다시 시도` `200 OK` (`Rev 1`) 저장 확인 |
| **IEC 81001-5-1 (가용성 및 취약점 방어)** | React `ErrorBoundary`(앱 최상위 및 3D 격리), FastAPI Rate Limiter(DoS 폭주 차단), 위조 토큰 차단, 서버 계측 무결성 재검증 | **PASS** | 위조 토큰 `401`, `/api/v1/overlays/save` 125회 폭주 시 121~125번째 즉시 `429 Too Many Requests` (`Retry-After: 60`) 차단, 폭주 중 `/api/v1/health` `200 OK` 유지 |
| **DICOM PS3.15 (비식별 사본 반출)** | 2단계 육안 확인 경고, `deidentified.dcm` 다운로드 및 `pydicom` 헤더/픽셀 교차 검수 | **PASS** | `PatientIdentityRemoved='YES'`, `PatientName/ID` 치환(`DEID-3927440b11d6`), 4종 UID `2.25.*` 재발급, 사설 및 날짜 태그 0건, SHA-256 헤더와 감사 로그 100% 일치 |
| **IHE ATNA (불변 감사 추적)** | `불변 감사 로그` 이벤트 기록, `X-PACS-Audit-Event-Id` 대조, 행동 필터 및 비허용 행동 차단 | **PASS** | 이벤트 `c5bbab1a7a844d9a95198797e8ef9627` 일치, `anonymize_export` 필터 `200 OK`, 비허용 행동 `422` 차단 |
| **보고서 불변 이력 및 PDF 산출물 (`pdfcraft` 검수)** | `Rev 1` -> `Rev 2` 저장, 과거 `Rev 1` 불변 스냅샷 재열기, `저장 버전 PDF` 다운로드 및 `pdfcraft` 검수 | **PASS** | JCloud `fonts-nanum` 설치 후 `report-23aba9c7-rev2.pdf` (`19,775` bytes, A4 1페이지)에서 비진단 면책 문구, 계측 3건(`verified`), 한글 `소견`/`결론` 깨짐 없이 렌더링 확인 |
| **Orthanc DICOMweb (QIDO-RS, STOW-RS, WADO-RS)** | 상태 점검, 검사/시리즈/24인스턴스 조회, 비식별 DICOM 업로드 후 즉시 재조회, WADO 가져오기 및 타 발행처 충돌 보호 | **PASS** | 상태/QIDO/STOW/WADO 전 구간 `200 OK`, `DEID-3927440b11d6` 업로드 직후 목록 3건 -> 4건 반영, 불일치 발행처 `409` 및 연결 보류 차단 |
| **잔여 경계 시나리오 (보류 큐, RBAC, 악성/초과 업로드, 동일 환자 필터)** | `GET /api/v1/holds`, `GET /api/v1/admin/roles`, `fake_not_dicom.dcm`(53 B) 및 `oversize_21mb.dcm`(21 MB) 업로드 차단, 동일 환자 Prior 조회 | **PASS** | 보류/역할 API `200 OK`, 21 MB 초과 파일 즉시 차단 및 안내, 비-DICOM 파일 차단(문자열 예외 무음 비활성화 결함 추가 수정) |
| **실제 임상, RLE 압축 및 3프레임 다중 프레임 DICOM** | 실 CT(`128x128`), RLE 무손실 압축 MR(`64x64`, `0.3125 mm/px`), 3프레임 CT(`1CT-MF3`), `IssuerOfPatientID` 누락 및 미지원 초음파 SOP Class 차단, 1시간 Firebase 토큰 만료(`401`) 복구 | **PASS** | 실 CT `ReconstructionDiameter` 불일치 거짓 `mm` 차단, RLE MR `9.0625 mm / 29 px` (`0.3125 mm/px` 오차 0%), 3프레임 CT `1/3 -> 2/3 -> 3/3` 탐색 및 프레임별 캔버스/초안 완전 격리, `missing_tag`/`unsupported`/`401` 안전 차단 (콘솔 에러 0건) |

---

## 3. 실사용 검증으로 발견하고 해결한 결함 13건

| 구분 | 커밋 / 조치 | 발견된 실전 결함 | 적용한 수정 및 검증 결과 |
|---|---|---|---|
| **1~5. 뷰어 및 3D 기능 5건** | `e4976b2` | 3D 볼륨 가위 2점 멈춤, 프레임 초기화 모달 버튼 문구 오표기, 우클릭 메뉴 800px 하단 잘림, 선택 HUD와 상단 도구 바 겹침, MPR 휠 패시브 경고 및 3D 라벨 겹침 | `VolumeView.tsx`, `App.tsx`, `Viewport.tsx`, `styles.css` 수정 및 5/5 라이브 재검증 통과 |
| **6. 반응형 HUD 늘어짐** | `173d412` | `900px` 이하 화면에서 `.selected-object-hud`에 `top: 6px`와 `bottom: 10px`가 동시 적용되어 세로로 뷰포트 전체를 덮음 | `styles.css` `@media (max-width: 900px)`에서 `top: auto; bottom: 6px;` 분리 및 `800x760` 높이 `39.6 px` 확인 |
| **7~11. 국제표준 UI 및 WAI-ARIA 5건** | `8df9cc6` | 반전 배지가 `'A'` 방향 표지를 가림, 수동 보정/잠금 배지가 우상단 오버레이와 겹침, `주석 잠금 ON`에서도 `측정 추적` `×` 삭제 가능, `tablist` 화살표 키 미지원, 모달 `aria-modal="true"` 누락 | `styles.css`, `App.tsx`, `Dialog.tsx` 수정 (`accessibility.test.tsx` 포함 19/19 통과) 및 5/5 라이브 재검증 통과 |
| **12. 가용성 및 DB 마비 취약점 보강** | `0130ce7` | 최상위 및 3D React `ErrorBoundary` 부재(예외 시 전체 버튼 소실 위험), FastAPI 요청 폭주 속도 제한 부재 | `ErrorBoundary.tsx` 추가(`ErrorBoundary.test.tsx` 통과), `api/main.py` 슬라이딩 윈도우 Rate Limiter 적용 및 125회 폭주 `429` 차단 실측 |
| **13. JS 정수 vs Python 실수 보고서 저장 422 및 PDF 한글 깨짐** | `15a98e3`, `c64167a`, JCloud `fonts-nanum` | JS가 `27.0`/`1681.0`을 정수 `27`/`1681`로 직렬화해 Python `json.dumps` 문자열 비교에서 `422` 거부, `retryable: false` 시 재시도 버튼 잔존, JCloud Ubuntu 한글 폰트 부재로 PDF `소견`/`결론`이 `□□`로 깨짐 | `review_annotations.py` 수치 동등성 비교(`_json_equal`) 적용, `report_store.py` 상세 사유 반환, `App.tsx` 비재시도 보류 해제, JCloud `fonts-nanum` 설치 후 `200 OK` 저장 및 `pdfcraft` 한글 정상 렌더링 확인 |
| **14. 비-DICOM 파일 첨부 시 무음 버튼 비활성화** | `a828aeb` (`StorageDialogs.tsx`) | `dicom-parser`가 `Error` 객체가 아닌 문자열 예외를 던져 `(error as Error).message`가 `undefined`가 되며 안내 문구 없이 등록 버튼만 비활성화됨 | `StorageDialogs.tsx`에서 문자열 예외를 안전하게 처리해 `"올바른 DICOM (.dcm) 파일이 아닙니다. 파일 형식을 확인하세요."` 안내 문구 출력 및 라이브 재검증 통과 |
| **15. 단일 다중 프레임 CBCT 3D/MPR 422 거부** | `75d3e39` (`vtk_handoff.py`) | `vtk_handoff.py`가 단일 프레임 시리즈만 읽어 30프레임 치과 CBCT(`DENTAL-30F-001`)의 `vtk-bundle`/`mpr-fallback`이 `422`로 실패함 | `_expand_multiframe_slices` 추가 후 30프레임 치과 CBCT `160x160x30` 2x2 MPR, 3D 볼륨, Thick-Slab MIP, 사선 교차선, 3D 가위, `서버 2D` 폴백 전부 `200 OK` 통과 |
| **16. 3D 절단(Clipping) OFF/초기화 미해제 및 방향 큐브 겹침** | 후속 수정 (`VolumeView.tsx`, `styles.css`) | `3D 절단 OFF` 또는 `초기화` 시 클리핑 평면이 유지돼 3D 볼륨이 잘린 채 남고, `Crop X/Y/Z` 바가 `S A L` 방향 큐브와 겹침 | `resetClipPlanes()`를 `3D 절단 OFF`와 3D/상단 `초기화`에 연결, `.clip-controls` 우측 여백(`right: 74px`) 및 `.mpr-edge-marker.edge-t`(`top: 26px`) 조정 |

---

## 4. `pdfcraft` PDF 산출물 최종 검수 기록

- **검수 대상**: `report-23aba9c7-rev2.pdf` (`POST /api/v1/reports/23aba9c76df0475793a258d548b7d704/pdf`, `19,775` bytes)
- **`doc_info` 확인**: PDF 1.4, 1페이지(`595x842 pt`, A4), 손상 및 경고 0건, JavaScript 없음
- **`text_extract` 확인**: 비진단 면책 제목(`PACS Review Report (Non-Diagnostic / Academic Snapshot)`), `Revision: 2`, `Study/Series/Object UID`, `Source SHA-256`, 검증 계측 3건(`27 mm`, `28 mm`, `1681 mm2`, `status=verified`) 정상 추출
- **`page_render` (144 DPI) 시각 검수**: 한글 `소견`, `결론` 및 본문 텍스트와 대표 DICOM 프레임 썸네일이 깨짐(`□□`) 없이 선명하게 출력됨을 육안 확인

---

## 5. 향후 인허가 및 인프라 확장 과제 (교육 및 연구 경계)

본 시스템은 교육 및 연구용 웹 PACS이며, 실제 병원 임상 배포 및 식약처/FDA/CE 인허가를 위해서는 소프트웨어 단독 검증 외에 아래 과제가 추가로 필요하다.

- **DICOM PS3.14 GSDF**: 진단용 의료 모니터 하드웨어 휘도 캘리브레이션
- **ISO/IEC 27799 / HIPAA 물리 인프라**: 병원 서버실 무정전 전원 장치(UPS), 비상 발전기 자동 전환, 지리적 이중화 백업
- **IEC 62366-1 (5.9 총괄평가)**: 독립된 모의 판독 환경에서 대표 사용자 15명 이상 대상 총괄평가 수행
- **감사 로그 확장**: 현재 비식별 반출 중심의 감사 기록에 더해 보고서 열람, 조회, 로그인 실패 이력까지 확장 가능
