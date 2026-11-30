# B 결과 형식 초안과 3D 계측 (#81)

상태: **초안, C와 합의 전.** 기준 `develop@62b0e13`, 설계 #78, 통합 #82.
교육·연구용이며 합성 자료로만 확인했다. 실제 CBCT와 3D Slicer 대조는 하지 않았다.

## C와 합의할 것

| 번호 | 항목 | 초안 | 근거 |
| --- | --- | --- | --- |
| 1 | 결과 형식 위치 | `plugins/contracts.py` | #78의 디렉터리 제안 |
| 2 | 볼륨 형식 | 새로 만들지 않고 `mpr_volume.Volume` 사용 | 기존 좌표 계약 재사용 |
| 3 | `source_snapshot_id` | 시리즈·좌표계 UID와 정렬된 `source_ids`의 SHA-256 | 같은 UID라도 원본이 다르면 구분 |
| 4 | 출처 값 | `expert_label`, `manual`, `ai_prediction` | 전문가 라벨과 AI를 섞지 않음 |
| 5 | JSON 항목 | 모든 항목 필수, 모르는 항목 거절 | 오타와 버전 차이를 일찍 발견 |
| 6 | 볼륨 경계 | 완전히 밖이면 거절, 걸치면 `partial` 반환 | 화면 표시 방식은 C가 결정 |
| 7 | 오류 | `ContractError.code`를 API 오류로 변환 | 문구와 코드 분리 |

고정 예제는 `docs/handoff/b-dental-contract-examples.json`이다. `ai_prediction` 예제는
통합 시험용 모의값이며 모델 결과가 아니다.

## 좌표와 단위

- 모든 좌표는 DICOM LPS mm이다. `axes_lps`는 **행마다 축 하나**인 단위 벡터이고,
  `size_mm[n]`은 `axes_lps[n]` 방향의 전체 변 길이다.
- Slicer의 `orientation`은 행 우선 3×3이며 **열이 축**이다. 읽을 때 행으로 옮긴다.
  RAS는 중심과 축의 x, y 부호를 바꾸고 길이는 그대로 둔다(A의 #80 검수 기준과 같음).
- 크기가 이미 mm이므로 **복셀 간격을 곱하지 않는다.**
- `coordinateUnits`가 없는 파일은 거절한다. 사람이 단위를 확인했을 때만 `assume_mm=True`로
  읽는다. mm가 아닌 단위가 적혀 있으면 항상 거절한다.
- 부모 변환은 파일에 없어서 찾을 수 없다. Slicer에서 확인해야 한다.
- 박스 축 길이를 근원심·협설·높이라고 부르지 않는다. 해부학적 방향을 확인한 뒤에만 붙인다.

## 계측

- `measure`는 축 길이와 부피를 돌려준다. 오차 범위, 보정 버전, 표본 수는 비어 있고
  신뢰도는 `not_computed`다. 검출 점수는 계측 오차가 아니므로 옮기지 않는다.
- `compare`는 같은 원본의 두 박스(예: 수동과 전문가)를 비교한다. 축의 순서와 앞뒤가 달라도
  방향으로 짝을 맞춘다. 가장 잘 맞는 짝도 30도를 넘게 어긋나면 비교를 거절한다.
  30도는 초안 값이며 실제 라벨을 본 뒤 다시 정한다.

## 코드 위치

| 파일 | 내용 |
| --- | --- |
| `plugins/contracts.py` | 박스와 결과 형식, 원본 귀속, 볼륨 경계 |
| `plugins/dental_measurement/roi_json.py` | Slicer ROI 읽기와 LPS 변환 |
| `plugins/dental_measurement/measurement.py` | 축별 길이와 박스 비교 |
| `tests/dental_fixtures.py` | 정답을 아는 합성 볼륨과 박스 |
| `tests/test_dental_measurement.py` | 경계·오류·합성 정답 시험 |

```bash
uv run --locked python -m unittest tests.test_dental_measurement -v
uv run --locked python experiments/dental_examples.py
```

## 확인한 것과 남은 것

- 확인: A의 합성 RAS/LPS 예제와 같은 경계, 비대칭 회전의 축 순서, 간격이 다른 볼륨에서 같은
  길이, 기울어진 볼륨에 그린 박스의 복셀 수와 무게중심, 잘못된 값 거절.
- z축 90도 회전 예제만으로는 RAS 축 부호를 빠뜨린 오류를 찾지 못한다. 비스듬한 RAS 박스 시험을
  따로 두었다. A의 예제에도 같은 한계가 있다.
- 합성 볼륨의 부피는 복셀로 세어 2% 안, 무게중심은 축별 0.05mm 안으로 비교한다. 복셀 크기에 따른
  합성 시험의 허용값이며 실제 계측 정확도가 아니다.
- 남음: 실제 ROI 3건의 단위·방향·부모 변환, 3D Slicer 대조, 실제 CBCT의 볼륨 한도, 수동 곡선 CPR,
  AI 검출, C와의 합의.
