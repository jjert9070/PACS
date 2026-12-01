# A 데이터셋 조사와 ROI 검수 기록 (#80)

확인일: 2026-11-30. 기준 `develop@9ad972d` (PR #84, #85 반영).
A는 독립 데이터 조사·검수·문서화, B는 AI와 공간 알고리즘, C는 통합을 맡는다.
작업 브랜치는 `feature/dental-a-roi-review-complete`이다.

## 출처, 버전과 사용 조건

| 항목 | 확인 결과 |
| --- | --- |
| 데이터셋 | Adults’ dental cone beam computed tomography images dataset for detecting and classifying missing teeth |
| 공식 출처 | [ScienceDB DOI](https://doi.org/10.57760/sciencedb.26465), [상세 페이지](https://www.scidb.cn/en/detail?dataSetId=7524d88b52574de28477eb341eb33ee4) |
| 버전 | V2, 2026-08-07 수정. ZIP64 문제를 고친 `Dataset_repaired.zip` |
| 전체 ZIP | 공식 크기 및 HTTP Range 전체 길이 23,534,221,851 bytes. 게시 MD5 `e7dd6e6372aa6b966730bea8a01c2c99`는 전체 ZIP 미다운로드로 미검증 |
| 사용 조건 | 데이터 레코드의 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). 저자·제목·DOI·버전·라이선스와 수정 여부 기록 |
| 논문 | [Scientific Data](https://doi.org/10.1038/s41597-026-07156-9). 논문과 데이터 라이선스 구분 |

인용: Lan Feng, Zhi Li, Qihang Gu, et al. Adults’ dental cone beam computed
 tomography images dataset for detecting and classifying missing teeth. V2,
Science Data Bank, 2026. DOI: 10.57760/sciencedb.26465.

## 실제 파일 구조와 확보 범위

공식 ZIP 중앙 디렉터리 60,350항목을 읽었다. 아래 파일 수는 디렉터리를 제외한
확장자 기준 집계이며, 모든 파일의 DICOM 유효성을 전수 검증한 결과는 아니다.

| 경로 | 확인된 파일 |
| --- | --- |
| `Dataset/annotated/image/{vendor}/{case}/` | 85개 증례 폴더, DICOM 30,422개와 TXT 1개 |
| `Dataset/annotated/mask/{vendor}/{case}/` | `.mrk.json` 114개 |
| `Dataset/unannotated/image/{vendor}/{case}/` | 73개 증례 폴더, DICOM 29,555개 |

전체 `.dcm`은 59,977개다. 공식 설명의 annotated 30,423은 위 TXT를 포함한 파일
수와 일치하므로 이를 DICOM 전수 개수로 옮기지 않는다. TXT/배포 코드는 실행하지 않았다.

기존 로컬 보유본 탐색 후, 공식 배포처에서 HTTP Range로 ZIP 디렉터리와 검수에
필요한 3건만 확보했다. 제조사별 한 건씩 고른 편의 표본이며 전체 자료나 성능의
대표 표본이라고 주장하지 않는다. 1,273 DICOM과 ROI 3개를 각각 ZIP 멤버 CRC로
검증하고 SHA-256을 로컬 대응표에 기록했다. 전체 ZIP MD5와 나머지 증례는 미검증이다.
원본 DICOM/ROI와 대응표는 저장소 밖 로컬 데이터 폴더에 보관했다.

사용자가 추가로 제공한 Google Drive의 `Dental_CBCT_Missing_Teeth_ScienceDB`에는
`Code.zip`, `Dataset_repaired.zip`, `Visualization cases.zip`과 다운로드 노트북이 있다.
Drive 세부정보의 수정 ZIP은 **11.15GB**로 표시되어 공식 ZIP 길이와 차이가 있다.
사용자가 전달한 팀의 최종 연락에서도 크기가 다르다고 확인했다. 재압축본인지
불완전한 파일인지는 미확인이며 전체 해시 동일성도 직접 대조하지 않았다.
이번 결과는 공식 배포처에서 받은
자료에 대한 것이다. 두 번째 `Tufts_Dental_Database`
폴더에는 `Expert.zip`, `Radiographs.zip`, `Segmentation.zip`, `Student.zip`이 있다.
폴더 목록을 확인했으며 해당 ZIP들의 내부·라이선스·무결성까지 검증한 것은 아니다.


## 팀 전달 MD5 대조

팀에서 전달한 값은 ScienceDB V2 파일 메타데이터와 일치한다. 아래 실제값은
게시 메타데이터를 복사한 값이 아니라 다운로드한 로컬 전체 파일로 계산했다.

| 파일 | 공식 바이트 수 | 전달 MD5 | 실제 전체 파일 대조 |
| --- | ---: | --- | --- |
| `Code.zip` | 424,748 | `22d87fce32f3d7b703cb71d46004f4b1` | 일치, ZIP 전체 멤버 CRC 통과 |
| `Visualization cases.zip` | 61,110,579 | `9324a00840a7abb529430325348b1d49` | 일치, ZIP 전체 멤버 CRC 통과 |
| `Dataset_repaired.zip` | 23,534,221,851 | `e7dd6e6372aa6b966730bea8a01c2c99` | 다운로드 중, 아직 미검증 |

대용량 ZIP은 HTTP Range의 전체 길이와 요청 구간/응답 길이를 확인하며
이어받는다. 내려받을 공간을 미리 확보한 `.part` 파일의 크기는 완료 근거가
아니다. 모든 구간을 받은 뒤 전체 MD5가 일치해야 정식 `.zip`으로 확정한다.
소형 ZIP은 코드/노트북과 시각화 PNG를 포함하며 배포 코드는 실행하지 않았다.
Drive 보유본은 별도이며, 공식본의 MD5 일치를 Drive 파일의 일치로 간주하지 않는다.

Windows에서는 내려받은 파일에 대해 `Get-FileHash -Algorithm MD5 -LiteralPath
'C:/local/archive.zip'`으로 같은 대조를 재현할 수 있다. 원본 ZIP과 로컬
다운로드 기록은 Git 밖에 보관한다.

## 자동 시험과 검증 환경

- A 검수 도구 시험 3개, 합성 RAS/LPS 꼭짓점 검사와 실제 Slicer 3건 수치 대조 통과.
- `c12c15e`의 GitHub CI 네 종류 모두 통과. Linux Python 전체 677개에서 실패/오류
  0건, 건너뜀 1건은 Windows 확장 경로 시험의 OS 조건이다.
- Windows Python 3.12.14와 `uv.lock`의 고정 의존성에서도 전체 677개를 실행해
  실패/오류 0건, POSIX 디렉터리 동기화 시험 1건을 OS 조건으로 건너뛰었다.
  이 실행은 테스트 검색 전에 `pydicom.pixels.decoders.pylibjpeg`를 로드했다.
- 오래된 의존성 재사용 실행 및 Windows의 decoder 초기화 순서에서 발생한
  앞선 실패는 위 최종 통과 결과와 구분한다. 이를 운영 코덱 수정으로 처리하지 않았다.

Windows 통과 실행의 순서는 다음과 같다. 고정 의존성이 설치된 Python에서 실행한다.

```python
import unittest
from pydicom.pixels.decoders import pylibjpeg  # 테스트 검색 전 decoder 로드
suite = unittest.defaultTestLoader.discover('tests', top_level_dir='.')
result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(not result.wasSuccessful())
```

## ROI 좌표와 원본 대조 방법

실제 주석은 [Slicer markups v1.0.3 스키마](https://github.com/Slicer/Slicer/blob/main/Modules/Loadable/Markups/Resources/Schema/markups-schema-v1.0.3.json)를
지정한 ROI/Box였다. 3건 모두 LPS와 mm가 명시되어 있고 중심과 전체 크기가
유한하며 크기는 양수, 방향의 세 축은 정규직교하고 행렬식은 +1이었다.
방향 배열은 행 우선 3×3이며 열이 박스 축이다. mm 크기에 복셀 간격을 다시 곱하지 않았다.

1. 읽기 전용 도구가 모든 단면의 Study/Series UID 일관성, 방향·위치·간격과
   크기를 확인하고 ROI 꼭짓점 8개를 원본 복셀 범위와 대조했다.
2. DICOM 위치의 반올림으로 간격이 번갈아 표기되는 경우 전체 위치 범위로
   평균 간격을 구한 뒤 각 단면의 위치 오차를 별도로 검사했다. 실제 두 번째
   표본의 선형 위치 잔차는 약 0.0000731mm였다. 위치나 UID를 원본에 새로 삽입하지 않았다.
3. **3D Slicer 5.12.4**의 독립 DICOM/Markups reader로 원본 볼륨과 실제 ROI를
   함께 읽었다. ROI의 중심·크기·방향과 원본의 물리 꼭짓점을 수치 비교했다.
   Slicer의 슬라이스 역순 로딩은 전체 물리 꼭짓점 집합으로 비교했다.
4. 부모 변환은 없었다. 중심·크기 허용 오차 0.0001mm, 방향 0.00001,
   볼륨 꼭짓점 0.001mm를 적용했다. 원본 픽셀은 Slicer가 실제 로드했지만
   이 결과는 **headless 공간 좌표 대조**이며 GUI 육안 검수나 해부학적 라벨 정답 판독이 아니다.

RAS→LPS는 `F=diag(-1,-1,1)`을 중심과 방향 행렬의 왼쪽에 곱한다.
크기는 유지한다. `corner = center + orientation × (signs * size / 2)`로 경계를 구한다.
실제 3건이 모두 LPS이므로 RAS와 90도 회전 예시는 별도의 합성 자료로 확인했다.

## 실제 비식별 결과표

| 별칭 | DICOM / 볼륨 크기 | 중심·크기·방향 / 단위 | ROI 경계 | Slicer 물리 꼭짓점 최대 차이 | 참조 한계 |
| --- | --- | --- | --- | --- | --- |
| A-01 | 448 / 640×640×448 | 확인 / LPS mm | 8개 모두 내부 | 0mm | 주석의 직접 DICOM UID 없음 |
| A-02 | 320 / 480×480×320 | 확인 / LPS mm | 8개 모두 내부 | 약 1.42e-14mm | 주석의 직접 UID와 원본 FrameOfReferenceUID 없음 |
| A-03 | 505 / 820×820×505 | 확인 / LPS mm | 8개 모두 내부 | 약 3.49e-14mm | 주석의 직접 DICOM UID 없음 |

ROI 중심의 최대 차이는 약 1.78e-15mm였고 크기·방향 차이는 0이었다.
결과는 [헤더·ROI 검사 JSON](results/roi-geometry-2026-11-30.json)과
[Slicer 검사 JSON](results/slicer-2026-11-30.json)에 있다. 실제 중심 좌표,
환자 정보, UID, 원본 파일명과 원본/ROI 내용은 Git에 넣지 않았다.

세 표본 모두 PatientID와 IssuerOfPatientID가 없다. Slicer가 사용한 임시
식별값은 원본 환자 식별값으로 인정하지 않는다. 주석과 DICOM의 대응은 배포
폴더와 공간 일치에 근거하며 **직접 UID 연결은 확인 불가**이다. 해부학적 부위
분류·박스의 임상적 타당성 및 AI 검출 성능은 평가하지 않았다.

## 재현 명령과 합성 입력

```bash
python verification/dental/check_synthetic_roi.py
python -m unittest tests.test_dental_data_review -q
python verification/dental/review_local_roi.py /local/review-data --output /local/redacted.json
```

실제 도구 입력 폴더는 `A-01`~`A-03`이며 각 폴더에 `roi.mrk.json`과 해당
원본 DICOM만 둔다. 로컬의 대응표로 원본을 추적하되 Git에는 추가하지 않는다.
Slicer는 공식 배포본의 SHA-512를 확인한 5.12.4를 사용했다. 각 별칭에 대해
아래 환경 변수를 지정한 뒤 `--python-script`로 실행한다.

```powershell
$env:PACS_CBCT_REVIEW_ROOT = 'C:/local/review-data'
$env:PACS_CBCT_REVIEW_CASE = 'A-01' # A-02, A-03도 각각 실행
& 'C:/path/to/Slicer.exe' --no-splash --no-main-window --disable-cli-modules --disable-settings --ignore-slicerrc --python-script 'C:/path/to/PACS/verification/dental/slicer_roi_review.py'
```

Slicer 보고서는 로컬 입력 폴더에 비식별 JSON으로 저장한다. 로그에는 원본
식별값이 출력될 수 있어 Git에 올리지 않는다. 로컬 기하 검사는 Slicer 비교와
별도이며 하나의 결과를 다른 시험의 통과로 재사용하지 않는다.

`examples/synthetic-roi-ras.mrk.json`과 `examples/synthetic-roi-lps.mrk.json`은
같은 물리 상자의 두 표현이며 실제 환자에서 가져오지 않았다. RAS 중심
(10,20,30), 크기 (8,12,16)mm와 Z축 90도 회전에서 LPS 경계는
X[-16,-4], Y[-24,-16], Z[22,38]mm로 일치한다. B/C의 공통 계약은 변경하지 않았다.

## B/C 전달 사항과 남은 범위

- 세 볼륨은 각각 183,500,800 / 73,728,000 / 339,562,000복셀로 기존 64M
  볼륨 한도를 넘는다. 512단면 제한 이내라는 이유만으로 현재 PACS 3D 지원을
  확인했다고 볼 수 없다. B/C의 원본 공간·시각화 처리 범위를 확인해야 한다.
- 등록 시 가상 환자와 원본을 연결하는 방법과 누락 UID 정책은 기존 C 계약에
  따라 합의한다. A 검수 도구는 원본을 수정하거나 누락 UID를 생성하지 않는다.
- Drive 보유본의 크기 차이는 팀의 최종 연락을 반영했다. 재압축/완전성 및 공식본과의 전체 해시 동일성,
  나머지 증례, 임상/해부학적 정확도,
  AI·신뢰도·CPR 품질은 이번 검수 범위 밖이다.
- 기존 실서버·실기기 검증 #73과 #48은 별도 추적한다. 최근 변경 대조는
  [A 작업 현황](a-work-audit-2026-11-30.md)에 기록했다.
