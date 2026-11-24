# Third-Party Open-Source Software Notices (C-D12, 설계서 21.8)

이 문서는 본 PACS 프로젝트(`pyproject.toml`, `uv.lock`, `verification/lean/`)에서 채택한 제삼자 오픈소스 패키지의 버전, 출처, 라이선스와 고지 조건을 정리합니다. 실제 배포 시 각 패키지의 원문 `LICENSE` 및 `NOTICE` 파일을 함께 보존해야 합니다.

## 1. 핵심 Python 런타임 및 애플리케이션 의존성 (`pyproject.toml`)

| 패키지 | 고정 버전 | 라이선스 | 출처 | 고지 및 준수 조건 |
|---|---|---|---|---|
| Python | 3.12+ | PSF-2.0 | https://www.python.org/ | 저작권 표시와 라이선스 전문 유지 |
| Streamlit | 1.55.0 | Apache-2.0 | https://github.com/streamlit/streamlit | Apache-2.0 원문과 `NOTICE` 보존, 변경 시 변경 고지 |
| Pillow | 12.3.0 | MIT-CMU | https://github.com/python-pillow/Pillow | 저작권 표시와 허가 고지 보존 |
| NumPy | 2.2.6 | BSD-3-Clause | https://github.com/numpy/numpy | 저작권 표시, 조건 목록, 면책 조항 보존 (바이너리 배포판에 번들된 OpenBLAS / LAPACK의 BSD-3-Clause 고지 포함) |
| opencv-python-headless | 4.12.0.88 | Apache-2.0 | https://github.com/opencv/opencv-python | Apache-2.0 원문과 OpenCV 제삼자 고지 보존 |
| pydicom | 3.0.1 | MIT | https://github.com/pydicom/pydicom | 저작권 표시와 MIT 허가 고지 보존 |
| pylibjpeg | 2.1.0 | MIT | https://github.com/pydicom/pylibjpeg | 저작권 표시와 MIT 허가 고지 보존 |
| pylibjpeg-openjpeg | 2.6.0 | MIT (OpenJPEG: BSD-2-Clause) | https://github.com/pydicom/pylibjpeg-openjpeg | MIT 및 번들된 OpenJPEG BSD-2-Clause 저작권 고지 보존 |
| pyjpegls | 1.5.1 | MIT (CharLS: BSD-3-Clause) | https://github.com/pydicom/pyjpegls | MIT 및 번들된 CharLS BSD-3-Clause 저작권 고지 보존 |
| FastAPI | 0.165.0 | MIT | https://github.com/fastapi/fastapi | 저작권 표시와 MIT 허가 고지 보존 (Starlette BSD-3-Clause, Pydantic MIT 포함) |
| Uvicorn | 0.54.0 | BSD-3-Clause | https://github.com/encode/uvicorn | 저작권 표시, 3개 조건, 면책 조항 보존 |
| python-multipart | 0.0.34 | Apache-2.0 | https://github.com/Kludex/python-multipart | Apache-2.0 원문과 고지 보존 |
| httpx | 0.28.1 | BSD-3-Clause | https://github.com/encode/httpx | 저작권 표시, 3개 조건, 면책 조항 보존 |

## 1.1 프론트엔드 3D 및 MPR 채택 예정 구성요소 (상용 웹 프론트엔드 반영 예정)

| 패키지 | 상태 | 라이선스 | 출처 | 고지 및 준수 조건 |
|---|---|---|---|---|
| @kitware/vtk.js (VTK.js) | 채택 결정 (이슈 #48, React/Cornerstone3D 프론트엔드 번들 시 확정 버전 기입 예정) | BSD-3-Clause | https://github.com/Kitware/vtk-js | 소스 및 배포 번들에 저작권 표시, 3개 조건, 면책 조항 보존 및 원저작자(Kitware) 무단 보증 홍보 금지 |
| @cornerstonejs/core (Cornerstone3D) | 상용 프론트엔드 채택 예정 (이슈 #48, 번들 시 확정 버전 기입 예정) | MIT | https://github.com/cornerstonejs/cornerstone3D | 저작권 표시와 MIT 허가 고지 보존 (내부 VTK.js BSD-3-Clause 포함) |

## 2. 형식 검증 도구 (개발 및 CI 전용, 런타임 미포함)

| 도구 | 버전 | 라이선스 | 출처 | 비고 |
|---|---|---|---|---|
| Lean 4 / Lake | 4.36.0 / 5.0.0 | Apache-2.0 | https://github.com/leanprover/lean4 | `verification/lean/` 형식 증명 빌드 및 CI 검증 전용 |

## 3. 클라우드 및 배포 구성요소

| 구성요소 | 용도 | 비고 |
|---|---|---|
| Firebase Auth / Cloud Firestore REST API | 사용자 인증, 메타데이터 저장, `firestore.rules` | Python 표준 라이브러리(`urllib`)로 REST 호출, 별도 독점 SDK 바이너리 미번들 |
| SQLite (Python 표준 라이브러리 `sqlite3`) | 로컬 미완료 재시도 큐, 감사 로그, 보류 정정 이력 | Public Domain |
| Orthanc + orthanc-dicomweb | 별도 프로세스 DICOM 아카이브 및 DICOMweb 서버 (`127.0.0.1:8042`) | GPL-3.0 (독립 서버 프로세스로 HTTP DICOMweb 통신만 수행, 본 Python 코드에 링크하거나 임포트하지 않음) |

## 4. 배포 전 확인 체크리스트

- [ ] `uv.lock`에 고정된 모든 전이 의존성(transitive dependencies)의 라이선스 메타데이터를 릴리스 전 `importlib.metadata`로 재점검한다.
- [ ] GPL/AGPL 계열 전이 패키지가 런타임 의존성에 유입되지 않았는지 확인한다.
- [ ] Apache-2.0 패키지(`streamlit`, `opencv-python-headless`)의 `NOTICE` 파일과 NumPy 바이너리 번들(OpenBLAS) 고지를 배포 아티팩트에 포함한다.
