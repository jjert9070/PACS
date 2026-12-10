# 선 Profile, 비식별 반출, MPR과 3D (담당 B, #49 B-4)

브랜치는 `feature/B-multiframe-mpr-anonymize`이다. 세 기능 모두 순수 함수이며 Streamlit, Firebase, UI, 저장소 코드를 import하지 않는다. 화면 연결(A)과 저장(C)은 이 문서의 계약을 따른다. **임상 정확도를 보증하지 않는 교육용 구현이다.**

## 1. 선 Profile (B-D09, `line_profile.py`)

`line_profile(source_ref, geometry, data, *, frame_count=None)`은 선이 지나는 원본 픽셀의 값 배열과 최솟값·최댓값·평균을 반환한다.

- **입력 검증:** 측정과 같은 규칙(`measurement_tools`)을 쓴다. 정수 원본 좌표, 서로 다른 두 점, 범위 안, 프레임 범위를 확인한다.
- **표본 위치:** 긴 축 기준으로 한 칸씩, 양끝을 포함해 max(|Δx|, |Δy|)+1개다. 위치는 정수 연산으로 반올림한다.
  - 반대 방향으로 그은 선은 같은 픽셀을 역순으로 지난다. 표본이 두 픽셀의 정확한 중간에 오는 경우도 포함한다.
  - 시험이 [−4, 4]² 범위의 모든 선(6,561개)을 전수 검사한다.

| 원본 | 값 | `unit` |
|---|---|---|
| 흑백 DICOM | Modality 값(저장값 × Slope + Intercept). 표시 윈도우와 무관하다 | CT이고 Rescale이 있으면 `HU`, 그 밖은 `modality_value` |
| 컬러 DICOM, PNG/JPEG | ROI 통계와 같은 Pillow L 밝기 | `display_L` |

원본 해시, 크기, 프레임이 원본 참조와 다르면 `source_mismatch`, 사각형이나 잘못된 선이면 `invalid_geometry`다.

## 2. 비식별 반출 (B-D06, `dicom_anonymize.py`)

`anonymize_dicom(data, *, pseudonym, salt, issuer="PACS-EDU-DEID")`는 원본을 바꾸지 않고 비식별 사본 `AnonymizedDicom(data, report)`를 만든다.

- **허용 목록 방식:** 아래 태그만 새 데이터셋에 복사한다. 사설 태그, 시퀀스, 오버레이(6000 그룹), 날짜·시각, 이름, 기관, 의사, 주소, 접수번호, 설명문 같은 그 밖의 정보는 **처음부터 넘어가지 않는다.**
  - 픽셀과 인코딩
  - 크기
  - 표시(Rescale, Window, LUT 모양)
  - 면내 기하(PixelSpacing, ImageOrientation·Position, 두께)
  - 손실 압축 기록
  - SOP Class, Modality, 부위
- **바꾸는 값**
  - `PatientID`·`PatientName`은 가명으로, `IssuerOfPatientID`는 반출용 발급 주체로 바꾼다. 결과를 B 리더로 다시 읽을 수 있다.
  - Study·Series·SOP Instance·Frame of Reference UID는 `HMAC-SHA256(salt, 원래 UID)`로 만든 `2.25` UID로 바꾼다.
    - 같은 salt면 같은 시리즈가 일관되게 바뀌어 MPR이 그대로 동작한다.
    - salt를 모르면 원래 UID를 되돌릴 수 없다.
  - `PatientIdentityRemoved=YES`, `DeidentificationMethod`를 추가한다.
- **반출 직후 확인:** 결과를 다시 읽어 다음을 확인하고, 하나라도 어긋나면 반출하지 않는다.
  - 식별 태그, 사설 태그, 시퀀스가 없다.
  - `PixelData`가 원본과 바이트 단위로 같다.
  - 표시 영상이 원본과 같다.
- **영상에 새겨진 글자:** 픽셀은 그대로 복사하므로 영상에 새겨진 글자는 지울 수 없다.
  - `BurnedInAnnotation=YES`면 반출을 거절한다.
  - 값이 기록되지 않았으면 보고서에 `requires_visual_review=true`를 넣는다.
- **보고서:** 유지·교체한 태그 이름, 제거 개수, 원본·결과 해시만 담는다. 원래 식별 값이나 원래 UID는 넣지 않는다.
- **PNG 반출:** `anonymized_png(imported)`는 표시 영상만 `IHDR/IDAT/IEND` 청크로 저장한다. 텍스트, 시각, EXIF 청크는 넣지 않는다.

**시험:** 이름, 생년월일, 병원, 의사, 접수번호, 주소, 전화, 사설 메모, 중첩 시퀀스의 이름, 오버레이 등 식별 값 10종을 넣은 합성 DICOM을 반출한다. 결과 **바이트 전체**에서 그 값이 하나도 나오지 않는지 확인한다. JPEG-LS 압축, 다중 프레임, 컬러 원본의 반출도 확인한다.

## 3. MPR, 사선 단면과 3D (B-D08, `mpr_volume.py`)

### 볼륨 구성 `build_volume(slices)`

