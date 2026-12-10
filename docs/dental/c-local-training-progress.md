# C 로컬 학습 진행 기록

기준: Issue #106, PR #103, docs/dental/phase5-common-contract.md. 기준 SHA 7ead87f9b0abd3f1c2801b32f09f880e0d664d91. PR #103은 작업 시작 시 open, 미병합이었다.

## Git와 변경 범위

기존 C:/PACS는 fix/viewer-annotations-and-tools, e7a52818이며 읽기 전용 상태 확인에서 미커밋 변경은 없었다. 기존 사본을 전환하지 않고 현재 채팅의 work/PACS에 feature/C-dental-ai-training을 별도로 받았다. 변경은 ml_training과 이 C 전용 문서뿐이다. develop, A/B 소스, 공통 계약, pyproject와 lockfile은 변경하지 않았다. 아직 커밋과 push, PR 생성은 하지 않았다.

## 기존 baseline 확인

기존 frcnn-r18fpn-scratch-9bbbca1ce379의 실제 model.pt와 run.json은 확보하지 못했다. 알려진 데이터 폴더와 실험 폴더에서 확인했으며 기록의 D:/PACS-data도 현재 PC에서 확인되지 않았다. baseline 재현 또는 B 인계 완료로 표시하지 않는다. 새 YOLO 후보 체크포인트와 기존 Faster R-CNN baseline은 서로 다른 산출물이다.

## 데이터 확인

원본은 C:/PACS/dataset/scienceDB이며 수정하지 않았다. 압축 파일은 현재 경로에서 없고, 풀린 Dataset/annotated/image와 mask를 사용했다. DICOM별 CRC와 크기 목록을 새로 만들고 기존 Archive의 CRC 검사를 유지했다. label 114개를 별도 작업 폴더에 복사했다. 새 목록으로 환자 분할과 중복 그룹을 다시 계산한 결과 저장소의 고정 split 전체와 일치했다. M38/M61 중복 규칙도 그대로다. 공식 원본 ZIP의 전체 MD5는 이번 PC에서 재검증하지 못했다.

학습 50명, 검증 13명만 NPZ 63개로 준비했다. 보정 9명과 시험 12명은 전처리와 학습에서 제외했다. 기존 axial_mean2_p1_p99.9_u8_v1 전처리와 물리 좌표 변환을 재사용했다. Tufts와 미라벨 환자 73명은 사용하지 않았다. 라벨이 없는 결손이 존재하므로 배경 단면과 검출 정밀도 해석에 한계가 있다.

## 구현과 독립 시험

train.py와 detect.py에 auto/cpu/cuda 선택을 추가했다. 명시적 cuda 요청은 CUDA가 없으면 실패한다. 모델, 영상과 target을 같은 장치로 옮기며 추론 행은 CPU 값으로 반환한다. 서비스 model.pt는 CPU state_dict로 저장한다.

재개 체크포인트는 model, optimizer, scheduler, epoch, step, 다음 배치 위치, 현재 셔플 큐, 손실 이력, Python/local RNG, NumPy RNG, torch와 CUDA RNG, 설정과 NPZ SHA-256을 보존한다. 임시 파일에서 원자적으로 교체하며 설정과 데이터 불일치는 거절한다. 에폭 종료와 지정 스텝마다 저장한다. 강제 종료 시 마지막으로 저장된 스텝 이후의 계산은 반복된다. OneCycleLR 총 10스텝의 0 나눗셈 예외를 피한다.

기존 구조의 best.pt는 고정 score 0.3, slice IoU 0.25의 2D F1 대리지표로 선택한다. model.pt는 마지막 가중치이며 run.json에 selection=last를 명시한다. 3D 검증 기반 최종 서비스 가중치 선정은 아직 미완료다.

