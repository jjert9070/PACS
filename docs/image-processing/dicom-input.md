# DICOM 입력과 영상 처리 연결 (Issue #23, 담당 B)

최초 구현은 `feature/B-dicom-input`(`develop` `d55b347`에서 시작)이며, 아래 압축 지원 표는 `intergrationABC`의 2026-11-21 확장 기준이다. 단독 B 브랜치에 이 확장을 반영했다는 뜻은 아니다. 이 문서에 적은 범위만 확인했으며 **DICOM 전체 지원을 뜻하지 않는다.** 근거로 삼은 문서는 통합 설계서 8.5(영상 종류별 조건), 9.2(등록과 해시), 10.2(DICOMInstance), 13.3(DICOM 지원 범위)과 C의 `docs/patient-study-contract.md`, `docs/patient-storage-handoff.md`다.

## 1. 지원 범위와 샘플

### 이번 단계 지원 범위

| 항목 | 지원 | 그 밖의 경우 |
|---|---|---|
| 파일 | DICOM Part 10. 128바이트 머리말 뒤 `DICM` 표지와 File Meta, 20 MB 이하 | 표지·구조 없음 → 손상(`corrupt`) |
| 전송 구문 | Implicit/Explicit VR Little Endian, JPEG 2000 Lossless, JPEG 2000, RLE Lossless, **JPEG Baseline(Process 1, 8비트), JPEG-LS Lossless, JPEG-LS Near-Lossless** (#49 B-D03) | JPEG Extended·Lossless(Process 14), MPEG 등 목록 밖 전송 구문은 미지원 |
| SOP Class | CT, MR, CR, DX(For Presentation), Secondary Capture **영상** | 표시 상태(PR) 등 비영상과 그 밖의 SOP Class → 미지원 |
| 프레임 | `read_dicom`은 단일 프레임. `read_dicom_frame`은 다중 프레임에서 한 프레임 (#49 B-D01) | 1,000프레임 초과, 범위 밖 프레임 → 미지원 |
| 픽셀 (흑백) | 채널 1개, MONOCHROME1/2, 할당 8 또는 16비트, 부호 있음·없음 | 32비트, 부동소수 → 미지원 |
| 픽셀 (컬러, #49 B-D03) | 채널 3개, RGB·YBR_FULL(비압축·압축)·YBR_FULL_422(압축 JPEG만), 8비트 부호 없음, PlanarConfiguration 0/1, Rescale 없음 | 16비트 컬러, PALETTE COLOR, 비압축 YBR_FULL_422, Rescale 있는 컬러 → 미지원 |
| 크기 | 1픽셀 이상, 2,000만 픽셀 이하 (PNG/JPEG와 같은 한도) | 미지원 |

### 샘플: 직접 만든 합성 DICOM (환자정보 없음)

공개 데이터 대신 [`experiments/dicom_samples.py`](../../experiments/dicom_samples.py)로 픽셀과 식별자를 모두 직접 생성했다. **실제 환자 자료가 없어서 외부 사용 허락이 필요 없다.** 다시 실행하면 같은 바이트가 나오고, 테스트가 [`samples/dicom/manifest.json`](../../samples/dicom/manifest.json)의 SHA-256과 대조한다. 실행 명령은 `uv run --locked python experiments/dicom_samples.py`다.

| 파일 | 기대 결과 | 내용 |
|---|---|---|
| `ct_phantom.dcm` | 지원 | CT 256×256, 12비트, Rescale −1024(HU), Window 40/400. 공기·물·뼈·지방 원형 팬텀 |
| `mr_phantom.dcm` | 지원 | MR 160행×192열(직사각형), 12비트, Window 없음(최소–최대), Implicit VR |
| `cr_monochrome1.dcm` | 지원 | CR 96×128, 8비트 MONOCHROME1(반전 표시). 이름은 같고 환자 ID가 다른 사례 |
| `unsupported_jpeg_baseline.dcm` | 미지원 | JPEG Baseline 전송 구문 |
| `unsupported_multiframe.dcm` | 미지원 | 3프레임 |
| `unsupported_rgb.dcm` | 미지원 | Secondary Capture RGB |
| `missing_issuer.dcm` | 필수 정보 누락 | `IssuerOfPatientID` 없음 |
| `truncated.dcm` | 손상 | CT 샘플의 앞 60%만 남김 |

공통 식별 정보는 발급 주체 `PACS-EDU-SYNTH`, 환자 `SYN-0001`(CT·MR, 검사 2건)과 `SYN-0002`(CR)다. 두 환자는 이름이 `Synthetic^Phantom`으로 같다. UID는 라벨의 해시로 만든 `2.25.…` 형식이다. A·B·C 공통 샘플 후보로 제안한다.

### 라이브러리와 실행 환경

- `pydicom==3.0.1`을 사용한다. JPEG 2000에는 `pylibjpeg==2.1.0`과 `pylibjpeg-openjpeg==2.6.0`을 사용하고 RLE는 pydicom의 디코더를 사용한다. `uv sync --locked`로 잠금 파일의 의존성을 설치한다.
- 확인한 환경은 Windows, Python 3.12.14, NumPy 2.2.6, Pillow 12.3.0, Streamlit 1.55.0이다.

## 2. DICOM 입력 (`dicom_input.py`)

| 함수 | 결과 |
|---|---|
| `read_dicom(name, data)` | `DicomImport`. 식별자, 픽셀 정보, 원본 저장값(원래 자료형, 읽기 전용), 표시 영상과 변환 기록 |
| `load_dicom_source(name, data)` | 뷰어용 `ViewerSource`(`file_format="DICOM"`, RGB 표시 영상, 원본 바이트 그대로) |
| `storage_metadata(data)` | C의 `register_dicom_original`에 넘길 **Decoder**. C의 `DicomMetadata`를 반환 |
| `DicomImport.provenance()` | 전송 구문, 픽셀 형식과 표시 변환을 담은 JSON 기록. 환자 식별자는 넣지 않는다 |

### 검사 순서와 오류 구분

1. 크기, `DICM` 표지, File Meta를 확인한다.
2. 전송 구문, SOP Class와 SOP Instance UID(File Meta와 데이터셋의 값이 같은지 포함)를 확인한다.
3. UID 형식(PS3.5 9.1, 64자 이하)과 UID끼리 서로 다른지 확인한다.
4. `PatientID`, `IssuerOfPatientID`를 확인한다.
5. 프레임 수, 채널, Photometric, 비트 수, 크기를 확인한다.
6. 비압축은 픽셀 데이터 길이를 확인한다. 압축은 실제 프레임 수를 확인하고, JPEG 2000은 코덱 헤더의 크기와 채널, 정밀도 및 부호가 DICOM과 맞는지 픽셀 할당 전에 확인한다. 지정한 디코더로 해석한 배열의 크기도 검증한다.

| 오류 클래스 | `code` | 예 |
|---|---|---|
| `DicomCorruptError` | `corrupt` | DICOM이 아님, 잘린 파일, 픽셀 길이 부족 |
| `DicomMissingTagError` | `missing_tag` | `PatientID`, `IssuerOfPatientID`, `StudyInstanceUID`, `Rows`, `PixelData` 없음 |
| `DicomInvalidValueError` | `invalid_value` | UID 형식 오류, 검사와 시리즈 UID가 같음, `RescaleSlope` 0 |
| `DicomUnsupportedError` | `unsupported` | 지원 목록 밖 전송 구문, 압축 디코더 미설치, 다중 프레임, 컬러, 비영상 SOP Class, 20 MB 초과 |

모든 오류는 뷰어의 `ViewerInputError`를 상속한다. 그래서 A의 기존 입력 오류 경로가 **영상 대신 오류 안내**를 보여준다. 동시에 `ValueError`이기도 하므로 C의 해석 실패 처리와도 맞는다. 오류 문구에는 환자 ID나 이름을 넣지 않는다. 확장자나 `DICM` 표지만 보고 정상이라고 판단하지 않는다.

### 원본 보존

- 원본 바이트를 수정하지 않는다. 읽기 전후의 SHA-256을 비교하고, 이 해시를 `source_id`로 쓴다.
- C가 쓰는 원본 키 `<sha256>.dcm`과 같은 해시다.
- 원본 저장값은 원래 자료형(예: `uint16`)으로 보관하고 읽기 전용으로 둔다.

압축 해제한 파일로 원본을 교체하지 않는다. 무손실 압축은 합성 자료의 픽셀 일치를 확인했지만 JPEG 2000 `.91`은 손실 압축을 포함하므로 압축 전 픽셀과의 완전 일치를 보장하지 않는다. `tests/test_dicom_compression.py`의 9개 시험은 합성 자료만 사용한다. 압축 지원 후 ABC 전체는 345개 통과했으며 인증과 Firestore는 모의다. 실제 코덱의 모든 입력이나 임상 적합성을 증명한 결과가 아니다.

### 다중 프레임 읽기 (#49 B-D01, B-D05)

`read_dicom_frame(name, data, frame_index=0)`은 단일·다중 프레임 DICOM에서 **요청한 프레임 하나만** 해석해 `DicomImport`를 반환한다.

| 항목 | 동작 |
|---|---|
| 기존 계약 | `read_dicom`과 C용 `storage_metadata`는 지금처럼 단일 프레임만 받는다. 단일 프레임에서 `read_dicom_frame(…, 0)`은 `read_dicom`과 같은 결과이고, `provenance()`와 `pixel_geometry` 모양도 같다 |
| 프레임 인덱스 | `0 ≤ frame_index < NumberOfFrames`인 정수(NumPy 정수 포함). 범위 밖은 `unsupported`, 논리형·소수·문자열은 `invalid_value` |
| 해석 범위 | 비압축은 해당 프레임의 바이트만 읽는다. 압축(JPEG 2000, RLE)은 캡슐화된 프레임 수가 `NumberOfFrames`와 같은지 먼저 확인하고 해당 프레임만 디코딩한다 |
| 메모리 보호 | `NumberOfFrames`는 1~1,000개, 전체 픽셀(행×열×프레임)은 2억 개 이하. 해석 **전에** 거절하고, 비압축 픽셀 바이트가 전체 프레임보다 짧으면 `corrupt` |
| 원본 참조 | `source_id`와 `original_bytes`는 파일 전체 기준이다. 한 프레임의 해시로 바꾸지 않는다 |
| 기록 | 다중 프레임 결과의 `provenance()`와 `pixel_geometry`에는 `frame_index`가 추가된다. 단일 프레임에는 추가하지 않는다 |

### JPEG Baseline, JPEG-LS와 컬러 (#49 B-D03)

**디코더**

| 전송 구문 | 디코더 |
|---|---|
| JPEG Baseline | 이미 쓰던 Pillow |
| JPEG-LS | 새로 추가한 `pyjpegls==1.5.1` (MIT, `uv sync --locked`로 설치) |

- 두 형식 모두 해석 **전에** JPEG 프레임 헤더(SOF0/SOF1/SOF55)의 행·열·채널·정밀도를 DICOM 값과 대조한다.
  - 맞지 않으면 `invalid_value`, 헤더가 없거나 잘렸으면 `corrupt`
  - 디코더가 설치되지 않았으면 `unsupported`
- JPEG Baseline은 8비트 전용이다. 8비트가 아닌 선언은 전송 구문 UID를 밝혀 `unsupported`로 거절한다(기존 샘플 `unsupported_jpeg_baseline.dcm`).

**컬러**
- 저장값을 그대로(raw) 해석한 뒤 YBR_FULL·YBR_FULL_422를 **한 번만** RGB로 바꿔 표시한다. 저장 픽셀(`stored_pixels`)은 `(행, 열, 3)`의 원래 값이다.
- VOI 윈도우와 Rescale은 컬러에 적용하지 않는다.
  - `display_mapping`의 `method`는 `color_direct`
  - `dicom_window.py`의 윈도우 함수는 컬러를 `unsupported`로 거절한다
- 측정 보정은 Secondary Capture 규칙에 따라 `unsupported`다(픽셀 측정만 제공).
- 기존 샘플 `unsupported_rgb.dcm`(8비트 RGB SC)은 이제 **지원**한다.
  - 다른 사람이 참조할 수 있어서 파일 이름은 그대로 두었다.
  - `manifest.json`의 기대값만 `supported`로 바꿨고, 파일 바이트는 같다.

**손실 압축 기록**: 압축 파일이거나 `LossyImageCompression` 태그가 있으면 `provenance()["compression"]`에 다음 값을 남긴다.

| 필드 | 뜻 |
|---|---|
| `transfer_syntax` | 전송 구문 이름 |
| `lossy` | 아래 둘 중 하나라도 해당하면 참 |
| `lossy_transfer_syntax` | 손실 가능한 전송 구문인가 |
| `lossy_image_compression` | 파일의 `LossyImageCompression` 태그 값 |

- 손실로 기록하는 전송 구문: JPEG Baseline, JPEG-LS Near-Lossless, JPEG 2000(.91, 무손실일 수도 있지만 보수적으로 손실 가능)
- 무손실로 기록하는 전송 구문: JPEG 2000 Lossless, RLE, JPEG-LS Lossless
- 비압축이고 태그도 없는 파일에는 `compression` 키를 넣지 않는다. 2차 기록 모양과 C의 응답 예시가 그대로 유지된다.

### 윈도우 프리셋, 수동 윈도우와 자동 맞춤 (#49 B-D04, B-D07)

[dicom_window.py](../../dicom_window.py)는 `DicomImport`의 저장 픽셀로 표시용 RGB를 다시 계산한 **새** `DicomImport`를 반환한다.
- 변환은 리더와 같은 VOI LUT LINEAR(`display_values`, 버전 1.1.1)다.
- 원본 바이트, 저장 픽셀, `source_id`, 원래 기록은 바꾸지 않는다.

| 함수 | 동작 | `provenance()["display_mapping"]` |
|---|---|---|
| `apply_dicom_window(imported, center, width, inverted=None)` | 수동 윈도우. center와 width는 유한한 실수, width ≥ 1. 논리형·문자열·NaN·무한대·0·음수 width는 `invalid_value` | `method="manual_window"` |
| `apply_window_preset(imported, preset, inverted=None)` | 이름 있는 CT 프리셋(HU 기준). CT Image Storage만 받고, 그 외는 `unsupported` | `method="preset_window"`, `preset` 이름 추가 |
| `auto_window_values(imported, percentiles=(1, 99))` | Modality 값 분포의 하한·상한 백분위를 윈도우 경계로 쓴다. center = 두 값의 중간, width = max(상한−하한, 1) | — |
| `apply_auto_window(imported, percentiles=(1, 99), inverted=None)` | 위 값으로 표시. 같은 입력이면 항상 같은 결과 | `method="auto_window"`, `auto_percentiles` 추가 |
| `reset_window(imported)` | 같은 원본과 프레임을 다시 읽어 파일 자체의 윈도우로 되돌린다 | 파일 윈도우 기록 |

- `inverted=None`이면 리더 규칙을 따른다(MONOCHROME1은 반전). True·False로 바꿀 수 있다.
- 다중 프레임에서 읽은 결과에 적용해도 `frame_index`가 유지된다.

| 프리셋 | 이름 | center / width (HU) |
|---|---|---|
| `brain` | 뇌 | 40 / 80 |
| `soft_tissue` | 연부조직 | 40 / 400 |
| `mediastinum` | 종격동 | 50 / 350 |
| `abdomen` | 복부 | 60 / 400 |
| `lung` | 폐 | −600 / 1500 |
| `bone` | 뼈 | 400 / 1800 |

- **프리셋 값:** 교육용 기본값이며 임상 프로토콜이 아니다.
- **기록 모양:** 파일 윈도우와 수동 윈도우의 `display_mapping`은 2차와 같은 키 5개다. 프리셋과 자동 맞춤일 때만 키가 하나 추가된다.
- **Lean 대응:** `tests/test_dicom_window.py`가 Python 결과를 `verification/lean/BRules.lean`의 정의와 대조한다.
  - width 허용(`acceptWidth`: 1 이상만): −3~3의 정수 폭
  - 폭 1의 흑백 규칙(`unitWindow`): 정수 Modality 값
  - Lean 파일은 바꾸지 않았다.
- **아직 하지 않은 것:** 각도 측정(B-D07의 선택 항목)은 추가하지 않았다.

**A와 C에 알릴 점:** C의 review 저장은 현재 저장 원본을 다시 읽은 **파일 윈도우**의 `display_mapping`과 요청값이 같아야 통과한다. 사용자가 바꾼 윈도우로 처리하거나 ROI를 저장하려면 C가 이 기록(`manual_window`, `preset_window`, `auto_window`)을 B 함수로 다시 계산해 검증하도록 연결해야 한다.

## 3. 표시와 처리 연결

### 표시 변환 (명시적으로 기록하는 변환)

뷰어와 B 알고리즘은 8비트 RGB를 받는다. DICOM 저장값을 그대로 넘기지 않고, **표시용 영상을 따로 만든다.**

1. Modality 값 = 저장값 × `RescaleSlope` + `RescaleIntercept`
2. `WindowCenter`/`WindowWidth`가 있으면 DICOM VOI LUT LINEAR(PS3.3 C.11.2.1.2.1)를 적용한다. 값이 여러 개면 첫 쌍을 쓴다. 두 값이 모두 없을 때만 최소–최대 변환을 사용한다. 한 값만 있거나 폭이 1 미만이면 오류로 거절하며, 폭 1은 0으로 나누지 않는 임계값 변환으로 처리한다. 이때 경계 계산이 위로 반올림됐으면 한 단계 아래의 표현 가능한 값으로 보정해 큰 중심값에서도 경계 픽셀의 흑백이 뒤바뀌지 않게 한다. VOILUTFunction은 LINEAR만 지원하고 SIGMOID 등은 미지원 오류로 거절한다.
3. MONOCHROME1이면 변환 뒤에 반전한다.
4. 0~255로 반올림(`np.rint`)한 회색 값을 RGB 세 채널에 복제한다.

변환 방식, center, width, 반전 여부와 변환 버전(`1.1.1`)은 `DicomImport.display`와 `provenance()`에 기록된다. 그래서 **B 알고리즘과 ROI 통계는 이 표시값을 기준으로 계산된다.** CT HU나 원본 저장값이 아니다. ROI 통계 화면에도 DICOM일 때 이 점을 함께 안내한다(`roi_ui.py`). 지원 범위 밖의 픽셀 형식은 변환하지 않고 거절한다.

원본과 픽셀 검사는 표시 영상 생성과 분리했다. C의 `storage_metadata`는 같은 지원 조건과 원본 재검사를 유지하면서 RGB 표시 영상을 만들지 않는다. Rescale 결과가 유한하지 않으면 거절한다. StudyDate는 실제 달력의 날짜만 반환하며 잘못된 날짜는 빈 문자열로 구분한다.

### 처리 결과와 ROI의 원본 참조

DICOM 표시 영상에 가우시안·감마·임계값과 ROI를 적용했을 때 다음을 확인했다.

- 적용 기록의 `source_id`와 ROI 통계의 `source_id`가 DICOM 원본 바이트의 SHA-256과 같다.
- 결과 크기가 원본과 같다.

## 4. A와 C에 넘길 연결

### A (#24) — 뷰어 입력 분기 필요

현재 `viewer.load_image`는 PNG/JPEG만 받는다. 저장 원본도 이 함수로 다시 읽기 때문에, DICOM을 표시하려면 A의 `viewer.py`에 아래 분기가 필요하다. B는 A 담당 파일을 수정하지 않았다.

```python
from dicom_input import load_dicom_source
if Path(name).suffix.lower() == ".dcm":
    return load_dicom_source(name, data)   # 오류는 ViewerInputError로 전달됨
```

파일 업로더의 `type`에 `"dcm"`을 추가하는 것도 A가 결정할 부분이다. 영상 정보 영역에는 `file_format`이 `"DICOM"`으로 표시된다. 검사 날짜, 영상 종류, 표시 변환을 화면에 보여줄지도 A와 정한다.

### C (#25) — Decoder 계약 충족

`storage_metadata`가 C의 `Decoder = Callable[[bytes], DicomMetadata]` 계약을 따른다. 매핑은 다음과 같다.

| DicomMetadata | DICOM 태그 |
|---|---|
| `patient.issuer` / `patient.patient_id` | `IssuerOfPatientID` / `PatientID` (이름은 쓰지 않음) |
| `study_uid` | `StudyInstanceUID` |
| `series_uid` | `SeriesInstanceUID` |
| `sop_uid` | `SOPInstanceUID` |
| `sop_class_uid` | `SOPClassUID` |
| `frame_count` | `NumberOfFrames` (없으면 1). 현재 단일 프레임 영상만 통과 |
| `modality` / `body_region` | `Modality` / `BodyPartExamined` (없으면 빈 값) |

호출 방법과 실제 반환 예시는 다음과 같다(`ct_phantom.dcm`).

```python
from dicom_input import storage_metadata
from dicom_registration import register_dicom_original

instance = register_dicom_original(project_id, session, root, selected_study, series_uid,
                                   original_bytes, storage_metadata)   # Decoder 인자로 전달
storage_metadata(original_bytes)
# DicomMetadata(
#     patient=PatientIdentity(issuer="PACS-EDU-SYNTH", patient_id="SYN-0001"),
#     study_uid="2.25.149507806656562660610365608692914628253",
#     series_uid="2.25.28058702855470118505491159380278295257",
#     sop_uid="2.25.63530155394486599675048569953311563220",
#     sop_class_uid="1.2.840.10008.5.1.4.1.1.2",   # CT Image Storage
#     frame_count=1, modality="CT", body_region="HEAD")
# 원본 키: ede6e8726f541c3035054c9d4651789569635868e8fc3a4aea00affc890a3cce.dcm
```

미지원, 손상, 필수 정보 누락 입력은 `DicomReadError`를 일으킨다. C의 `_inspect`가 이를 해석 실패로 거절한다.

C 브랜치(`feature/C-patient-study-storage` `8a9518e`) 사본에서 실제 샘플로 `register_dicom_original`을 실행해 다음을 확인했다(`tests/test_dicom_c_handoff.py`, Firestore는 C 테스트와 같은 모의 구현).

- 원본 키의 해시가 B의 `source_id`와 같다.
- 같은 파일을 다시 등록하면 기존 원본을 재사용한다.
- 미지원·손상 파일 5종은 원본을 저장하지 않는다.
- 다른 환자를 선택하면 충돌로 차단된다.

이 테스트는 C 모듈이 없는 브랜치에서는 자동으로 건너뛴다.

## 4-1. 등록, 재시도와 다시 열기 흐름 (`dicom_storage_flow.py`)

팀장님 #23 코멘트의 C 원본 등록 연결, 일부 실패 처리, 재시도와 다시 열기 항목을 B 쪽에서 구현했다. C의 함수는 실행할 때 불러오므로 C 코드가 없는 브랜치에서도 이 파일을 읽어들일 수 있다. C 파일은 수정하지 않았다.

| 함수 | 역할 |
|---|---|
| `register_dicom_file` / `register_dicom_files` | B가 먼저 해석해 거절 사유를 정확히 남긴 뒤, 원본 바이트 그대로 C의 `register_dicom_original`(Decoder=`storage_metadata`)을 호출한다. 여러 파일은 입력 순서대로 파일별 결과를 반환한다 |
| `summarize` | 상태별 개수. `completed`에는 등록과 재사용만 센다 |
| `list_pending` / `retry_pending` | C의 `list_pending_dicom`, `retry_dicom_registration`. 같은 SOP UID와 보관한 원본으로만 재시도한다 |
| `open_dicom_display` | C의 `open_dicom_original`로 관계·해시·재해석을 확인한 뒤 B가 디코딩해 `DicomDisplay`를 반환한다(뷰어용 `ViewerSource`, SOP UID, 객체 프레임 수와 표시 프레임 수) |

파일별 결과(`DicomFileResult`)는 다음 중 하나다.

| `status` | `stage` | 의미 |
|---|---|---|
| `registered` | `after_save` | 새 원본을 보관하고 연결했다. 결과에 `DicomInstance`와 원본 키가 들어 있다 |
| `reused` | `after_save` | 같은 SOP UID, 같은 내용과 같은 연결이 이미 있어 재사용했다 |
| `rejected` | `before_save` | B 해석 단계에서 거절했다(손상·누락·미지원·20 MB 초과). 저장한 것이 없다 |
| `conflict` | `before_save` | 선택한 환자·검사·시리즈가 파일과 다르거나, 같은 SOP UID에 다른 내용이 들어왔다. 저장하지 않고 기존 자료도 덮어쓰지 않는다 |
| `failed` | `before_save` | 원본을 저장하기 전에 요청이나 저장소가 실패했다(`permission_denied`, `session_expired`, `request_failed`, `local_storage_failure`) |
| `saved_not_linked` | `after_save` | `DicomOriginalSavedError`. 원본은 보관됐지만 연결을 확인하지 못했다. `original_key`를 함께 반환한다. `retry_recorded`가 참이면 "미완료 목록에서 재시도"를, 거짓이면 "같은 파일로 다시 등록"을 안내한다. 등록 완료로 세지 않는다 |

다시 열기가 실패하면 `DicomOpenError.code`로 원인을 구분한다. 원본 누락이나 해시 불일치는 `original_unavailable`, 선택과 연결이 다르면 `link_mismatch`, 등록 기록이 없으면 `not_found`다. 어느 경우에도 정상 영상으로 표시하지 않는다.

## 5. 검증

- 자동 테스트: 이 브랜치에서 `uv run --locked python -m unittest discover -v`를 실행하면 **193개 중 181개 통과, 12개 건너뜀**이다. 건너뛴 12개는 C 모듈이 필요한 시험이다. C 브랜치(`8a9518e`) 사본에 B 파일을 넣어 실행하면 **263개가 모두 통과**한다(C 기존 시험 포함).
  - `tests/test_dicom_input.py` 20개: 해석, 표시, 오류, 뷰어 연결
  - `tests/test_dicom_c_handoff.py` 3개: C Decoder 계약
  - `tests/test_dicom_storage_flow.py` 8개: 등록·재시도·다시 열기
- 등록 흐름 시험(실제 샘플과 C 코드, Firestore는 프로세스 사이에 공유되는 JSON 파일로 모의):
  - 6개 파일을 한 번에 등록할 때 파일별 결과가 입력 순서대로 나온다(등록, 재사용, 선택 불일치, 미지원, 손상, 20 MB 초과).
  - 같은 SOP UID에 다른 내용이 들어오면 보류하고 기존 원본을 보존한다.
  - 연결이 거절되면 `saved_not_linked`를 반환하고 미완료 기록을 남긴다. 거절 중 재시도는 실패하고, 허용 후 재시도하면 성공한다.
  - 재시도 기록 저장에 실패했을 때는 다른 안내 문구가 나온다.
  - 저장 전 실패(권한 거절, 요청 실패, 다른 환자 선택)에서는 아무것도 저장하지 않는다.
  - 다시 열면 픽셀 디코딩이 맞다(물 102, 원본 저장값 일치).
  - 원본 손상, 원본 누락, 다른 환자, 없는 SOP UID는 거절한다.
  - **재시작 시험**: 프로세스 1에서 등록하다 연결이 거절된다. 새 Python 프로세스 2에서 미완료 목록을 조회하고 재시도로 연결을 완료한 뒤, 다시 열어 픽셀을 디코딩한다.
- 확인한 항목: 샘플 재생성 일치와 해시, CT 식별자·저장값·윈도우 값(물 HU 0 → 102), MR 직사각형 방향과 최소–최대, MONOCHROME1 반전, 읽기 전후 바이트와 해시 유지, 오류 4종 분류와 문구의 개인정보 비포함, 뷰어 입력 오류 경로, 세 알고리즘과 ROI의 원본 참조.
- 브라우저: 실제 A 뷰어와 B 처리·ROI에 DICOM 샘플을 넘기는 검증용 페이지(저장소 밖)로 확인했다. A의 `.dcm` 분기 대신 테스트와 같은 방식으로 B 로더를 연결했다.

| 조작 | 결과 | 화면 |
|---|---|---|
| CT, 임계값 100, 전체 ROI | 표시·처리·ROI 정상, 원본/결과 같은 높이 | [CT](dicom-checks/ct-display.jpg) |
| MR, 감마 0.5 | 직사각형 방향 유지, ROI 평균 81.916 → 131.166 | [MR](dicom-checks/mr-display.jpg) |
| CR MONOCHROME1, 감마 0.5 | 반전 표시, ROI 평균 127.5 → 169.570 | [CR](dicom-checks/cr-display.jpg) |
| 다중 프레임, JPEG, 발급 주체 누락, 잘린 파일 | 오류 안내만 표시, 영상과 처리 결과 없음 | [다중 프레임](dicom-checks/unsupported-multiframe.jpg) |

## 6. 미지원 항목과 남은 결정

- 압축 전송 구문, 다중 프레임과 CT 시리즈(여러 슬라이스), 컬러 DICOM, 비영상 객체, 20 MB 초과 파일
- 원본 저장값(HU 등) 기준의 처리와 통계. 현재는 표시값 기준이다. 윈도우를 사용자가 바꾸는 기능도 없다.
- `PixelSpacing`을 사용한 물리 길이, 방향(Image Orientation)과 위치 정보
- `IssuerOfPatientID`가 없는 실제 공개 샘플을 어떻게 다룰지(현재는 필수 정보 누락으로 거절). C의 식별 규칙과 함께 팀 결정이 필요하다.
- 실제 공개 DICOM 샘플(예: TCIA)은 사용 조건을 확인한 뒤 추가할 후보로 남긴다.
- A의 뷰어 분기와 업로드, C의 화면 연결, 실제 Firebase에서의 등록은 각 담당의 연결 작업이다.
