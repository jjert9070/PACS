# Phase 5 A 자동 치열 곡선과 CPR 검증

2026-12-02. 기준 `develop@deae75a` 및 공통 계약 PR #103. 담당 브랜치는
`feature/A-dental-auto-panorama`이며 기준 이력에 `fix/pacs-bug-patch@eb3ebe9`와
주석 도구 수정 병합 `8eebc8c`가 모두 있다. #78, #104, F4.1–F4.3에 해당한다.

## 변경과 기존 기능

- `PanoramaSection`은 원본 스냅샷이 바뀌면 가이드, 곡선, 파노라마와 선택 위치를
  초기화한다. 재구성을 시작하면 대기 중인 이전 위치 응답을 폐기한다. 위치 응답의
  artifact, sampling 및 시리즈를 확인한 뒤 치열 수직 단면과 MPR에 전달한다.
- 같은 결손 ID의 중심·크기·방향이 바뀌면 이전 오버레이를 숨기고 재생성 안내를
  표시한다. 재생성은 현재 `SpatialFinding` 계약과 기존 API를 사용한다.
- 기존 `mip_polar_v1`과 MIP/threshold, 자동 후보의 제어점 수동 편집, 실패 시
  수동 입력, `ArchSpec`, CPR 마스크, 결손 박스 투영을 사용한다. 상악·하악 자동
  판별은 없으므로 검토할 턱의 축상 단면을 고르게 한다.
- 백엔드 `src/pacs/{shared,infra,domains}`와 `api/routers`, 프런트엔드 FSD 계층
  경계를 기준으로 검증했다. A 변경은 `features/dental`과 A 평가 도구에 있다.

## 공개 CBCT에서의 최초 실행과 화면 확인 (`67d6dd7`)

