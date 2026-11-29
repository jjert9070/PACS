# 선·사각형 측정과 보정 (담당 B, Issue #38)

기준 브랜치는 `develop` `865fd4e`에서 만든 `feature/B-measurement-tools`이고, 공통 개발 계약 R2.1을 따른다.

이 문서의 범위는 다음과 같다.
- **포함:** 원본 픽셀 좌표의 선 길이와 사각형 면적, 그리고 근거가 확인된 경우의 mm 값
- **제외:** 3D 거리·부피, 다중 프레임, 수동 보정, 임상 정확도 보증

## 1. 파일과 함수

| 파일 | 내용 |
|---|---|
| [measurement_tools.py](../../measurement_tools.py) | 계산 함수. Streamlit, Firebase, UI, 저장소를 import하지 않는다 |
| [dicom_input.py](../../dicom_input.py) | `DicomImport.pixel_geometry` 추가(B09). 끝에 기본값 `None`인 필드로 붙였고 기존 인수와 `provenance()`는 그대로다 |
| [test_measurement_tools.py](../../tests/test_measurement_tools.py) | 측정·보정 시험 30개 |
| [experiments/measurement_examples.py](../../experiments/measurement_examples.py) | A와 C용 고정 예시 생성기 |
| [docs/handoff/b-measurement-examples.json](../handoff/b-measurement-examples.json) | 고정 예시(B13). `tests/test_measurement_examples.py`가 코드와 일치하는지 검사한다 |

| 함수 | 사용자 | 설명 |
|---|---|---|
| `measure_annotation(source_ref, geometry, calibration=None)` | A, C | measurement 사전을 반환한다. 잘못된 입력은 `MeasurementInputError` |
| `calibration_from_metadata(source_ref, metadata)` | A, C | B가 원본에서 읽은 `pixel_geometry`(또는 `None`)로 보정 사전을 만든다 |
| `calibration_matches(source_ref, calibration, metadata)` | C | 제출된 보정이 신뢰된 원본에서 B가 다시 만든 값과 같은지 판정한다. 합성 보정은 실제 원본에서 거짓 |
| `measurement_matches(source_ref, geometry, calibration, measurement)` | C | B로 다시 계산해 비교한다. 수치는 절대·상대 허용오차 1e-9 |
| `synthetic_calibration(source_ref, row_mm, column_mm)` | 시험 | `synthetic_fixture` 근거의 verified 보정. 실제 원본의 근거로는 쓰지 않는다 |

**오류 코드**는 `MeasurementInputError.code`에 들어가고, 계약의 세 가지만 쓴다.

| code | 경우 |
|---|---|
| `invalid_geometry` | 좌표·형식 오류: 같은 두 점, 소수·논리형·NaN·무한대 좌표, 범위 밖, 빈 사각형·역전 경계, 선에 bounds 포함, 보기 상태 같은 추가 키 |
| `source_mismatch` | 원본 참조 형식 오류, 해시·크기·좌표계 불일치, 다른 원본의 보정, 위조되거나 자기모순인 보정(예: 근거 없는 verified, 0·음수·비유한 간격) |
| `unsupported_frame` | `frame_index`가 0이 아님, 메타데이터의 프레임 수가 1이 아님 |

메시지에는 환자 정보를 넣지 않는다.

## 2. 계산식

점 $(x_1,y_1)$, $(x_2,y_2)$는 원본 픽셀 중심의 정수 인덱스이고, 사각형 $(l,t,r,b)$는 오른쪽과 아래 끝을 제외한다. 행(세로) 간격은 $s_r$, 열(가로) 간격은 $s_c$이며 단위는 mm다.

$$
d_{\mathrm{px}}=\sqrt{\Delta x^2+\Delta y^2},\qquad A_{\mathrm{px}^2}=(r-l)(b-t)
$$

$$
d_{\mathrm{mm}}=\sqrt{(\Delta x\,s_c)^2+(\Delta y\,s_r)^2},\qquad A_{\mathrm{mm}^2}=A_{\mathrm{px}^2}\,s_c\,s_r
$$

