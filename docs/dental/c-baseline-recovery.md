# 기존 Faster R-CNN 확보와 직접 재검증

2026-12-02 사용자가 전달한 frcnn-r18fpn-scratch-9bbbca1ce379의 실제 가중치와 실행 기록을 확보했다. CPU에서 안전하게 로딩하고 고정 시험 12명을 직접 추론한 결과, 전달받은 기존 3D 지표를 재현했다. 기존 YOLO 선택은 유지한다.

## 파일과 로딩 확인

- 수령 위치: C:/Users/admin/Desktop/frcnn-r18fpn-scratch-9bbbca1ce379
- 보존 사본: 작업 루트 outputs/frcnn-comparison/received
- 원본 model.pt SHA256: 9bbbca1ce37913715b51ff0e489ecae24bf972ec1e08bf6f0945101de3e92962
- SHA256SUMS에 기재된 6개 파일과 사본 해시 모두 일치
- 모델 버전과 run.json의 weights_sha256 일치
- 기존 build_model()에 weights_only=True, map_location="cpu", strict=True 로딩 성공. 모든 state_dict 값은 CPU tensor
- 전처리 axial_mean2_p1_p99.9_u8_v1 유지. 준비된 시험 12명과 run.json의 학습 50명 사이 중복 없음
- 이번 환경: Python 3.13, torch 2.14.0+cu130, CPU 추론, 스레드 4개. 제공자의 torch 2.15.0+cpu 환경과 구분

Desktop 원본은 수정하지 않았다. 가중치, 원본 CT와 실제 예측 좌표는 Git에 추가하지 않았다.

## 동일 시험 환자 비교

환자 12명과 참조 ROI 15개, 3D 매칭 IoU 0.25, 병합 IoU 0.3, gap 2, 최소 3장을 동일하게 적용했다. 점수 기준은 사전에 정한 Faster R-CNN 0.3과 YOLO 0.4다. 시험 결과를 보고 조정하지 않았다.

YOLO 자체는 2D 단면 상자를 출력한다. 이 비교에서는 공통 행 형식으로 변환한 출력에 기존 findings_from_rows()를 적용해 연속 단면을 3D 상자로 병합하고 DICOM LPS 좌표로 변환한 뒤, score_case()로 전문가의 3D ROI와 비교했다. Faster R-CNN에도 같은 3D 병합과 채점을 적용했다. 따라서 아래 표는 YOLO 기본 단면 mAP가 아니라, 후처리를 포함한 전체 탐지 경로의 3D 평가다. 3D 합성 상자를 만들었다는 사실과 원래부터 3D 신경망을 학습했다는 주장은 구분한다.

| 지표 | Faster R-CNN 직접 재실행 | 기존 YOLO-World |
|---|---:|---:|
| 검출 ROI | 8/15 | 9/15 |
| Recall | 0.533 | 0.600 |
| 라벨 기준 오검출 | 25 | 17 |
| Precision 하한 | 0.242 | 0.346 |
| F1 | 0.333 | 0.439 |
| 맞은 상자 평균 3D IoU | 0.403 | 0.430 |
| 맞은 상자 크기 MAE, mm | 2.665 | 1.871 |
| 참조 ROI 축 순서 MAE, mm | 2.351/1.796/3.846 | 1.509/1.075/3.030 |
| Kavo 검출 | 0/5 | 2/5 |
| Meyer 검출 | 7/9 | 6/9 |
| Newtom 검출 | 1/1 | 1/1 |

이 표에서는 같은 고정 시험에서 YOLO의 전체 검출과 오검출 지표가 더 좋지만 Meyer에서는 Faster R-CNN이 ROI 하나를 더 찾았다는 점을 읽어야 한다.

전체 638개 추론 행과 33개 병합 상자가 나왔다. 전달받은 기록의 환자별 행 수와 상자 수, 기존 metrics-test.json의 모든 by_score 지표가 일치함을 assert로 확인했다. 전달 파일에 원시 좌표가 없으므로 제공자 결과와의 좌표 단위 동일성은 새로 검증한 것이 아니다. inference-match-test12.json의 학습/서비스 경로 차이 0은 제공자 측 증빙으로 구분한다.

## 재현과 증빙

실행 기준 소스는 7ead87f 기반 feature/C-dental-ai-training의 미커밋 C 변경이다. 기존 모델 구성, 추론과 평가 함수를 재사용했고 A/B, Core와 develop은 변경하지 않았다.

1. 작업 루트 work/verify_received_frcnn.py를 work/yolo-env/Scripts/python.exe로 실행했다. 해시, 안전 CPU 로딩, 분할과 전처리를 검사하고 시험 12명을 CPU에서 실제 추론했다.
2. Core 환경 C:/PACS/.venv/Scripts/python.exe에서 ml_training.evaluate를 실행했다. 데이터 루트 C:/PACS/dataset/scienceDB, work/local-data의 listing.json과 labels, 생성한 fixed-test-rows.json을 입력하고 --scores 0.3 --min-iou 0.25를 적용했다.
3. 기존 전달 지표, 환자별 행 수와 병합 수, YOLO 시험 환자 집합의 일치를 검사했다.

Git 외부 outputs/frcnn-comparison에 receipt-verification.json, fixed-test-rows.json, fixed-test-3d.json, comparison.json과 수령 원본 사본을 보존했다. 기존 outputs/yolo-handoff/fixed-test-3d.json과 비교했다. 새 학습이나 모델 전환은 하지 않았다.

## 완료 범위와 한계

CT-01의 원본 가중치 보존과 실제 SHA256 확인은 완료했다. C1.1의 위치와 해시 확보는 완료했으나 B에게 다시 전달하고 수령 확인하는 절차는 수행하지 않았다. C2.1의 확보 모델 추론과 시험 지표 재현은 완료했지만 기존 학습 자체를 다시 수행한 것은 아니다. 추가 학습을 원할 경우 이 가중치로 새 실험을 시작할 수 있다.

고정 시험은 이미 알려진 분할로 새로운 외부 블라인드 시험이 아니다. 소표본이고 라벨이 불완전해 precision은 하한이다. 두 모델에서 맞은 ROI 집합이 달라 MAE를 같은 병변에서의 개선량으로 해석하지 않는다. 보정은 not_computed이며 서비스 환경 재현, B 수령, 실제 PACS 통합과 외부 시험은 미완료다.
