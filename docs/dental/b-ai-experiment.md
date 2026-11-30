# B 실제 자료 검증과 AI 실험 기록 (#81)

교육·연구용이다. 원본 DICOM·ROI·모델 가중치는 Git 밖(`D:/PACS-data`)에 두었고 좌표, UID, 픽셀을 문서에 넣지 않았다.
자료는 ScienceDB `10.57760/sciencedb.26465` V2(CC BY 4.0)이며 **다운로드 중인 파일에서 온전히 받은 증례만** 썼다.
각 파일은 ZIP 중앙 디렉터리의 CRC로 확인했다. 전체 ZIP의 MD5는 아직 확인하지 못했다.

## 실제 전문가 ROI

`verification/dental/check_real_rois.py`, 결과 [real-roi-2026-12-01.json](results/real-roi-2026-12-01.json).

- ROI JSON 114개 모두 LPS·mm·Box·오른손 좌표계이고 기울기는 0도였다. 별도 행렬 계산과 B 판독 결과의 차이는 0mm이다.
- 같은 ROI를 RAS로 바꿔 쓴 복사본도 같은 LPS 상자로 읽혔다(차이 0mm).
- 온전한 68명(Kavo 14, Meyer 54)의 ROI 91개가 모두 원본 안에 있다. 다른 환자 볼륨에 붙이면 `source_mismatch`로 거절된다.
- 68명 모두 6,400만 복셀을 넘는다. Meyer 54명은 FrameOfReferenceUID와 rescale 값이 없다. 확인한 5명은 PatientID가 없어 PACS 등록이 거절된다.
- ROI와 영상의 연결은 폴더 이름에 근거한다. 해부학적 정확성과 부모 변환은 확인하지 않았다.

## 환자 분할과 라벨 완전성

`ml_training/split.py`, 결과 [split-dental-v1.json](results/split-dental-v1.json). 장비별로 나누고 환자 단위로 고정했다.

| | 학습 | 검증 | 보정 | 시험 |
| --- | ---: | ---: | ---: | ---: |
| 사람 | 50 | 13 | 9 | 12 |
| 전문가 ROI | 69 | 16 | 13 | 15 |

- **M38과 M61은 DICOM 320장이 모두 같다**(CRC·크기). 한 사람으로 묶고 ROI가 더 많은 M38만 쓴다. 픽셀은 같고 헤더만 다른 중복은 찾지 못한다.
- **라벨은 완전하지 않다.** 같은 영상인데 M38에는 ROI가 2개, M61에는 1개이다. 같은 자리 상자도 축별 크기가 최대 3.1mm, 중심이 약 1mm 다르다.
  따라서 라벨 없는 곳을 정상으로 보지 않으며, 정밀도는 하한으로만 적는다.
- 라벨 완전성 확인을 위해 시험·보정 쪽 증례 M05와 M12의 영상을 눈으로 봤다. 학습·조정에는 쓰지 않았다.

## 라이선스와 환경

- 배포 코드(`Code.zip`)에는 라이선스 파일과 가중치가 없고 Ultralytics(AGPL-3.0)를 쓴다. 복사하지 않았다.
- torchvision(BSD-3) 검출기를 사전학습 가중치 없이 쓴다. `ml_training/pyproject.toml`은 PACS와 별도 환경이며 `uv.lock`으로 고정했다.
- 로컬 PC는 NVIDIA GPU가 없어 CPU로 학습했다.

## 실행 순서

```bash
uv run --locked python -m ml_training.split LISTING LABELS docs/dental/results/split-dental-v1.json
uv run --locked python -m ml_training.export_slices ARCHIVE LISTING LABELS SPLIT PREPARED train validation
uv run --project ml_training python ml_training/train.py PREPARED OUT --epochs 40
uv run --locked python -m ml_training.evaluate ARCHIVE LISTING LABELS OUT/detections.json RESULT.json
```

## 모델 입출력 명세 (B·C 합의)

- 입력: 2배 블록 평균한 볼륨의 축상 3장(k-1, k, k+1), 1~99.9 백분위 uint8, `axial_mean2_p1_p99.9_u8_v1`.
- 출력: `[k, row0, col0, row1, col1, score]`. `ml_training/predictions.py`가 LPS로 병합하고 PACS가 연 원본에 묶어 `dental_predictions_v1`로 쓴다.
- 모델 버전은 가중치 SHA-256 앞 12자를 포함한다. `mock-` 버전은 쓸 수 없다.

## 화면 확인

축소 작업본(`ml_training/working_copy.py`, 새 식별자, DERIVED 표시)을 로컬 가짜 저장소에 등록해 Chrome에서 확인했다.

| 증례 | 크기 | ROI 이동 오차 | 파노라마 | 클릭 |
| --- | --- | --- | --- | --- |
| M01 | 160×240×240 | 0.06mm | 157×349, 유효 100% | ROI 중심과 0.26mm |
| K01 | 224×320×320 | 0.05mm | 157×356, 유효 100% | 4.66mm. 손으로 그린 곡선과 ROI의 깊이 차이(4.66mm)와 같다 |

3D 화면의 ROI 상자는 볼륨 뒤에 겹쳐 그려 뼈에 가리지 않는다. 따라서 상자가 뼈의 앞인지 뒤인지는 이 선만으로 알 수 없다.