- **축 순서 주의:** DICOM `PixelSpacing`의 첫 값은 행 간격 $s_r$(세로), 둘째 값은 열 간격 $s_c$(가로)다. 가로 차이 $\Delta x$에는 둘째 값을 곱한다. 시험에서 행 0.5, 열 0.8일 때 가로 10px은 8mm, 세로 10px은 5mm인지 확인한다.
- 픽셀 길이는 `float`, 픽셀 면적은 `int`다.
- 실제 값을 계산할 수 없으면 `physical_value`와 `physical_unit`이 모두 `null`이다. 0이나 빈 문자열로 대신하지 않는다.
- 사각형은 기존 `roi.validate_roi`로 검사한다(B05). 밝기 통계(`roi.compare_roi`)와는 별개의 계산이다.

## 3. 실제 단위 지원 조건 (B10)

**verified는 아래 표의 첫 행 조건을 모두 만족할 때만 준다.** 태그가 있다는 이유만으로 verified를 주지 않는다.

| 원본 | 조건 | status | reason | 이유 |
|---|---|---|---|---|
| DICOM CT·MR Image Storage | 단일 프레임, 메타데이터의 행·열 = 원본 참조의 height·width, 해시 일치, `PixelSpacing` 2개 값이 모두 유한한 양수 | `verified` | `dicom_image_plane_pixel_spacing` | Image Plane 모듈(PS3.3 C.7.6.2)의 `PixelSpacing`은 환자 영상 평면의 행·열 간격이다. B의 표시 영상은 원본 행·열 격자를 그대로 쓴다(리샘플링 없음) |
| DICOM CT·MR | `PixelSpacing` 없음 | `unverified` | `pixel_spacing_absent` | 근거 없음 |
| DICOM CT·MR | `PixelSpacing`이 0, 음수, 1개나 3개 값, NaN·무한대, 숫자가 아님 | `unverified` | `pixel_spacing_invalid` | 표준의 단일 행·열 0 간격 예외는 구현하지 않음 |
| DICOM CR·DX | `PixelSpacing`이나 `ImagerPixelSpacing`이 있어도 | `unverified` | `projection_radiograph_spacing_not_verified` | 투영 촬영은 검출기 기준 간격이거나 추정값이고, 환자 위치의 확대율을 이 단계에서 확인하지 않는다 |
| DICOM Secondary Capture, 그 밖의 SOP Class | 항상 | `unsupported` | `sop_class_without_physical_geometry` | 영상 평면 정보가 없음 |
| PNG, JPEG | 항상 | `unsupported` | `raster_has_no_physical_geometry` | DPI나 화면 크기를 mm 근거로 쓰지 않는다 |
| 메타데이터 없음 | DICOM 참조인데 `metadata=None` | `unverified` | `no_calibration_metadata` | |
| 보정 없음 | `calibration=None`으로 측정 | `unverified` | `no_calibration` | |

- **보정 사전의 필드:** `status`, `reason`, `row_spacing_mm`, `column_spacing_mm`, `source_id`, `evidence: {kind, attributes}`, `method_version: "calibration_v1"`
  - verified DICOM의 근거는 `evidence.kind = "dicom_supported_geometry"`이다.
  - `attributes`에는 SOP Class, Modality, 행·열, `PixelSpacing` 원문 문자열을 보존한다.