[ScienceDB V2](https://doi.org/10.57760/sciencedb.26465) CC BY 4.0의 기존
[좌표 검수](a-dataset-review.md) 세 증례를 편의 표본으로 사용했다. 표에 넣을
증례를 늘리거나 성공한 단면을 골라 다시 집계하지 않았다. 증례마다 공개 결손 ROI
중심과 가장 가까운 축상 단면을 하나 선택해 10 mm MIP를 실행했다. 검증용 볼륨은
선택 단면의 위아래를 최대 21 mm 자르고 각 축의 두 번째 샘플을 취했다. 원본 위치와
방향을 유지하고 간격에 2를 곱했다. A-02는 FrameOfReferenceUID가 없어 오프라인
기하 평가에만 사용했다. 세 건 모두 상하악 정답과 금속 유무의 별도 주석은 없다.

| 증례 | 원본 FOV (mm, X×Y×Z) | 축소 볼륨 (Z×Y×X) | 자동 후보·CPR | ROI 중심과 대표 위치 차이 | 화면 확인 |
| --- | --- | --- | --- | --- | --- |
| A-01 | 160×160×112 | 85×320×320 | 생성, 마스크 100% | 3.634 mm, ROI 중심은 슬랩 밖 | 곡선 뒤쪽이 치열을 벗어나 수동 조정 필요 |
| A-02 | 127.56×127.56×80.47 | 83×240×240 | 생성, 마스크 100% | 5.106 mm, ROI 중심은 슬랩 안 | 주 치열 곡선을 따르고 전방 구조가 보임 |
| A-03 | 123×123×75.75 | 141×410×410 | 생성, 마스크 100% | 6.108 mm, ROI 중심은 슬랩 안 | 주 치열 곡선을 따르며 일부 고강도 구조가 겹침 |

**자동 후보 반환과 CPR 생성은 각각 3/3이었다.** 실패 응답은 0건이고, 화면 검토에서
A-01은 수동 보정이 필요한 후보였다. 마스크 수치는 샘플 위치의 유효 범위다. 세 건 모두
알려진 ROI 중심으로 `project` → 명시 깊이 `locate` 왕복 오차가 0.00000 mm이고,
치열에 수직인 41×41 단면이 생성됐다. 표의 거리에는 최대 강도 투영의 대표 깊이 선택이
반영된다. 독립적으로 지정한 파노라마 정답점과의 임상 오차나 사용자 탐색 시간은 미측정이다.
정답 파노라마가 없어 화질은 화면에서 정성적으로만 확인했다. 교육·연구용 검증이다.

## 재현

```sh
uv run --locked python -m verification.dental.evaluate_real_panorama <local-review-root>
uv run --locked python -m verification.dental.evaluate_auto_arch
uv run --locked python -m unittest tests.test_dental_panorama tests.test_dental_auto_arch tests.test_plugins_api tests.test_architecture_boundaries -q
uv run --locked python -m unittest discover -v
cd frontend
npm run lint:boundaries
npm test
npm run build
cd ..
uv run --locked --with playwright==1.65.2 python -m verification.dental.dental_browser_smoke <local-capture-dir>
```

`<local-review-root>`는 이전 검수에서 준비한 `A-01`~`A-03` 폴더의 상위 경로다.
가이드·CPR 프리뷰는 `--preview-dir`로 Git 밖에 저장한다. 합성 평가도 재실행했고
정상 8/8 자동 성공, 음성 4/4 수동 전환, 합성 정답 최대 깊이 오차 0.4588 mm 및
최대 왕복 오차 0.0 mm를 재현했다. 신규 뷰 테스트는 리사이즈된 영상의 클릭 좌표와
다른 artifact, 재생성 및 원본 교체 시 늦은 응답 폐기를 확인한다.

- Windows Python 3.12.16에서 관련 시험 69개 통과. 전체 unittest는 JPEG 2000
  디코더 모듈을 먼저 가져온 뒤 794개를 실행해 실패 0건, OS 조건 건너뜀 1건이었다.
- 프런트엔드 24개 파일 155개 시험, TypeScript, 빌드, 아키텍처 경계 검사 통과.
- 로컬 Chrome 합성 시연에서 결손 박스 표시, CPR 클릭, 수직 단면 및 MPR 이동,
  저장·새 브라우저 컨텍스트 재열기, 두 플러그인 ON/OFF 네 조합을 확인했다.
  합성 투영점과 시연 클릭 위치의 거리 0.003 mm. 실제 사용자 입력 오차는 미측정이다.

## 후속 검증

- A-01의 최초 후보에서 밝은 구조와 3 mm 넘게 떨어진 긴 연속 구간이 두 곳 있었다
  (약 11.4 mm, 10.5 mm). 후보의 조밀한 곡선에서 단일 구간이 12 mm를 넘거나
  4 mm 이상인 구간들의 합이 16 mm를 넘으면 기존 `invalid_candidate`를 반환하고
  수동 입력으로 안내한다. 이 수치는 탐색적 검증을 위한 공학 기준이다.
- 같은 공개 표본 3건을 같은 조건으로 다시 실행해 A-01은 수동 전환, A-02와 A-03은
  자동 후보 및 CPR 생성에 성공했다. 기존 양성 합성 8/8과 음성 4/4 결과를 유지했다.
  멀리 떨어진 밝은 구조와 합성 상하악의 서로 다른 선택 단면 검증을 추가했다.
  관련 시험 71개가 통과했고 Windows 전체 unittest 796개에서 실패 0건, OS 조건
  건너뜀 1건이었다.
- 실데이터 A-02와 A-03의 외부 ROI 박스 중심을 CPR에 투영했다. 이산 열들의
  치열 수직 평면까지 거리로 계산한 수치 참조와 비교해 각각 0.2757 px, 0.1957 px
  차이였다. 선택된 독립 참조 평면까지의 수직 거리는 0.1370 mm, 0.0989 mm였다.
  명시 깊이의 왕복은 둘 다 0.00000 mm였다. 이산 참조는 같은 CPR의 물리 평면을
  사용하는 수치 대조이며, 독립 전문가가 파노라마에서 직접 지정한 점은 미확보다.
- JCloud에서 환자 목록과 검사 목록 읽기 두 건을 동시에 1회 요청했다. 각각 HTTP 200,
  약 1.59초였다. 당시 배포 번들 `index-CZPNu_JG.js`에서 두 치과 플러그인은 OFF였다.
  측정은 단일 계정의 읽기 두 건에 한정한다.

남은 항목은 독립 파노라마 참조점, 동일 과업의 탐색 시간과 상하악 혼동 비교, 치아 번호
저장 계약 승인, 실제 B/C 예측 통합, JCloud 자원 및 iPad·Android 실기기 검증이다.
