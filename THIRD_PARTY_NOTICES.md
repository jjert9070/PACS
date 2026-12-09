# Third-Party Open-Source Software Notices (C-D12, 설계서 21.8)

이 문서는 본 PACS 프로젝트(`pyproject.toml`, `uv.lock`, `verification/lean/`)에서 채택한 제삼자 오픈소스 패키지의 버전, 출처, 라이선스와 고지 조건을 정리합니다. 실제 배포 시 각 패키지의 원문 `LICENSE` 및 `NOTICE` 파일을 함께 보존해야 합니다.

## 1. 핵심 Python 런타임 및 애플리케이션 의존성 (`pyproject.toml`)

| 패키지 | 고정 버전 | 라이선스 | 출처 | 고지 및 준수 조건 |
|---|---|---|---|---|
| Python | 3.12+ | PSF-2.0 | https://www.python.org/ | 저작권 표시와 라이선스 전문 유지 |
| Streamlit | 1.66.1 | Apache-2.0 | https://github.com/streamlit/streamlit | Apache-2.0 원문과 배포판의 `NOTICE` 보존, 배포하는 수정 파일에 변경 표기 |
| Pillow | 13.0.0 | MIT-CMU | https://github.com/python-pillow/Pillow | 저작권 표시와 허가 고지 보존 |
| NumPy | 2.2.6 | BSD-3-Clause | https://github.com/numpy/numpy | 저작권 표시, 조건 목록, 면책 조항 보존 (바이너리 배포판에 번들된 OpenBLAS / LAPACK의 BSD-3-Clause 고지 포함) |
| opencv-python-headless | 4.12.0.88 | 패키징 MIT, OpenCV Apache-2.0, 번들 FFmpeg LGPL-2.1 | https://github.com/opencv/opencv-python#licensing | 실제 배포 휠의 라이선스 및 제3자 고지 보존 |
| pydicom | 3.0.2 | MIT | https://github.com/pydicom/pydicom | 저작권 표시와 MIT 허가 고지 보존 |
| pylibjpeg | 2.1.0 | MIT | https://github.com/pydicom/pylibjpeg | 저작권 표시와 MIT 허가 고지 보존 |
| pylibjpeg-openjpeg | 2.6.0 | MIT (OpenJPEG: BSD-2-Clause) | https://github.com/pydicom/pylibjpeg-openjpeg | MIT 및 번들된 OpenJPEG BSD-2-Clause 저작권 고지 보존 |
| pyjpegls | 1.5.1 | MIT (CharLS: BSD-3-Clause) | https://github.com/pydicom/pyjpegls | MIT 및 번들된 CharLS BSD-3-Clause 저작권 고지 보존 |
| FastAPI | 0.165.0 | MIT | https://github.com/fastapi/fastapi | 저작권 표시와 MIT 허가 고지 보존 (Starlette BSD-3-Clause, Pydantic MIT 포함) |
| Uvicorn | 0.54.0 | BSD-3-Clause | https://github.com/encode/uvicorn | 저작권 표시, 3개 조건, 면책 조항 보존 |
| python-multipart | 0.0.34 | Apache-2.0 | https://github.com/Kludex/python-multipart | Apache-2.0 원문과 고지 보존 |
| httpx | 0.28.1 | BSD-3-Clause | https://github.com/encode/httpx | 저작권 표시, 3개 조건, 면책 조항 보존 |

## 1.1 배포되는 프런트엔드 구성요소