같은 시리즈의 `DicomImport` 슬라이스를 슬라이스 법선 방향 위치순으로 정렬해 `Volume`을 만든다. 아래 경우에는 **보간하지 않고 거절**한다.

| 거절 조건 | 이유 |
|---|---|
| 시리즈·SOP Class·Frame of Reference가 다름 | 다른 좌표계의 영상을 한 볼륨으로 묶을 수 없다 |
| 크기·PixelSpacing·ImageOrientationPatient가 다름 | 같은 격자가 아니다 |
| ImagePositionPatient·ImageOrientationPatient·PixelSpacing·FrameOfReferenceUID 누락 또는 형식 오류 | 위치를 알 수 없다 |
| 방향 벡터가 단위 벡터가 아니거나 직교하지 않음 | 좌표계가 성립하지 않는다 |
| 슬라이스 위치가 한 직선 위에 없음 | 기울어진 스택(gantry tilt)은 지원하지 않는다 |
| 같은 위치 중복 | 메시지에 "중복"을 밝힌다 |
| 간격이 일정하지 않음(누락 포함) | 빈 슬라이스를 채우지 않는다 |
| 컬러 슬라이스, 2장 미만, 복셀 6,400만 개 초과 | 지원 범위 밖 |

복셀 값은 Modality 값(CT는 HU)이다. `Volume.affine()`은 (k, i, j) 인덱스를 환자 좌표(DICOM LPS, mm)로 바꾼다. 이때 행 방향(IOP 앞 3개)은 열 인덱스 j, 열 방향(IOP 뒤 3개)은 행 인덱스 i, 법선은 k에 대응한다.

### 직교 단면과 MIP

`orthogonal_slice(volume, plane, index)`, `maximum_intensity_projection(volume, plane)`은 환자 축에 정렬된 볼륨에서 동작한다. 축 방향·관상면·시상면 중 어느 방향으로 촬영했든 같은 환자 좌표 화면이 나온다. 정렬되지 않은 볼륨은 사선 단면을 쓰도록 거절한다.

| plane | 행 방향 | 열 방향 |
|---|---|---|
| axial | 앞 → 뒤 (+y) | 환자 오른쪽 → 왼쪽 (+x) |
| coronal | 위 → 아래 (−z) | 환자 오른쪽 → 왼쪽 (+x) |
| sagittal | 위 → 아래 (−z) | 앞 → 뒤 (+y) |

결과에는 행·열의 실제 간격(mm)이 있다. 화면에 표시할 때는 이 간격으로 가로세로 비를 맞춰야 한다.

### 사선 단면 `oblique_slice(volume, center_mm, normal, up, size, step_mm)`

- **평면 정하기:** 중심점(기준선 이동)과 법선·위쪽 벡터(임의 각도)로 평면을 정한다. 행은 `up`의 반대 방향, 열은 (아래 × 법선) 방향이다.
- **보간:** 볼륨 안에서는 삼선형 보간을 쓴다. 볼륨 밖 표본은 NaN이고 `inside` 마스크로 구분한다.
- **기록:** `derivation`에 중심, 법선, 위쪽, 크기, 간격과 `interpolation="trilinear"`를 남긴다.

### 3D 재구성 자료

- `Volume.voxels`와 `affine()`이 볼륨 재구성 자료다.
- `surface_points(volume, threshold, max_points=200000)`는 임계값 이상이면서 그보다 낮은 이웃(또는 볼륨 경계)과 닿은 복셀의 중심을 환자 좌표(mm)로 반환한다. 상한을 넘으면 임의로 줄이지 않고 거절한다.

### 시험

위치를 아는 표식 복셀을 넣은 합성 CT 시리즈로 확인했다. 슬라이스 입력 순서는 섞었다.

| 확인 항목 | 방법 |
|---|---|
| 단위 | 정렬, 간격(mm), 두 표식 사이의 3D 거리(mm) |
| 뒤집힘과 축 순서 | 축 방향 촬영과 시상면 촬영 두 경우, 세 평면의 MIP에서 표식의 화면 위치를 `mpr_volume`과 **독립적으로** 계산한 값과 대조 |
| 사선 단면 | 축 정렬 사선 단면이 직교 단면과 같음, 임의 각도 평면이 표식을 지남, 중심 이동, 삼선형 중간값, 볼륨 밖 NaN |
| 표면 | 단일 표식, 꽉 찬 블록의 겉면 개수 |
| 거절 | 위 거절 조건 전부 |
| 원본 불변 | 입력 슬라이스가 바뀌지 않음 |

시험이 실제로 오류를 잡는지도 돌연변이 검사로 확인했다. 축 뒤집기, 축 순서 바꾸기, 간격 혼동, 중복 검사 제거, 사선 단면의 좌우 반전을 코드에 하나씩 넣었을 때 5개 모두 시험이 실패했다.

## 4. 아직 하지 않은 것

- A 화면 연결: 단면 표시, 선 Profile 그래프, 반출 버튼
- C 저장 연결: 반출 기록, 파생 단면 저장
- 실제 임상 시리즈로 한 확인 (#49 B-T03)
- 기울어진 스택, 불균일 간격의 재표본화, 표면 메시(marching cubes)와 렌더링
