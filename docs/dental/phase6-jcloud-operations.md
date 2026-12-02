# Phase 6 JCloud 운영, 배포, 4조합 ON/OFF 및 롤백 가이드 (C6.3)

- 관련 이슈: #114 (상위 #111, 상세 설계서 #78)
- 기준 서버: `s.jedutools.io` (SSH 포트 `10203`, 웹 HTTP `http://s.jedutools.io:20203/`)
- 기준 배포 커밋: `develop@6858a1ee` (A #108, B #107, C #109 병합본) / 문서 최신 `a565469e`

---

## 1. JCloud 자원 및 디스크 실측 현황 (2026-12-03 기준)

| 항목 | 실측 결과 | 비고 |
|---|---|---|
| 루트 파일시스템 (`/dev/vda4`) | 총 4.8 GB / 사용 3.3 GB / **여유 1.6 GB (69%)** | 클린 리셋으로 약 1.1 GB 확보 완료 |
| 실행 서비스 4종 | `pacs-api`, `pacs`, `nginx`, `orthanc` 모두 `active` | systemd 관리 |
| API 헬스 체크 | `GET /api/v1/health` -> `200 OK` | `firebase_configured: true`, `orthanc_configured: true` |
| 웹 프런트엔드 | `http://s.jedutools.io:20203/` -> `200 OK` | React + Cornerstone3D + VTK.js 정적 번들 |
| Firestore 보안 규칙 | `pacs-3f4f6`에 최신 `firestore.rules` 배포 완료 | `viewer_overlays` 및 `dental_findings` 규칙 정상 동작 (`200 OK`) |

### 용량 제약에 따른 운영 결정
- 여유 디스크 1.6 GB 환경에 PyTorch/Ultralytics CPU 패키지를 추가 설치하면 디스크 부족으로 Orthanc 또는 로그 쓰기가 중단될 위험이 있습니다.
- 따라서 JCloud 실서버는 **`PACS_DENTAL_AI_MODE=precomputed`**(또는 시연용 `mock`)로 운영하고, 대용량 ML 추론 환경은 로컬/연구실 PC 또는 별도 디스크 마운트 환경에서만 실행합니다.

---

## 2. 4조합 ON/OFF 설정 매트릭스 (`/opt/pacs/.env`)

공통 계약(#103)에 따라 기본 운영값은 **둘 다 OFF**이며, 테스트 또는 시연 시 아래 4가지 조합을 `.env` 수정 후 `sudo systemctl restart pacs-api`로 전환합니다.

| 조합 | `PACS_PLUGINS` | `PACS_DENTAL_AI_MODE` | 기대 동작 |
|---|---|---|---|
| **1. 둘 다 OFF (기본값)** | *(빈 값)* | `off` | 치과 패널 숨김, 플러그인 API 직접 호출 차단, 기존 PACS Core 및 저장 기록 보존 |
| **2. 안 1만 ON** | `dental-measurement` | `mock` 또는 `precomputed` | 3D 결손 계측 카드, 수정본 추가, 사유 저장만 활성화 (파노라마 비활성) |
| **3. 안 4만 ON** | `dental-panorama` | `off` | 자동 치열 곡선 추출, CPR 재구성, MPR 이동, 치아 번호 기록만 활성화 |
| **4. 둘 다 ON** | `dental-measurement,dental-panorama` | `mock` 또는 `precomputed` | 자동 파노라마 + 치열 곡선 기준 근원심/협설/높이 축 표시 + 결손 오버레이 연동 |

### 실서버 4조합 ON/OFF 라이브 검증 결과 (2026-12-03, `s.jedutools.io`)
비인증 요청 `GET /api/v1/plugins` -> `401 Unauthorized` 차단 확인 후, 인증 토큰으로 4조합 모두 실제 `pacs-api` 재시작 및 API 응답 검증을 완료했습니다.

| 조합 | `GET /api/v1/health` | `GET /api/v1/plugins` 응답 요약 | 결과 |
|---|---|---|---|
| 1. 둘 다 OFF (`""`, `off`) | `200 ok` | `dental-measurement: false (not_configured)`, `dental-panorama: false (not_configured)`, `ai_mode: off` | PASS |
| 2. 안 1만 ON (`dental-measurement`, `mock`) | `200 ok` | `dental-measurement: true (v1)`, `dental-panorama: false (not_configured)`, `ai_mode: mock` | PASS |
| 3. 안 4만 ON (`dental-panorama`, `off`) | `200 ok` | `dental-measurement: false (not_configured)`, `dental-panorama: true (v1)`, `ai_mode: off` | PASS |
| 4. 둘 다 ON (`dental-measurement,dental-panorama`, `mock`) | `200 ok` | `dental-measurement: true (v1)`, `dental-panorama: true (v1)`, `ai_mode: mock` | PASS |

- 검증 직후 상태: 4개 서비스(`pacs-api`, `pacs`, `nginx`, `orthanc`) 모두 `active`, 루트 디스크 `69%` (1.5 GB 여유), 레거시 `app.py` import 및 `tests/test_architecture_boundaries.py` 5/5 통과 확인.

---

## 3. 배포 및 롤백 절차

### 최신 배포 (Private 저장소 번들 방식, 서버에 GitHub 토큰 미저장)
1. 로컬에서 프런트엔드 빌드(`cd frontend && npm run build`) 및 `git bundle` + `dist.tar.gz` 생성
2. `scp -P 10203`으로 `/tmp/`에 전송
3. JCloud에서 현재 `.env`와 커밋 SHA를 `/tmp/pacs_rollback_<sha>/`에 백업
4. `/opt/pacs`에서 번들 fetch 후 `git reset --hard origin/develop`, `frontend/dist` 교체, `/home/ubuntu/.local/bin/uv sync --locked`
5. `sudo systemctl restart pacs-api pacs` 실행 후 헬스 체크(`GET /api/v1/health`, `HTTP 200`, `df -h /`)

### 즉시 롤백 절차
- 현재 확보된 롤백 지점: `/tmp/pacs_rollback_e7a5281/` (이전 `.env` 및 커밋 `e7a5281`)
- 장애 발생 시 아래 순서로 복구합니다.
  1. `cp /tmp/pacs_rollback_e7a5281/.env /opt/pacs/.env`
  2. `cd /opt/pacs && git reset --hard e7a5281 && /home/ubuntu/.local/bin/uv sync --locked`
  3. `sudo systemctl restart pacs-api pacs`
  4. `systemctl is-active pacs-api pacs nginx orthanc` 및 `curl -fsS http://127.0.0.1:8000/api/v1/health` 확인