실행 결과: 독립 CPU/CUDA 학습, finite loss, optimizer/scheduler/RNG 복원, CPU 로딩과 추론 비교 3개 통과. CLI 중간 중단과 재개 뒤 연속 실행의 최종 state_dict 완전 일치, 검증 매칭 2개 통과. 실제 발생한 YOLO loss dict 콜백 오류 회귀 시험 1개 통과. 기존 tests.test_dental_training_data, tests.test_dental_measurement, tests.test_plugins_api는 75개 통과했다. CUDA 장치 인식 외에 실제 모델 로드와 역전파, 메모리 할당을 확인했다. git diff --check 통과. Python 코드는 Black으로 포매팅했다.

## 실제 GPU 학습

사용자 요청에 따라 논문을 검색하고 YOLO12m을 독립 연구 후보로 학습 중이다. Faster R-CNN의 동결 계약을 YOLO로 교체한 것이 아니다. YOLO 가중치는 현재 build_model과 호환되지 않으며 B 서비스에 바로 넘길 수 없다. 후보의 3D 행 변환, 동일 입력 대조, 계약 변경 합의는 별도로 필요하다.

장치: RTX 5060 Laptop 8GB. 기존 CUDA PyTorch 2.14.0+cu130와 torchvision 0.29.0+cu130을 별도 yolo-env에 연결했다. Python은 3.13.14, Ultralytics는 8.4.225다. 프로젝트가 지정한 Python 3.12 locked 학습 환경과 동일하지 않다. Core 회귀 시험은 기존 Python 3.12 환경을 사용했다. 후보 의존성은 작업 폴더의 별도 환경에만 설치했다.

기존 Faster R-CNN 합성 입력 처리량은 batch 4/8/16/32 각각 약 103/129/152/145장/초였다. 이 측정은 YOLO 배치에 적용하지 않았다. YOLO12m은 640 입력, AMP 확인 뒤 실제 AutoBatch가 batch 5를 선택했다. 학습 중 GPU 사용률 약 80~90%, 사용 메모리 약 4.3~4.6GB를 확인했다. 학습 1621장, 검증 2368장. 최대 100에폭, patience 25, 에폭별 last/best 및 5에폭 간격 체크포인트를 저장한다. 현재 속도에서 전체 100에폭은 약 3~4시간 예상이며 보장하지 않는다.

첫 에폭 후 그래프 콜백이 새 Ultralytics의 dict loss 형식을 처리하지 못해 중단했다. 수정 후 저장된 에폭에서 재개함을 로그로 확인했다. 이후 실제 배치 사진 저장을 연결하려고 마지막 저장 에폭에서 한 번 더 재시작했다. 해당 에폭의 미저장 계산은 다시 수행했다. 최종 성능은 아직 없다.

## 논문과 선택 근거

https://www.nature.com/articles/s41597-026-07156-9/tables/3 에서 같은 ScienceDB 데이터의 YOLO12m은 F1 51.41%로 비교된 네 모델 중 가장 높았다. YOLOv8m-worldv2는 mAP50 53.60%, YOLOv5m은 mAP50-95 17.20%로 각각 가장 높았다. 모든 기준에서 최고인 단일 모델은 확인하지 못했다. 논문 수치는 이번 실행의 성능이 아니다. YOLO12m 선택은 정확도 우선 후보 실험이며 우월성 확정이 아니다. https://docs.ultralytics.com/models/yolo12 와 공식 저장소의 AGPL-3.0 조건도 확인했다. 연구 후보의 서비스 통합 전 라이선스와 모델 계약을 별도 검토한다.

## 실시간 화면

ml_training/live_site.py가 127.0.0.1:8765에 읽기 전용 사이트를 제공한다. API와 실제 배치 사진, 학습 그래프, 첫 에폭 검증 비교 사진의 200 응답을 확인했고 가중치 경로는 404였다. 브라우저에서도 사진과 저장 시각, 5에폭 검증 수치 표시를 확인했다. 50배치마다 실제 학습 배치 사진을 저장하며 사이트는 5초마다 갱신한다. 전문가 정답 상자와 모델 예측을 구분한다. 첫 에폭 검증 비교 사진은 고정 자료로 표시한다. 인터넷이나 Colab으로 원본을 업로드하지 않았다.

