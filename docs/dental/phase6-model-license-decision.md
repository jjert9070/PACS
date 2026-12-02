# Phase 6 최종 모델, 라이선스 및 추론 방식 결정안 (C6.1)

- 관련 이슈: #114 (상위 #111, 상세 설계서 #78, 공통 계약 PR #103)
- 작성일: 2026-12-03
- 대상 범위: **안 1(3D CBCT 결손 공간 계측) + 안 4(CBCT -> 파노라마 CPR 재구성)** (ScienceDB V2 3D CBCT 기반)
- 범위 외: Tufts Dental Database (2D 파노라마 X-ray 데이터셋으로 3D CBCT와 동일 환자가 아니며 이번 학기 마감 범위에서 제외)

---

## 1. 확보 및 CPU 검증 완료 모델 2종 비교

고정 시험 분할 12명(ROI 15개, ScienceDB V2 비식별 환자 단위)에서 두 모델을 동일 평가기(3D 매칭 IoU 0.25, 병합 IoU 0.3, gap 2, 최소 3장)로 직접 비교한 결과입니다.
이미 알려진 고정 시험 분할이므로 새로운 블라인드 외부 시험이 아닌 탐색적 비교로 취급합니다.

| 항목 | Faster R-CNN baseline | YOLO-World 연구 후보 |
|---|---|---|
| 모델 버전 | `frcnn-r18fpn-scratch-9bbbca1ce379` | `yoloworld-m-916793303af1-ta4ff4825` |
| 가중치 SHA-256 | `9bbbca1ce37913715b51ff0e489ecae24bf972ec1e08bf6f0945101de3e92962` | ZIP SHA-256 `9a60370ae9d72c141c46298cc72b115f706c8257f2fb04c2757ca7d58c12c269` (19개 파일) |
| 적용 threshold | 0.3 | 0.4 |
| 검출 수 / Recall | 8/15 (0.533) | 9/15 (0.600) |
| 라벨 기준 오검출 / Precision 하한 | 25 / 0.242 | 17 / 0.346 |
| F1 | 0.333 | 0.439 |
| 맞은 상자 평균 3D IoU | 0.403 | 0.430 |
| 맞은 상자 크기 MAE | 2.665 mm | 1.871 mm |
| 장비별 검출 (Kavo / Meyer / Newtom) | 0/5, 7/9, 1/1 | 2/5, 6/9, 1/1 |
| 필수 런타임 의존성 | `torch`, `torchvision` | `torch`, `ultralytics==8.4.225`, `model.pt` + `text_features.pt` |
| B 환경 재현 여부 | 완료 (PR #107 BT-08, 차이 0) | 인계 ZIP 전달 완료, B 환경 재현(`CT-08`) 대기 |
| 보정(`calibration.json`) | `not_computed` (9명/ROI 13개 소표본) | `not_computed` (9명/ROI 13개 소표본) |

---

## 2. 데이터 및 라이브러리 라이선스 검토

| 대상 | 라이선스 | 프로젝트 준수 사항 |
|---|---|---|
| **ScienceDB V2** (`DOI: 10.57760/sciencedb.26465`) | **CC BY 4.0** | 저자(Lan Feng 외), 제목, 버전(V2), DOI, 라이선스 및 수정 여부 명시. 원본 DICOM과 가중치는 Git에 커밋하지 않으며 로컬에서만 처리 |
| **PyTorch / Torchvision** (Faster R-CNN) | **BSD-3-Clause** | 상업 및 학술 사용에 제약 없음. PACS 별도 워커 프로세스에서 로드 시 라이선스 전파 부담 없음 |
| **Ultralytics** (YOLO-World) | **AGPL-3.0** | 네트워크 서비스로 직접 결합 시 소스 공개 의무가 발생함. 본 프로젝트는 교육 및 연구용 학부 과제이며, PACS Core에 직접 import하지 않고 `ml_training/` 독립 환경 또는 오프라인 `precomputed` JSON으로 분리해 경계를 유지 |

---

## 3. 최종 서비스 운영 권장안 (팀 확정용)

JCloud 실서버 루트 디스크 여유 공간(**1.6 GB**)과 라이선스 경계를 함께 고려해 아래 **이원화 전략**을 권장합니다.

1. **JCloud 실서버 (`http://s.jedutools.io:20203/`)**: **`precomputed` 모드 권장**
   - 이유 1 (용량): `torch` + `ultralytics` CPU 가상환경 설치 시 약 1.8 ~ 2.5 GB가 필요해 JCloud 루트 디스크(총 4.8 GB, 여유 1.6 GB)가 고갈될 위험이 큼
   - 이유 2 (라이선스 및 안정성): PACS 서버에 AGPL-3.0 런타임을 직접 올리지 않고, `dental_predictions_v1` 엄격 검증 JSON(`source_snapshot_id`, `model_version`, `SHA-256` 검증)으로 Faster R-CNN과 YOLO-World 결과를 모두 즉시 제공 가능
2. **로컬 및 발표용 워크스테이션 (GPU/충분한 디스크 환경)**: **`runtime` 별도 프로세스 모드 (`workers/`)**
   - B의 2단계 공유 파일 PR(#113) 병합 후 로컬 환경에서 실시간 서브프로세스 추론 시연 및 검증(`CT-08`, `CT-09`) 수행
   - 기본 `runtime` 어댑터는 이미 BT-08로 0-diff 검증된 Faster R-CNN(`9bbbca1ce379`)을 1차 기준으로 유지하고, `CT-08` 통과 시 YOLO-World(`yoloworld-m-916793303af1-ta4ff4825`) 어댑터를 함께 지원

> 최종 채택 여부(YOLO-World vs Faster R-CNN 주력 모델 및 JCloud `precomputed` 운영)는 B의 `CT-08` 재현 결과 확인 후 A, B, C 팀 합의로 확정합니다.
