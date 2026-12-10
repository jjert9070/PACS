# 제3자 소프트웨어, 모델 및 데이터 고지

이 문서는 PACS가 사용하는 주요 라이브러리, 별도 서버 구성요소, 모델 및 데이터의 출처와 라이선스를 안내합니다. 팀 소스코드는 [별도 고지](LICENSE.md)를 참조하세요. 브라우저 배포물의 전체 고지 목록과 라이선스 본문은 [웹 배포 고지](frontend/public/third-party-notices.txt)에 있습니다.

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

| 패키지 | 고정 버전 | 라이선스 | 출처 | 고지 및 준수 조건 |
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
| Orthanc DICOMweb | Orthanc에서 실행되는 DICOMweb 플러그인. PACS는 HTTP로 요청 | AGPLv3. [플러그인 소스 및 라이선스](https://orthanc.uclouvain.be/hg/orthanc-dicomweb/file/default/README) |

## 4. 치과 AI 모델 및 데이터

| 구성요소 | 출처와 확인 범위 |
|---|---|
| Faster R-CNN 학습 및 선택형 추론 | [PyTorch](https://github.com/pytorch/pytorch/blob/main/LICENSE)와 [Torchvision](https://github.com/pytorch/vision/blob/main/LICENSE)의 프로젝트 라이선스는 BSD-3-Clause입니다. 가중치의 출처와 재배포 권한은 가중치별로 확인합니다. |
| YOLO-World 선택형 추론 | [Ultralytics](https://www.ultralytics.com/license)는 AGPL-3.0과 별도 상용 라이선스를 안내합니다. 본 저장소의 학습 및 선택형 추론 코드는 Ultralytics를 별도 환경에서 실행하며, JCloud 시연은 사전에 생성한 예측을 읽습니다. Ultralytics 코드나 가중치를 배포하는 경우 배포 대상 버전의 조건을 확인하세요. |
| 치과 CBCT V2 | Lan Feng 외, *Adults’ dental cone beam computed tomography images dataset for detecting and classifying missing teeth*, Science Data Bank, [DOI](https://doi.org/10.57760/sciencedb.26465). [데이터셋 논문](https://www.nature.com/articles/s41597-026-07156-9)의 Data availability에 명시된 데이터 라이선스는 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)입니다. 프로젝트에서는 CBCT 단면을 학습 입력으로 전처리하고 3D 주석을 평가에 사용했습니다. |
| 로그인 배경 사진 | 팀에서 제공한 [MRI 검사 장비 사진](docs/design/pacs_login_bg_mri_gantry.jpg)을 로그인 배경으로 사용합니다. 출처 기록은 [프런트엔드 고지](frontend/THIRD_PARTY_NOTICES.md)를 참조하세요. |

이 GitHub 제출본은 프로젝트 소스와 합성 시험 자료를 제공합니다. ScienceDB 원본 영상, 모델 가중치 및 운영 서버의 예측 파일은 별도 환경에서 관리합니다.

## 5. 별도 배포물의 고지 확인

Python 환경이나 서버 바이너리를 묶어 별도로 제공할 경우, 실제 배포물에 포함된 직접 및 전이 의존성의 라이선스와 저작권 문구를 확인하세요. Apache-2.0 패키지가 제공하는 `NOTICE`와 NumPy 휠에 포함된 제3자 고지도 해당 배포물에서 보존하세요.
