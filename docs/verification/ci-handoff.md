# PACS CI 인수인계 — 개발자 및 AI 에이전트

관련 이슈: #73, #75, #78. 기존 develop의 웹·Streamlit 검증을 유지하며 push 시 품질 검증을 추가한다. JCloud 배포 및 실제 의료 영상 사용은 별도 실기기/승인 검증이다.

## 먼저 읽을 곳
- .github/workflows/pacs-web-ci.yml: 모든 브랜치 push, develop PR. Vitest, TypeScript 포함 build, Playwright Chromium 합성 DICOM 주석 저장/재열기, npm audit, Python unittest 및 branch coverage.
- .github/workflows/streamlit-ci.yml: 기존 main/develop push 및 Streamlit 검증 유지.
- .github/workflows/pacs-quality-ci.yml: Ruff, Pyright, Bandit, pip-audit.
- .github/workflows/pacs-property-ci.yml: Hypothesis 좌표계 경계/속성 시험.
- verification/quality/test_volume_affine_properties.py: 합성 볼륨, 방향·간격·원점 및 인덱스 ↔ LPS 검증.

## CI 단계와 의미
| 도구 | 상태 |
|---|---|
| Ruff | 전체 심각 오류 E9/F63/F7/F82 차단, 전체 기본 규칙 결과는 기준선 보고서 |
| Pyright | 기존 Core 타입 오류는 기준선 보고서; 신규 plugins 디렉터리가 생기면 차단 |
| unittest / Vitest / Playwright | 실패 시 해당 job 실패 |
| Coverage.py | 보고서 생성 필수; 기존 측정 기준선 확보 후 팀이 최저 기준 합의 |
| Bandit / pip-audit | 결과 보고, 보안 검토 권장; 보고서 누락·도구 실행 오류는 확인 |
| Hypothesis | 실제 합성 affine property test 실패 시 차단 |

Ruff/Pyright 기존 레거시 전역 오류를 한 번에 수정하지 않는다. 기준선 도입 이후 신규 오류 차단 및 전체 타입 정리 계획은 #75와 협의한다. 플러그인 경로가 변경되면 mandatory scope도 같이 갱신한다. GitHub Rulesets/branch protection의 Required checks 지정은 별도 관리자 확인 사항이며 CI 파일만으로 병합 금지는 보장되지 않는다.

## AI 및 팀원 작업 순서
1. #78의 설계 및 #73/#75 선행 계약 읽기. git status / 현재 브랜치 / 최신 develop 확인. 강제 push 금지.
2. 작업 영역은 A(데이터·AI 검출), B(계측·CPR), C(특화 통합), 전통 PACS 개선·패치 1개, 총 4개 작업 브랜치. develop은 통합 기준. 실제 브랜치명 팀 확인. 공통 계약 변경은 C와 Core 및 A/B 담당자가 합의한 작은 커밋으로 분리.
3. 변경 모듈의 단위시험 먼저 실행하고 관련 계약/엣지케이스 추가. 원본 DICOM/환자 정보/키를 CI 또는 Git에 올리지 않는다.
4. Push 후 Actions에서 커밋 SHA와 job 결론 확인. 실패 job의 실패 step과 해당 오류만 읽고 수정한다. 긴 성공 로그 전체를 AI에 입력하지 않는다.
5. Artifacts의 Ruff/Pyright/Coverage/Bandit/pip-audit JSON을 필요한 파일/규칙만 필터링한다. CI 요약은 성공/실패, 오류 코드, 파일/행, 재현 명령과 다음 작업만 남긴다. 검사 미실행/스킵을 성공으로 표현하지 않는다.
6. PR 전에 최신 develop 반영 및 동일 검증. merge conflict 자동 무시/덮어쓰기 금지. 병합 후 develop Actions 확인. JCloud의 실제 브라우저/저장/복원 및 부하 검증은 #73/#75와 연계한다.

## 로컬 재현 (Linux / Git Bash 기준; uv 환경)
```sh
uv sync --locked --python 3.12
uv run --no-sync python -m unittest discover -q
uvx --python 3.12 --from ruff==0.11.13 ruff check --select E9,F63,F7,F82 .
uv run --locked --python 3.12 --with hypothesis==6.135.2 python -m unittest discover -s verification/quality -p 'test_*.py' -v
uv run --locked --python 3.12 --with coverage==7.8.2 python -m coverage run --branch --source=. -m unittest discover -q
```
Windows PowerShell의 pyright interpreter 경로는 .venv/Scripts/python.exe 사용. 웹 검증은 frontend에서 npm ci, npm test, npm run build, 루트에서 기존 Playwright smoke 실행. 검사 도구 버전은 workflow에 고정하며 uv.lock을 임의 변경하지 않는다.

## 추후 테스트 추가 (미구현)
- ROI: RAS/LPS, 회전 박스, NaN/Inf/음수, 비직교 축, UID/원본 불일치.
- CPR: 중복 곡선점, 극단 간격, 범위 밖, 두꺼운 slab의 깊이 모호성, 2D-3D 왕복.
- 플러그인: 4가지 ON/OFF, AI 모델 누락/버전 불일치, 잘못된 JSON, 요청 취소/늦은 응답, 다른 환자 접근 차단.
- 저장: 동시 저장 409, 재시도 멱등성, 초안 보존, 재열기.
- JCloud: 조회와 분석 동시 실행, 자원 한도, iPad Safari/Android Chrome. CI 합성 테스트가 실제 임상 검증을 대체하지 않는다.

## 보고 형식
- commit / branch / issue
- 변경 파일 및 이유 (짧게)
- 실패한 검사: rule/test, file:line, 재현 명령, 핵심 오류 1~3줄
- 실행한 검사 및 결과 링크, 미검증 사항
