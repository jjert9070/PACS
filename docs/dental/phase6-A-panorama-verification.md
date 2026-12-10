# Phase 6 A 파노라마 회귀 검증

관련 이슈 #111, #112, #119. 기준 `develop@33aae3bdb2854be1a4aff4f25951231de9de2ccb`와 이 PR의 A 변경분으로 검증했다.

## 환경과 재현

Windows 11, Intel Core Ultra X7 358H / Intel Arc B390 장치, Chrome 158.0.8127.108, 데스크톱 뷰포트 1440×950. 로컬 FastAPI에 인증·Firestore 시험 대역을 연결하고, 공식 팬텀에 수식으로 생성한 턱 40단면을 등록했다. 2D는 검사 열기 클릭부터 원본 해시 확인 표시까지, MPR은 버튼 클릭부터 네 창의 레이블 표시까지의 시간이다.

```sh
cd frontend
npm ci
npm run lint:boundaries
npm test
npm run build
cd ..
uv run --locked --with playwright==1.65.2 python -m verification.dental.phase6_panorama_smoke
uv run --locked --with playwright==1.65.2 python -m verification.dental.phase6_cbct_browser <local-A-03-folder>
uv run --locked --with playwright==1.65.2 python -m verification.frontend.overlay_browser_smoke
uv run --locked python -m unittest -q tests.test_dental_auto_arch tests.test_dental_panorama tests.test_dental_wiring tests.test_architecture_boundaries tests.test_plugins_api
```

## 합성 자료 결과

| 플러그인 | Chrome 브라우저 검증 |
| --- | --- |
| 둘 다 OFF | 치과 탭 숨김. 원본 2D와 MPR/3D 표시 |
| 계측만 ON | 계측 카드 및 3D 모의 AI 상자 표시 |
| 파노라마만 ON | 자동 치열 곡선, 제어점 수동 보정, CPR, 원본 좌표 이동, 치아 번호 기록. 2D를 거쳐 MPR로 돌아온 뒤 선택점과 단면 복원 |
| 둘 다 ON | CPR에 수동 계측 상자 투영, 근원심·협설·높이 표시, 모의 AI 상자 유지 |

- 두 CPR 구성에서 API LPS와 MPR 좌표 표시의 거리 차이는 각각 0.027 mm와 0.036 mm였다. 3D 관심점 중심과 API LPS의 거리 차이는 0.2 mm 미만이었다.
- [두 플러그인 동시 실행 화면](results/phase6-a-synthetic.png)은 합성 CBCT와 모의 AI를 사용했다.
- 데스크톱에서 1~4 키로 Sagittal·Coronal·Axial·3D를 선택하고 활성 창 표시를 확인했다. WebGL 2를 끈 Chrome에서 서버 Sagittal과 검증된 원본 2D 복귀를 확인했다.
- 비대칭 팬텀에서 Sagittal A/S, Coronal R/S, Axial R/A 방향을 확인했다. 3D 해부학 방향 6종 선택, 방향키 회전, 드래그 이동, 절단 범위 초기화와 Oblique 각도 조작이 동작했다.
- MPR 왕복 전 숨긴 2D 주석은 복귀 후에도 숨겨져 있었으며, 다시 표시하자 기존 선의 위치가 유지됐다. 두 검사 비교에서 왼쪽 확대와 밝기·대비 조작은 오른쪽에 영향을 주지 않았다.
- 390×844·820×1180 Chrome 터치 에뮬레이션에서 CPR 위치 탭, 단면 표시, 치아 번호 기록 및 가로 넘침 없음을 확인했다.
- 기준 브랜치에서 첫 2D 0.13~0.31초, MPR 0.89~1.19초를 기록했다. 이 수치는 로컬 합성 데이터로 한 번씩 실행한 결과다.
- 프런트엔드 197개, 빌드와 모듈 경계 검사, 합성 주석 숨김·다시 표시·저장·재열기를 확인했다. Python 시험은 81개 중 80개 통과, 선택 의존성 시험 1개를 건너뛰었다.

## 비식별 CBCT와 별도 회귀

- 공개 ScienceDB A-01, A-02, A-03의 ROI 주변을 오프라인에서 재검증했다. A-02·A-03은 CPR을 생성했고 A-01은 자동 후보 검사를 통과하지 못해 수동 조정이 필요했다. A-02 원본에는 Frame of Reference UID가 없었다.
- A-03 원본은 820×820×505였다. 환자 식별 태그에 로컬 QA 값을 사용한 복사본 505장 전부로 2D 0.16초, MPR 12.45초를 기록했다. CPR 작업 격자는 274×274×505였다. 자동 추출, CPR 유효 마스크 100%, CPR 클릭과 MPR 표시 차이 0.031 mm 및 3D 회전 중심 오차 0.2 mm 미만을 확인했다.
- 축상 단면을 입력하고 Tab으로 이동한 직후 자동 추출을 누르면 두께 입력의 blur가 바뀌지 않은 축상 영상을 다시 요청해 첫 클릭을 막았다. 투영 두께가 달라졌을 때 축상 영상을 새로 읽도록 수정하고 실제 A-03에서 다시 검증했다.
- 다른 원본의 파노라마 아티팩트 거부, 원본 변경과 늦은 응답 무시, 범위 밖 지점 거부는 `test_plugins_api`, `test_dental_panorama`, `PanoramaSection.test.tsx`에서 확인했다.
- `develop@33aae3b`에서 기존 `mpr_orientation_smoke`는 이미 예열된 프레임의 추가 `/raw` 요청을 기다리다가 타임아웃되었다. 기존 `dental_browser_smoke`의 PNG 상자 출처 색상 검사도 실패했다. 원 화면과 다운로드 PNG의 별도 재확인이 필요하다.
- 2D 주석을 숨긴 상태에서 마우스와 Delete로 기존 선을 바꾸지 못했다. `F`를 누르면 주석이 다시 표시되며 펜이 활성화됐다. #119의 숨김 상태 단축키 잠금은 공용 뷰어에서 확인이 필요하다.
- 물리 모바일/태블릿과 JCloud 최종 배포 회귀는 미확인이다. 운영 서버의 앞선 검증은 #114와 #119의 팀 기록을 참조한다.
- GitHub Actions는 저장소 계정의 결제 또는 지출 한도 오류로 작업을 실행하지 못했다. 기준 `develop`과 PR #165에서 같은 상태를 확인했다.