| 패키지 | 상태 | 라이선스 | 출처 | 고지 및 준수 조건 |
|---|---|---|---|---|
| @kitware/vtk.js (VTK.js) | 36.4.1 | BSD-3-Clause | https://github.com/Kitware/vtk-js | 배포물에 저작권, 조건 및 면책 조항 보존 |
| @cornerstonejs/core, dicom-image-loader, tools | 5.19.4 | MIT | https://github.com/cornerstonejs/cornerstone3D | 저작권 표시와 MIT 허가 고지 보존 |
| React, React DOM | 19.3.1 | MIT | https://github.com/facebook/react | 저작권 표시와 MIT 허가 고지 보존 |
| Lucide React | 1.79.0 | ISC, 확장된 Feather 아이콘 MIT 고지 포함 | https://github.com/lucide-icons/lucide | 해당하는 저작권 표시와 허가 고지 보존 |

직접 및 간접 프런트엔드 패키지의 버전과 고지는 [웹 배포용 라이선스 원문](frontend/public/third-party-notices.txt)에 있습니다.

## 2. 형식 검증 도구 (개발 및 CI 전용, 런타임 미포함)

| 도구 | 버전 | 라이선스 | 출처 | 비고 |
|---|---|---|---|---|
| Lean 4 / Lake | 4.36.0 / 5.0.0 | Apache-2.0 | https://github.com/leanprover/lean4 | `verification/lean/` 형식 증명 빌드 및 CI 검증 전용 |

## 3. 클라우드 및 배포 구성요소

| 구성요소 | 용도 | 비고 |
|---|---|---|
| Firebase Auth / Cloud Firestore REST API | 사용자 인증, 메타데이터 저장, `firestore.rules` | Python 표준 라이브러리(`urllib`)로 REST 호출, 별도 독점 SDK 바이너리 미번들 |
| SQLite (Python 표준 라이브러리 `sqlite3`) | 로컬 미완료 재시도 큐, 감사 로그, 보류 정정 이력 | Public Domain |
| Orthanc | 별도 프로세스 DICOM 아카이브 | GPLv3. [Orthanc 라이선스 안내](https://orthanc.uclouvain.be/book/faq/licensing.html) |
| Orthanc DICOMweb | Orthanc에서 실행되는 DICOMweb 플러그인. PACS는 HTTP로 요청 | AGPLv3. [플러그인 라이선스 안내](https://www.orthanc-server.com/static.php?menu=resources&page=dicomweb) |

## 4. 치과 AI 모델 및 데이터

| 구성요소 | 출처와 확인 범위 |
|---|---|
| Faster R-CNN 학습 및 선택형 추론 | [PyTorch](https://github.com/pytorch/pytorch/blob/main/LICENSE)와 [Torchvision](https://github.com/pytorch/vision/blob/main/LICENSE)의 프로젝트 라이선스는 BSD-3-Clause입니다. 가중치의 출처와 재배포 권한은 가중치별로 확인합니다. |
| YOLO-World 선택형 추론 | [Ultralytics](https://www.ultralytics.com/license)는 AGPL-3.0과 별도 상용 라이선스를 안내합니다. 코드 및 가중치 배포 범위와 해당 버전의 조건을 확인합니다. |
| 치과 CBCT V2 | Lan Feng 외, *Adults’ dental cone beam computed tomography images dataset for detecting and classifying missing teeth*, Science Data Bank, [DOI](https://doi.org/10.57760/sciencedb.26465). [프로젝트 검토 기록](docs/dental/phase6-model-license-decision.md)은 CC BY 4.0으로 기록합니다. 데이터를 재공유할 때 배포 원문을 확인하고 출처, 라이선스 및 변경 여부를 밝힙니다. |

## 5. 배포 전 확인 체크리스트

- [ ] `uv.lock`에 고정된 모든 전이 의존성(transitive dependencies)의 라이선스 메타데이터를 릴리스 전 `importlib.metadata`로 재점검한다.
- [ ] GPL/AGPL 계열 전이 패키지가 런타임 의존성에 유입되지 않았는지 확인한다.
- [ ] Apache-2.0 패키지(`streamlit`, `opencv-python-headless`)의 `NOTICE` 파일과 NumPy 바이너리 번들(OpenBLAS) 고지를 배포 아티팩트에 포함한다.
