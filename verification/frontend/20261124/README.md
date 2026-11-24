# A 웹 프론트엔드 검증 — 2026-11-24

기준 BC: `5d9a79f` (API `530eda1` 이후 변경은 Lean 정리 추가만 해당). A 브랜치: `feature/A-report-multiframe-ui`. 기존 B/C/Python/Firestore 규칙 수정 없음. 이 문서의 합성 자료는 임상 영상이 아닙니다.

## 자동 시험

- Python 3.12 전체 회귀: `python -m unittest discover -q` — **646/646 통과**, 실패/오류/건너뜀 0. `python-regression.log` 참고.
- React/API/model: `npm test` — **71/71 통과**. 인증 만료, 계정/환자/원본/프레임 격리, 동결 요청 재시도, 저장 단조 버전, 충돌 초안, 좌표/방향, 역할 신뢰, 미완료 보류 재시도, 정규화된 QIDO 응답·WADO 해시 불일치·TCP/QIDO 상태 분리 포함.
- TypeScript 검사 및 프로덕션 빌드 통과. npm audit 취약점 0건. 영상 라이브러리 대형 청크 경고는 남아 있습니다.
- UI 단위 시험의 인증·API·GPU는 시험 대역입니다. 역할 변경 및 보류 정정의 성공/실패 시험도 시험 대역이며 실제 사용자 권한을 바꾸지 않았습니다.

## 실제 Firebase / JCloud / Orthanc API

`live-result.json`: 제공받은 팀 계정의 서버 역할은 `viewer`. 합성 CT **55장**을 STOW → WADO → C 저장소 가져오기, C 원본과 SHA-256 일치, 2페이지 목록, B 정규 문맥/보정, mm/HU 계측, ROI 처리 저장/복원, 보고서 saved/reused/Rev 증가/409 및 Rev1 PDF, VTK 55슬라이스/표면 37,906점/마지막 단면 fallback, 비식별 반출 원본 보존·감사, 보류/해결 이력 분리를 확인했습니다.

합성 환자 `A-WEB-QA-20261124-2d2fd295`, 발급 주체 `PACS-A-WEB-QA`. 테스트 스크립트는 합성임을 표시한 새 자료만 생성합니다. 자격 증명은 결과·커밋에 포함하지 않습니다.

`wire-json-result.json`: Python `1.0`을 JS가 `1`로 직렬화하면 정규 provenance 저장이 422가 되는 현상을 재현했습니다. `live-js-result.json`: 실제 A의 `encodeRequest`를 사용해 숫자 표기를 보존한 저장·동일 요청 reused·PNG 복원을 통과했습니다. B/C 검증을 약화하지 않았습니다.

## Chrome 직접 확인

- 실제 팀 Firebase 로그인 → 합성 검사 → Cornerstone3D WebGL 2 원본 표시.
- 키보드 Enter/Space로 조회/ROI 적용/검토 저장/재열기, 검토 Rev1, 저장 당시 결과와 P03 supported/same, ROI 통계 구분을 확인했습니다.
- `live-review-restored-1600x960.jpg`: 실제 서버에 저장했다 복원한 결과와 원본 비교. 이름·환자 ID는 합성입니다.
- 프로덕션 빌드에서도 실제 로그인·원본 WebGL 2 디코딩·저장 검토 복원 및 원본/처리 비교를 확인했습니다. 해당 탭의 console error 0건.
- `production-review-{1920x1080,1600x960,1440x900}.jpg`: 세 해상도에서 가로 문서 넘침 없이 표시. `live-mpr-volume-*.jpg`는 실제 55장 볼륨의 세 단면과 3D 표시입니다. MPR 별도 탭의 실제 캡처 크기는 1600×960 및 1088×960입니다.
- `production-mobile-390.jpg`: 390px에서 원본/결과를 세로 배치. `production-report-zoom200.jpg`: 실제 Chrome 확대 표시 200%, 유효 폭 390px에서 보고서 입력·Tab 이동·저장 컨트롤 접근을 확인했습니다. Chrome 배율은 검수 후 원복했습니다.
- 실제 서버 역할 viewer 조회와 역할 변경 폼 비활성화, 미해결 보류/완료 이력 분리, 인쇄용 PDF를 Chrome PDF 뷰어에서 열고 Non-Diagnostic 고지·저장 버전·원본 식별 정보까지 확인했습니다. 인쇄 작업은 실행하지 않았습니다.
- `live-wado-open-1088x960.jpg`: 실제 Orthanc QIDO → 발급 주체 명시 → C 가져오기 → WADO 원본 SHA-256 일치 확인 → 해당 바이트의 WebGL 2 표시를 확인했습니다. 원본 API 반환은 DICOM 태그 JSON이 아닌 정규화 필드이며 자동 시험도 같은 형식을 사용합니다.
- `production-orthanc-stages.jpg`: 최종 프로덕션 빌드에서 TCP/QIDO 정상 단계를 나누어 표시하고 실제 검사 UID를 조회했습니다. Esc로 모달 닫기 및 검사 열기도 확인했습니다.
- `production-mobile-controls-390.jpg`: 최종 프로덕션 빌드의 390px 화면에서 키보드로 확대 150%, W/L 41/400, 90도 회전과 좌우 반전을 조작했습니다. 원본 프레임/좌표 식별 정보와 분리된 보기 설정입니다.

## PR / 체크리스트 반영

- PR: [#56](https://github.com/jjert9070/PACS/pull/56), 검토 요청 `jjert9070`, 병합 없음.
- 코드 커밋 `14ed326`의 [GitHub CI](https://github.com/jjert9070/PACS/actions/runs/45449105526): web / regression success.
- [Issue #48 검증 댓글](https://github.com/jjert9070/PACS/issues/48#issuecomment-7139528697): 보완 API 4종 모두 연결, 전체 26개 항목 체크. 실제 권한 변경/보류 정정은 시험 대역으로 검증했음을 구분했습니다.
- A-A11Y01 전수 Tab 경로는 추가 직접 검수 중 브라우저 제어 도구가 중단되어 미완료로 유지합니다. 이 중단을 전체 접근성 검수 통과로 기록하지 않습니다. Enter/Space/방향키, Esc, 일부 Tab 이동은 직접 확인한 범위입니다.
- `login-1600.jpg`, `worklist-1600.jpg`, `measurement-1600.jpg`는 **로컬 인증/Firestore 시험 대역**에서 실제 B/C 모듈과 연결한 초기 검수입니다. 실서버 증거와 구분합니다.

## 미완료 / 인수 범위

실제 임상 CT/MR, 실제 관리자 역할 변경, 실제 보류 정정, 60fps 측정 및 disable-webgl 실행, JCloud 정적 프론트 배포와 팀원 승인은 완료로 주장하지 않습니다. 자유 사선/방향 큐브/모든 상세 메뉴/전체 UI 시안 일치는 아직 남아 있습니다. Issue #48의 항목을 전부 완료 처리하지 않습니다. PR은 검토 대기하며 병합하지 않습니다.
