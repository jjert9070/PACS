# 상용 웹 PACS 아키텍처 전환 설계 (`FastAPI` + `Orthanc` + `React / Cornerstone3D / VTK.js`)

이 문서는 기존 Streamlit 프로토타입에서 상용 웹 PACS 구조로 단계적 전환하기 위한 확정 아키텍처와 1단계 완료 현황을 기록합니다.

## 1. 목표 아키텍처 (3계층 분리)

| 계층 | 채택 기술 | 역할과 책임 |
| --- | --- | --- |
| **프론트엔드 (Phase 3)** | React + TypeScript + Cornerstone3D (내부 VTK.js, WebGL 2) | 2D 단일 및 다중 프레임, 3면 MPR, 사선(Oblique) 회전, 3D 볼륨 렌더링, Window/Level, 멀티 뷰포트(1×1, 1×2, 2×2), 주석과 보고서 UI |
| **애플리케이션 API (Phase 1 완료)** | **FastAPI + Uvicorn (`api/`)** | Firebase Bearer 토큰 검증(`accounts:lookup`), 소유자 권한 검사, 기존 검증된 B와 C 순수 Python 모듈(디코더, 보정/측정, MPR/VTK 직렬화, 검토/보고서/PDF, 비식별 반출, 감사 로그)을 REST API(`/api/v1/*`)로 노출 |
| **DICOM 아카이브 (Phase 2 완료)** | **Orthanc (`orthanc` + `orthanc-dicomweb`)** | 병원 장비 DIMSE(`C-STORE`, `C-MOVE`, Worklist) 수신과 표준 DICOMweb(`QIDO-RS`, `WADO-RS`, `STOW-RS`) 제공, `127.0.0.1:8042` 내부 전용 배치 및 FastAPI `/api/v1/dicomweb/*` 인증 브리지 연계 |
| **메타데이터 및 보안 규칙** | Cloud Firestore (`firestore.rules`) + 로컬 불변 원본 저장소 | 소유자 단위 접근 통제, 낙관적 버전 충돌 방지, 불변 보고서/검토 이력과 감사 로그 보존 |

## 2. 1단계 완료: FastAPI 백엔드 (`api/`)

실행 방법:

```bash
uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
```

주요 엔드포인트(`/openapi.json` 및 `/docs` 자동 제공):

- **시스템과 인증**: `GET /api/v1/health`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me`
- **환자, 검사와 시리즈**: `GET/POST /api/v1/patients`, `GET/POST /api/v1/studies`, `GET/POST /api/v1/studies/{study_id}/series`
- **DICOM 원본과 프레임**: `POST/GET .../instances`, `GET .../instances/{sop_uid}/raw` (`application/dicom`), `GET .../frames/{frame_index}` (프리셋, 수동, 자동 Window/Level PNG)
- **신뢰 측정과 프로파일**: `POST /api/v1/measurements/evaluate`, `POST /api/v1/measurements/line-profile`
- **3D/MPR과 VTK.js**: `POST .../vtk-bundle` (`vtkImageData` + `vtkPolyData`), `POST .../mpr-fallback` (WebGL 미지원 2D PNG 폴백)
- **검토, 보고서와 PDF**: `POST /api/v1/reviews`, `POST /api/v1/reviews/{id}/load`, `POST /api/v1/reports`, `POST /api/v1/reports/list`, `POST /api/v1/reports/{id}/load`, `POST /api/v1/reports/{id}/pdf`
- **비식별 반출, 보류 정정과 감사**: `POST /api/v1/export/anonymize`, `POST/GET /api/v1/holds`, `GET /api/v1/audit/events`, `POST /api/v1/admin/roles`

## 3. 보안과 검증 원칙 유지

- 클라이언트가 임의로 보낸 `uid` 헤더를 절대 신뢰하지 않으며, 모든 보호 엔드포인트는 `Authorization: Bearer <Firebase ID Token>`을 Firebase `accounts:lookup`으로 검증한 뒤 `Session`을 구성합니다.
- 기존 B와 C 순수 Python 모듈과 Lean 4 형식 검증(`verification/lean/`, 15개 모듈 162개 정리)을 그대로 재사용하므로, Streamlit에서 React/Cornerstone3D로 프론트엔드를 교체해도 원본 무결성과 임상 경계 불변식이 그대로 유지됩니다.
