# B 실제 자료 검증과 AI 실험 기록 (#81)

교육·연구용이다. 원본 DICOM·ROI·모델 가중치는 Git 밖(`D:/PACS-data`)에 두었고 좌표, UID, 픽셀을 문서에 넣지 않았다.
자료는 ScienceDB `10.57760/sciencedb.26465` V2(CC BY 4.0)이다. 학습과 평가에는 공식 사이트에서 **받던 중인 ZIP에서 온전한 증례만** 썼고,
각 파일은 ZIP 중앙 디렉터리의 CRC로 확인했다. 그 뒤 따로 받은 전체 ZIP의 MD5는 공식 값과 같다. 두 파일의 증례 영상은 1명만 직접 대조했다(같음).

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
uv run --project ml_training python ml_training/train.py PREPARED OUT --epochs 30 --minutes 400 --seed 0
uv run --locked python -m ml_training.evaluate ARCHIVE LISTING LABELS OUT/detections.json VALIDATION.json --scores 0.1 0.2 0.3 0.4 0.5 0.6 0.7 0.8 0.9
# 문턱을 정한 뒤 시험 환자는 한 번만
uv run --locked python -m ml_training.export_slices ARCHIVE LISTING LABELS SPLIT PREPARED test
uv run --project ml_training python ml_training/detect.py PREPARED OUT TEST.json test
uv run --locked python -m ml_training.evaluate ARCHIVE LISTING LABELS TEST.json TEST-RESULT.json --scores 0.3
```

## 모델 입출력 명세 (B·C 합의)

- 입력: 2배 블록 평균한 볼륨의 축상 3장(k-1, k, k+1), 1~99.9 백분위 uint8, `axial_mean2_p1_p99.9_u8_v1`.
- 출력: `[k, row0, col0, row1, col1, score]`. `ml_training/predictions.py`가 LPS로 병합하고 PACS가 연 원본에 묶어 `dental_predictions_v1`로 쓴다.
- 모델 버전은 가중치 SHA-256 앞 12자를 포함한다. `mock-` 버전은 쓸 수 없다.

## 최종 학습과 평가

[절차](b-ai-protocol.md)를 09:12에 커밋(`588dd0a`)한 뒤 09:36에 학습을 시작했다. 결과 파일은 [ai-baseline-2026-12-01.json](results/ai-baseline-2026-12-01.json).

| 항목 | 값 |
| --- | --- |
| 모델 버전 | `frcnn-r18fpn-scratch-9bbbca1ce379` (가중치 SHA-256 앞 12자) |
| 구조 | torchvision Faster R-CNN, ResNet-18(layer3까지)+FPN 64, GroupNorm, 사전학습 없음 |
| 설정 | 학습 50명, 라벨 단면 1,297장, 30에폭 12,150스텝, batch 4, 192 crop, AdamW one-cycle 최대 6e-4, seed 0 |
| 환경 | Python 3.12.14, torch 2.15.0+cpu, torchvision 0.29.2+cpu, 4스레드, 227분(배터리 부족으로 최대 절전에 들어간 약 1시간 포함) |
| 3D 병합 | 최소 IoU 0.3, 최대 2장 건너뜀, 최소 3장. 결과는 LPS mm 상자 |
| 문턱 | 검증 F1이 가장 높은 0.3 |

시험 환자는 이 문턱으로 한 번만 평가했다. 검출 기준은 3D IoU 0.25 이상이다.

| 문턱 0.3 | 검증 13명 | 시험 12명 |
| --- | ---: | ---: |
| 전문가 상자 중 찾은 수 | 9/16 | 8/15 |
| 재현율(환자 부트스트랩 95%) | 0.56 (0.35~0.79) | 0.53 (0.25~0.92) |
| 라벨에 없는 표시 | 21 | 25 |
| 정밀도 하한 | 0.30 | 0.24 |
| F1 | 0.39 | 0.33 |
| 평균 3D IoU(맞은 상자) | 0.40 | 0.40 |
| 축별 크기 MAE(맞은 상자) | 2.2mm | 2.7mm |
| 환자당 예측 | 2.3 | 2.8 |
| Meyer / Kavo / Newtom 찾은 수 | 6/9, 1/4, 2/3 | 7/9, **0/5**, 1/1 |

### B 결과와 PACS 응답(C) 대조

`verification/dental/compare_predictions.py`를 시험 환자 12명에 실행했다(`feature/C` `1598dfb`). 축소 작업본을 등록하고 실제 API 코드로 예측을 요청했다.

- 12명 모두 일치했다. B가 평가한 상자 33개(찾은 8, 라벨에 없는 25)가 33개 그대로 돌아왔고 차이는 중심·크기 1e-5mm 미만, 점수 0이다.
- 모든 카드가 모의 결과가 아니고, 모델 버전과 연 원본에 묶였으며, 오차 범위는 미산출이었다. 화면은 검출 점수를 "계측 오차 아님"으로 따로 쓴다.
- 환자당 응답은 1.2~3.6초였다(이 PC, 시험 실행과 겹친 값). 저장소와 로그인은 로컬 가짜이고 JCloud, Firebase, 원본 해상도는 확인하지 않았다.

### 한계

- 시험 환자 12명, 상자 15개라 범위가 매우 넓다. 검증 값은 문턱을 고르는 데 쓴 점수라 좋게 나올 수 있다.
- **Kavo 시험 상자 5개를 하나도 찾지 못했다.** 장비별 수가 적어 원인은 판단하지 않는다.
- 라벨이 완전하지 않아 라벨에 없는 표시가 모두 오검출이라고 할 수 없다. 정밀도는 하한이다.
- 크기 오차는 맞은 상자만의 값이다. 축상 사각형을 쌓아 만든 상자라 기울어진 상자는 표현하지 못한다.
- 음성 단면은 스캔 양 끝에서만 골랐다. 검출 점수는 보정하지 않았으며 확률이나 계측 오차로 읽지 않는다.
- 계측 오차 범위(신뢰도)는 **미산출**이다. 보정 환자 9명, 상자 13개로는 근거가 부족하다.
- 공개 자료 한 종류, seed 하나, 2배 축소 볼륨이다. 다른 자료에서의 성능과 임상 성능은 확인하지 않았다.

## 화면 확인

축소 작업본(`ml_training/working_copy.py`, 새 식별자, DERIVED 표시)을 로컬 가짜 저장소에 등록해 Chrome에서 확인했다.

| 증례 | 크기 | ROI 이동 오차 | 파노라마 | 클릭 |
| --- | --- | --- | --- | --- |
| M01 | 160×240×240 | 0.06mm | 157×349, 유효 100% | ROI 중심과 0.26mm |
| K01 | 224×320×320 | 0.05mm | 157×356, 유효 100% | 4.66mm. 손으로 그린 곡선과 ROI의 깊이 차이(4.66mm)와 같다 |

3D 화면의 ROI 상자는 볼륨 뒤에 겹쳐 그려 뼈에 가리지 않는다. 따라서 상자가 뼈의 앞인지 뒤인지는 이 선만으로 알 수 없다.
