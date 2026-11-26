# JCloud 배포 및 실서버 검증 운영 가이드 (C-D07, C-T03, 설계서 16.3)

## 1. 전북대 JCloud VM 사전 준비

1. Ubuntu 22.04/24.04 인스턴스에 Python 3.12+와 `uv` 설치
2. 애플리케이션 코드와 영구 데이터 경로 분리:
   - 앱 경로: `/opt/pacs`
   - 영구 데이터 경로: `/var/lib/pacs-data` (`chmod 700`)
   - 백업 아카이브 경로: `/var/backups/pacs` (`chmod 700`)
3. 환경변수 주입 (`.env` 파일은 절대 Git 커밋 금지):
   ```bash
   cp /opt/pacs/deploy/jcloud/.env.example /opt/pacs/.env
   chmod 600 /opt/pacs/.env
   ```
4. 의존성 동기화 (`uv.lock` 고정 버전 그대로 설치):
   ```bash
   cd /opt/pacs && uv sync --frozen
   ```

## 2. 실행 및 Reverse Proxy 구성

- 직접 실행 테스트:
  ```bash
  /opt/pacs/deploy/jcloud/run_pacs.sh
  ```
- 운영 환경에서는 `127.0.0.1:8501`에 바인딩하고 Nginx TLS 리버스 프록시(WebSocket `/_stcore/stream` 포함)로 외부 HTTPS만 허용합니다.
- systemd 서비스 예시 (`/etc/systemd/system/pacs.service`):
  ```ini
  [Unit]
  Description=PACS Streamlit Application
  After=network-online.target

  [Service]
  Type=simple
  User=pacs
  WorkingDirectory=/opt/pacs
  ExecStart=/opt/pacs/deploy/jcloud/run_pacs.sh
  Restart=on-failure
  RestartSec=5

  [Install]
  WantedBy=multi-user.target
  ```

## 3. 백업 및 별도 환경 복구 확인 절차

1. 백업 생성 (원본/결과 파일 + SQLite 일관성 백업 + SHA-256 체크섬):
   ```bash
   PACS_DATA_DIR=/var/lib/pacs-data PACS_BACKUP_DIR=/var/backups/pacs \
     /opt/pacs/deploy/jcloud/backup_and_restore.sh backup
   ```
2. 격리된 임시 디렉터리에서 SHA-256 해시, SQLite `PRAGMA integrity_check`, 재시도 기록이 참조하는 원본의 존재 여부를 확인합니다.
   ```bash
   /opt/pacs/deploy/jcloud/backup_and_restore.sh verify-restore \
     /var/backups/pacs/pacs-backup-YYYYMMDDTHHMMSSZ-RUN_ID.tar.gz
   ```
3. 별도 테스트 VM 또는 임시 `PACS_DATA_DIR`로 앱을 기동해 기존 등록 DICOM, 검토 기록, 보고서 스냅샷이 정상 재열기되는지 확인합니다.

## 4. 실서버 Firebase 규칙 및 동시 충돌 검증 (`C-T03`, `C33`, `C34`, `AT15`)

`firestore.rules`를 실제 Firebase 프로젝트에 배포한 뒤, 두 개의 테스트 계정(Owner A, Other User B)을 환경변수로 지정해 [verify_live_firebase_rules.py](file:///c:/Users/admin/Desktop/PACS/experiments/verify_live_firebase_rules.py)를 실행합니다.

```bash
export FIREBASE_PROJECT_ID=...
export FIREBASE_WEB_API_KEY=...
export PACS_TEST_OWNER_EMAIL=...
export PACS_TEST_OWNER_PASSWORD=...
export PACS_TEST_OTHER_EMAIL=...
export PACS_TEST_OTHER_PASSWORD=...
uv run python experiments/verify_live_firebase_rules.py
```

검증 항목:
1. 비로그인(토큰 없음) 읽기/쓰기 거절 (`401`/`403`)
2. 타인 계정(Other User B)의 Owner A 문서 읽기/쓰기 거절 (`403`)
3. 본인 계정(Owner A)의 `review_records` 및 `reports` 생성/재열기 성공
4. 두 독립 세션이 같은 `expected_version`으로 동시 수정할 때 하나만 성공하고 다른 하나는 `conflict` (`stale_version`)로 차단되는지 확인
