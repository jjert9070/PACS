# B 결과 형식 초안, 3D 계측과 CPR (#81)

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
| 8 | 파노라마 클릭 | 행·열과 함께 사용한 깊이와 그 출처를 항상 표시 | 두꺼운 슬랩은 픽셀 하나에 깊이가 여럿 |
| 9 | 파노라마 재현 | 영상 대신 `ArchSpec`과 `sampling_id`를 저장해도 다시 만들 수 있음 | 저장 용량과 추적 |
| 10 | 곡선 그리는 방향 | 환자 오른쪽에서 왼쪽으로, `up`은 머리 쪽 | 영상 왼쪽이 환자 오른쪽, 깊이 +가 바깥쪽 |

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

## CPR 파노라마

- 입력은 한 평면 위의 제어점 3~64개다. 모든 점을 지나는 centripetal Catmull-Rom 곡선을 같은
  길이 간격으로 다시 나누고, 열마다 곡선에 수직인 방향을 구한다. SciPy를 추가하지 않고 NumPy와
  기존 `mpr_volume`의 삼선형 보간을 쓴다.
- `single`은 곡선 위 한 장, `mean`과 `max`는 두께가 있는 슬랩이다. 두께는 `step_mm`의 짝수 배로
  내려서 쓰고 실제 값을 `sampled_thickness_mm`에 기록한다.
- 슬랩의 모든 깊이가 볼륨 안일 때만 유효 픽셀이다. 나머지는 NaN이고 `mask`가 False다.
- `locate(row, col)`은 대표 깊이를 쓰고 출처(`curve`, `max_sample`)를 알려준다. `locate(row, col, depth)`는
  지정한 깊이를 쓴다. `project(point)`는 3D 점을 행·열·깊이로 바꾼다.
- 곡선의 두 위치에 똑같이 대응하는 점은 `ambiguous_position`으로 거절한다. 깊이 10mm를 넘는 점과
  파노라마 밖의 점도 거절한다. 10mm는 초안 값이다.
- `cross_section(row, col)`의 결과는 기존 `oblique_slice`에 그대로 넣을 수 있다.
- 한계: 곡선의 양 끝 구간은 바깥 이웃 점이 없어 반지름 20mm 합성 원호에서 최대 약 0.05mm
  벗어났다(안쪽 구간은 0.001mm 안). 확실히 볼 범위보다 조금 넓게 그린다. 제어점이 놓인 평면과
  치열이 크게 기울면 일부 치아가 슬랩을 벗어난다.

## 코드 위치

| 파일 | 내용 |
| --- | --- |
| `plugins/contracts.py` | 박스와 결과 형식, 원본 귀속, 볼륨 경계 |
| `plugins/dental_measurement/roi_json.py` | Slicer ROI 읽기와 LPS 변환 |
| `plugins/dental_measurement/measurement.py` | 축별 길이와 박스 비교 |
| `plugins/dental_panorama/cpr.py` | 곡선, 파노라마, 2D·3D 좌표 변환 |
| `experiments/dental_cpr_example.py` | 합성 치열 파노라마 예제 |
| `tests/dental_fixtures.py` | 정답을 아는 합성 볼륨과 박스 |
| `tests/test_dental_measurement.py`, `tests/test_dental_panorama.py` | 경계·오류·합성 정답 시험 |

```bash
uv run --locked python -m unittest tests.test_dental_measurement tests.test_dental_panorama -v
uv run --locked python experiments/dental_examples.py
uv run --locked python experiments/dental_cpr_example.py .local-data/cpr-example
```

## 확인한 것과 남은 것

- 확인: A의 합성 RAS/LPS 예제와 같은 경계, 비대칭 회전의 축 순서, 간격이 다른 볼륨에서 같은
  길이, 기울어진 볼륨에 그린 박스의 복셀 수와 무게중심, 잘못된 값 거절.
- z축 90도 회전 예제만으로는 RAS 축 부호를 빠뜨린 오류를 찾지 못한다. 비스듬한 RAS 박스 시험을
  따로 두었다. A의 예제에도 같은 한계가 있다.
- 합성 볼륨의 부피는 복셀로 세어 2% 안, 무게중심은 축별 0.05mm 안으로 비교한다. 복셀 크기에 따른
  합성 시험의 허용값이며 실제 계측 정확도가 아니다.
- CPR 확인: 선형 볼륨의 모든 표본 픽셀이 계산값과 일치, 알려진 각도·높이의 구슬 위치와 깊이,
  2D→3D→2D 왕복, 기울어진 볼륨과 기울어진 `up`, 볼륨 밖 픽셀, 잘못된 곡선 거절.
- 왕복 오차가 0에 가까운 것은 두 변환이 서로 맞는다는 뜻이며 실제 해부학적 위치 정확도가 아니다.
- 남음: 실제 ROI 3건의 단위·방향·부모 변환, 3D Slicer 대조, 실제 CBCT의 볼륨 한도와 CPR 화질,
  AI 검출, C와의 합의.