- **실제 영상 증빙:** 실제 영상에서 mm 값이 맞다는 것은 아직 증빙하지 않았다(#38 B26). 위 표는 표준의 의미와 합성 자료로 확인한 조건이다.
- **2D 한계:** 측정값은 영상 평면 위의 2D 길이와 면적이다. 신체의 3D 거리나 부피로 설명하지 않는다.

### 다중 프레임 측정 (#49 B-D02)

- `measure_annotation(…, frame_count=N)`과 `measurement_matches(…, frame_count=N)`은 `0 ≤ frame_index < N`인 프레임을 측정한다.
  - N은 B가 읽은 `DicomImport.frame_count`다.
  - `frame_count`를 넘기지 않으면 2차와 같이 0번 프레임만 받는다.
  - 범위 밖은 `unsupported_frame`이다.
- `calibration_from_metadata`는 프레임 범위를 호출자 값이 아니라 B의 `pixel_geometry.frame_count`로만 판단한다.
  - 메타데이터를 읽은 프레임(`frame_index`)이 원본 참조의 프레임과 다르면 `source_mismatch`다.
- 다중 프레임 CT·MR·CR·DX는 `unverified`/`multiframe_spacing_not_verified`이고, 실제 값은 null이다.
  - 고전적인 CT·MR 정의는 영상 평면 하나를 기술하므로, 프레임별 간격을 확인하지 않은 채 mm를 주지 않는다.
  - 픽셀 측정은 그대로 제공한다.

## 3-1. 실제 DICOM 증빙, 적용 한계와 처리 시간 (#49 B-T03)

### 실제 비식별 DICOM

**사용한 자료**
- pydicom 3.0.1에 들어 있는 실제 영상 3개를 썼다(`pydicom.data.get_testdata_file`).
- 파일은 저장소에 넣지 않고 결과 숫자와 원본 SHA-256만 [results/real_dicom_evidence.json](results/real_dicom_evidence.json)에 남겼다.
- B 리더가 요구하는 `IssuerOfPatientID`가 원본에 없어서, **메모리 안의 사본에만** `PYDICOM-TESTDATA`를 넣었다. 픽셀과 기하 태그는 그대로다.
- 측정선: 가운데 행의 첫 열 중심부터 마지막 열 중심까지
- 태그 기준 기대값: (열 수 − 1) × 열 간격
- 생성기: `experiments/real_dicom_evidence.py`

| 파일 | 영상 | PixelSpacing (mm) | 화면 폭 = 열 × 간격 | 독립 기준 | 판정 | 측정선 |
|---|---|---|---|---|---|---|
| `CT_small.dcm` | CT 128×128 | 0.661468 | 84.67 mm | ReconstructionDiameter **338.67 mm** (비율 **4.00**) | **unverified** (`pixel_spacing_inconsistent_with_reconstruction_diameter`) | mm 없음 (픽셀 127) |
| `MR2_J2KR.dcm` | MR 1024×1024, JPEG 2000 무손실 | 0.195313 | 200.0005 mm | 없음 | verified | 199.805199 mm = 1023 × 0.195313 |
| `MR_small.dcm` | MR 64×64 | 0.3125 | 20.0 mm | 없음 | verified | 19.6875 mm = 63 × 0.3125 |

**실제 자료에서 찾은 문제와 조치**
- `CT_small.dcm`은 512×512 원본을 128×128로 줄이면서 PixelSpacing을 고치지 않은 파일이다. 간격 태그를 그대로 믿으면 길이가 **4배 작게** 나온다.
- 그래서 CT 판정에 교차 확인을 추가했다.
  - `ReconstructionDiameter`가 있으면 max(열 × 열 간격, 행 × 행 간격)이 그 값과 1% 안에서 맞아야 verified다.
  - 맞지 않으면 `unverified`(`pixel_spacing_inconsistent_with_reconstruction_diameter`)로 두고 mm를 주지 않는다.
  - 값이 맞으면 근거(`evidence.attributes.reconstruction_diameter_mm`)에 기록한다.
  - `ReconstructionDiameter`가 없는 파일은 2차 규칙 그대로다.
- `pixel_geometry`에 `reconstruction_diameter_mm`(없으면 null)를 추가했다.

**적용 한계**
- **MR에는 독립 기준이 없다.** MR의 verified는 "태그가 형식상 올바르다"는 뜻이지 "실제 길이가 맞다"는 증명이 아니다.
  - `MR_small.dcm`의 화면 폭 20 mm는 머리 MR로는 비현실적으로 작다. CT_small처럼 축소된 파일로 의심되지만 태그만으로는 잡을 수 없다.
  - `MR2_J2KR.dcm`의 200 mm는 머리 MR 시야로 그럴듯하지만, 마찬가지로 독립 증명은 아니다.
- 실제 길이가 알려진 **실물 팬텀 영상**으로 확인한 결과가 아니다. 임상 측정 정확도를 보증하지 않는다.
- 다중 프레임, CR·DX, Secondary Capture, PNG/JPEG는 이전과 같이 mm를 주지 않는다.
- fastMRI 실제 무릎 MRI는 File Meta 필수 태그(`MediaStorageSOPClassUID`)가 없어 B 리더가 거절한다. 이용 계약 때문에 이 증빙에는 쓰지 않았다.

### 처리 시간과 메모리 (설계서 16.4)

- **조건:** [results/performance.json](results/performance.json), 생성기 `experiments/performance_benchmark.py`
  - 환경: Windows AMD64, Python 3.12.14, 8 CPU, NumPy 2.2.6, pydicom 3.0.1
  - 자료: 합성 12비트 CT(밝은 원판)
  - 측정: 5회 실행의 중앙값, 최대 메모리는 별도 실행에서 tracemalloc으로 잰다
- **주의:** 장비마다 값이 다르다. 시험은 시간 값을 검사하지 않고, 측정 항목이 모두 실행되는지만 확인한다.

| 자료 | 파일 MiB | 작업 | 중앙값 ms | 최대 MiB |
|---|---|---|---|---|
| CT 256×256 | 0.13 | `read_dicom` | 4.55 | 3.4 |
| CT 512×512 | 0.5 | `read_dicom` | 12.3 | 13.5 |
| CT 1024×1024 | 2.0 | `read_dicom` | 50.72 | 54.0 |
| CT 2048×2048 | 8.0 | `read_dicom` | 212.56 | 216.0 |
| CT 2048×2048 | 8.0 | `apply_auto_window` | 246.18 | 192.0 |
| CT 2048×2048 | 8.0 | `line_profile` 대각선 | 2.08 | 0.4 |
| CT 2048×2048 | 8.0 | `compare_roi` 전체 | 99.23 | 64.1 |
| CT 2048×2048 | 8.0 | `anonymize_dicom` | 425.2 | 240.1 |
| CT 512×512 JPEG-LS | 0.02 | `read_dicom` | 17.92 | 12.5 |
| CT 512×512 JPEG 2000 무손실 | 0.02 | `read_dicom` | 18.41 | 12.5 |
| CT 512×512 × 30프레임 | 15.0 | `read_dicom_frame` 마지막 프레임 | 35.38 | 27.5 |
| 볼륨 64 × 256×256 | — | `build_volume` | 18.18 | 36.0 |
| 볼륨 64 × 256×256 | — | `oblique_slice` 256×256 | 12.7 | 15.4 |
| 볼륨 64 × 256×256 | — | `surface_points` | 39.1 | 22.5 |

전체 항목(측정, 직교 단면 포함)은 JSON에 있다.

**해석**
- 단일 파일 처리 시간과 메모리는 픽셀 수에 거의 비례한다.
  - 20 MB 상한 안의 가장 큰 단일 프레임(2048×2048 16비트, 8 MiB)도 읽기 0.2초, 최대 약 216 MiB다.
  - 메모리가 파일 크기의 약 27배인 이유: 저장 픽셀, float64 Modality 값, 표시 RGB를 함께 만든다.
- 다중 프레임은 요청한 프레임만 해석하므로, 15 MiB·30프레임 파일에서 한 프레임 읽기가 27.5 MiB에 그친다.
- **측정하면서 고친 것:** 선 Profile이 영상 전체를 float로 바꾸고 있었다. 선 위 픽셀만 변환하도록 바꿔 2048×2048에서 **30 ms / 64 MiB → 2 ms / 0.4 MiB**로 줄였고, 결과 값은 같다.
- **남은 개선점:** 비식별 반출은 결과 확인을 위해 원본과 결과를 모두 다시 읽어서 읽기의 약 2배 시간이 든다. 큰 파일의 메모리를 더 줄이려면 표시 영상을 필요할 때 만드는 방식이 필요하다.

## 4. A와 C에 넘기는 내용

- **A**
  - 마우스 좌표를 원본 픽셀로 역변환하고 드래그 방향을 정규화한 뒤 `geometry`를 만든다(공통 계약 6.2).
  - 보정은 `calibration_from_metadata(source_ref, imported.pixel_geometry)`로만 만든다. 체크박스나 사용자 입력으로 verified를 만들 수 없다.
  - `physical_value`가 null이면 픽셀 값만 표시하고 `calibration_reason`을 안내한다.
- **C**
  - 저장할 때 신뢰된 원본을 B로 다시 읽는다.
  - `calibration_matches`로 보정을, `measurement_matches`로 측정값을 재검증한다.
  - 원본 참조가 인증 사용자의 것인지는 B가 판정하지 않으며 C가 확인한다.
- 정상 값, 실제 값 null, 각 오류 코드의 예시는 [b-measurement-examples.json](../handoff/b-measurement-examples.json)에 있다.

## 5. 검증

- `uv run --locked python -m unittest tests.test_measurement_tools tests.test_measurement_examples tests.test_processing_compat -v`: **45개 통과**(측정 30, 예시 2, P03 13)
- 전체 `uv run --locked python -m unittest discover`(Windows, Python 3.12.14): **399개 통과, 건너뜀 0개**
- **아직 하지 않은 것** (#38 B24~B26)
  - A의 실제 마우스 좌표와의 연결
  - C 저장 후 재열기
  - 실제 DICOM 영상의 mm 값 증빙