## 미완료와 다음 단계

전체 후보 학습과 조기 종료 판단, 최적 체크포인트의 독립 검증, 기존 baseline 확보와 직접 비교, 3D IoU와 환자별 지표, Kavo별 평가, 보정과 시험, 최종 model.pt/run.json/metrics/SHA256SUMS 패키지, B 통합과 인계, 전체 CI와 PR은 미완료다. 후보 실행이 끝났다는 사실만으로 CT-05~09를 완료 처리하지 않는다. Colab과 연구실 GPU 접속은 구성하지 않았다.

## 34에폭 중단과 복구

33에폭 완료 체크포인트를 저장한 뒤 34에폭 64/325 배치에서 Windows가 progress.json.tmp의 progress.json 교체를 거절해 학습이 종료됐다. 실시간 화면용 파일의 OSError만 경고로 처리하고 다음 갱신에서 재시도하도록 수정했다. 모델 체크포인트 저장 오류나 비정상 지표 오류를 숨기지는 않는다. 파일 잠금 재현과 정상 갱신 회복, YOLO loss 콜백 회귀 시험 2개가 통과했다. last.pt의 완료 에폭 33과 optimizer 상태를 확인하고 기존 설정으로 재개했다. 34에폭의 저장되지 않은 64배치는 다시 계산한다.

## 최종 정상 종료와 실제 검증 사진

이번 실행은 38에폭에서 EarlyStopping(patience=25)으로 정상 종료했고 Training exit code는 0이었다. 최고 검증 체크포인트는 13에폭이다. best.pt 최종 재검증은 precision 0.43085, recall 0.32967, mAP50 0.31565, mAP50-95 0.10615였다. 이는 13명 검증 데이터의 2D 지표이며 독립 시험이나 3D 결과가 아니다. 종료 시 배포용 best.pt와 last.pt에서 optimizer가 제거됐다. 추가 미세조정은 best.pt를 새 실험으로 불러와 수행해야 하며, 이 최종 last.pt를 중단 체크포인트처럼 재개해서는 안 된다.

candidate.json에 정상 종료, 완료 38에폭, 상한 100에폭, 최고 13에폭을 기록했다. live_site의 정상 조기 종료 표시와 저장 메타데이터 시험 2개가 통과했다. 최종 콜백의 배치 수가 한 에폭 크게 표시되던 부분은 완료 CSV를 기준으로 12350/32500, 38%로 바로잡았다.

장비별로 미리 정한 검증 단면 3장과 라벨 없는 단면 1장을 best.pt에 실제 CUDA 추론했다. 후처리 시간 초과가 없는 재실행을 확인했다. 결과는 outputs/validation-best의 comparison.png, inputs와 predictions.json에 있다. Kavo 예시의 정답 3개 중 1개를 검출했고 해당 상자의 IoU는 0.596이었다. Meyer와 Newtom 예시는 각각 1개 검출, IoU 0.650과 0.771이었다. 라벨 없는 예시에는 검출이 없었지만 정상 정답이라고 단정하지 않는다. 예시 4장 결과는 전체 성능 추정치가 아니다. 새 학습은 실행하지 않았다.

데이터셋 논문과 배포 Code/submit_paper/train.py를 확인했다. 단일한 권장 모델을 명시한 근거는 확인하지 못했다. 논문은 YOLO11n, YOLO12m, YOLOv8m-worldv2, YOLOv5m을 비교한다. F1은 YOLO12m, recall과 mAP50은 YOLOv8m-worldv2, 엄격한 mAP50-95는 YOLOv5m이 가장 높았다. 배포 코드도 여러 모델을 비교 학습하는 형태이며 표준 권장 모델 한 개로 해석하지 않는다. 논문 분할과 이번 분할, 전처리, 모델 환경이 달라 수치를 직접 우열 비교할 수 없다.
