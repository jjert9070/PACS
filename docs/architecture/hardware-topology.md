# PACS JCloud 하드웨어 토폴로지 및 운영 설계

최종 확인일: 2026-12-08

본 문서는 JCloud 환경에서 웹 PACS 운영 서버와 고용량 AI 추론 및 검증 서버를 분리 구성한 하드웨어 토폴로지, 디스크 배치, 네트워크 포트 보안 정책, 유지보수 전략을 기록합니다.

## 1. 전체 토폴로지

```mermaid
flowchart LR
    User["사용자 브라우저\n(Chrome / React PACS)"]
    FB["Firebase\n(Auth, Firestore)"]

    subgraph WEB["운영 웹서버: 202446129-pacs (4 vCPU, 4 GiB RAM, 20 GiB)"]
        Nginx["Nginx\n(정적 웹 및 /api 프록시)"]
        API["FastAPI 백엔드\n(인증, 2D 조회, precomputed 서빙)"]
        Orthanc["Orthanc DICOMweb\n(127.0.0.1:8042)"]
    end

    subgraph WORKER["고용량 처리 서버: 202446129 (16 vCPU, 32 GiB RAM)"]
        WorkerApp["연산 및 추론 환경\n(YOLO-World, PyTorch CPU,\n대용량 검증 및 회귀 테스트)"]
        Root20["루트 디스크 20 GiB\n(OS, /opt/pacs-worker, .venv)"]
        Data10["데이터 디스크 10 GiB\n(/mnt/pacs-media)\ndatasets, predictions, backups"]
    end

    User -->|"HTTPS / HTTP/2 (https://s.jedutools.io:23042/)"| Nginx
    User -->|"로그인"| FB
    Nginx --> API
    API -->|"토큰 검증 및 메타데이터"| FB
    API <-->|"DICOMweb"| Orthanc

    WorkerApp -->|"사전 예측 JSON 배포\n(PACS_DENTAL_PREDICTION_DIR)"| API
    WorkerApp -.->|"실행 환경 및 코드"| Root20
    WorkerApp <-->|"데이터셋, 결과, 백업"| Data10
```

## 2. 인스턴스 사양 및 역할 분리

| 구분 | 운영 웹서버 (`202446129-pacs`) | 고용량 처리 서버 (`202446129`) |
|---|---|---|
| **인스턴스 ID** | `092c5dbc-aff7-45e1-8fb8-b17365e2cdb6` | `9b84c912-df82-4052-8070-38678a48e708` |
| **SSH 접속** | `s.jedutools.io:13042` (`ubuntu`) | `s.jedutools.io:10203` (`ubuntu`) |
| **웹 접속 주소** | `https://s.jedutools.io:23042/` (HTTP/2, `http://` 자동 301 리다이렉트) | 외부 웹 미노출 (SSH 전용) |
| **CPU 및 메모리** | `4 vCPU`, `4 GiB RAM` | `16 vCPU`, `32 GiB RAM` |
| **디스크 구성** | 루트 `/dev/vda4` `20 GiB` (여유 약 `13 GiB`) | 루트 `/dev/vda4` `20 GiB` (여유 약 `13 GiB`) + 데이터 `/dev/vdb` `10 GiB` (`/mnt/pacs-media`, 여유 `9.3 GiB`) |
| **주요 역할** | Nginx, React 정적 파일, FastAPI(`precomputed`), Orthanc DICOMweb, 활성 검사 저장 | PyTorch(`2.15.0+cpu`) 및 Ultralytics(`8.4.229`) 기반 사전 추론 JSON 생성, 대용량 테스트, 백업 보관 |

## 3. 데이터 저장 및 백업 정책

1. **활성 운영 데이터 (`202446129-pacs` 루트 `20 GiB`)**
   - 브라우저에서 즉시 조회하는 DICOM 원본(Orthanc), SQLite 메타데이터, 사전 예측(`precomputed`) JSON을 웹서버와 같은 머신에 둡니다.
   - 네트워크 마운트(NFS 등)를 피함으로써 지연과 한쪽 장애 전파 위험을 제거했습니다.
2. **백업, 대용량 데이터셋 및 추론 산출물 (`202446129` `/mnt/pacs-media` `10 GiB`)**
   - 독립 `SSD-T1` 볼륨(`pacs`, `/dev/vdb`, `ext4`, UUID 기반 `/etc/fstab` 마운트) 아래에 `datasets`, `predictions`, `backups` 디렉터리를 분리했습니다.
   - 인스턴스 교체 시에도 독립 볼륨을 분리 및 재연결해 백업과 데이터셋을 보존할 수 있습니다.

## 4. 네트워크 포트 및 방화벽(`ufw`) 정책

두 인스턴스 모두 `ufw` 기본 수신 차단(`default deny incoming`)을 활성화했습니다.

| 서버 | 허용 포트 | 외부 차단 대상 |
|---|---|---|
| **운영 웹서버 (`202446129-pacs`)** | `7777/tcp` (SSH), `80/tcp` (Nginx), `8080/tcp` (Nginx 보조) | Orthanc(`8042`, `4242`), 레거시 Streamlit(`8501`), FastAPI(`8000`, `127.0.0.1` 바인딩) |
| **고용량 처리 서버 (`202446129`)** | `7777/tcp` (SSH) | 그 외 모든 인바운드 포트 차단 |

### Nginx HTTP/2, TLS, 보안 헤더 및 캐시 정책 (`202446129-pacs`)
- **전송 계층(HTTP/2 및 TLS)**: `listen 80 ssl http2 default_server;`로 자체 서명 X.509 인증서(`CN=s.jedutools.io`, SAN 포함) 위에서 `TLSv1.2`/`TLSv1.3` 및 `ALPN h2` 협상을 활성화했습니다. 평문 HTTP 요청은 `error_page 497 =301 https://$http_host$request_uri;`로 자동 리다이렉트하며, 기존 HTTP/1.1 설정은 `/etc/nginx/sites-available/pacs.bak.http11`에 보관합니다.
- **대용량 스트리밍 보호**: `/api/v1/studies/.../vtk-bundle` 전용 블록(`proxy_read_timeout 420s`, `proxy_send_timeout 420s`, `proxy_buffering off`)과 치과 AI 분석 420초 타임아웃을 적용했습니다.
- 전역 보안 헤더(`/etc/nginx/snippets/pacs-security-headers.conf`): `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`
- 숨김 점파일(`/.env`, `/.git` 등): `location ~ /\. { return 404; }`로 직접 차단
- 캐시 정책: `index.html`과 `/api/`는 `Cache-Control: no-store`, 해시 정적 자산(`/assets/`)은 `Cache-Control: public, max-age=31536000, immutable` 적용

## 5. 성능 실측 및 설계 근거

- **3D VTK 직렬화 (`255x512x512` 볼륨, `volume_to_vtk_image_data`)**:
  - `4 vCPU (202446129-pacs)`: `1.34초`
  - `16 vCPU (202446129)`: `1.59초`
  - 단일 스레드 직렬화 구간은 코어 수보다 단일 코어 성능에 의존하므로, 웹 뷰어 응답은 `202446129-pacs` 단독으로 처리하고 `16 vCPU`는 다중 슬라이스 AI 추론과 전체 회귀 테스트에 집중합니다.
- **라이브 웹 및 파노라마 검증 (`202446129-pacs`, N09 255장)**:
  - 첫 페이지 2D 로드 `2.95초`, 라이브 MPR/3D 준비 `14.06초`, 파노라마 CPR(`313x133`) `7.11초`, MPR/3D LPS 좌표 일치 통과
- **HTTP/2 + AIMD 가변 윈도우 Selective Repeat 실측 (`202446129-pacs`, 24개 실제 CT 프레임)**:
  - `W = 2`: `18.35초` (`1.31 req/s`), `W = 4`: `10.08초` (`2.38 req/s`), `W = 6`: `7.51초` (`3.20 req/s`), `W = 8`: `6.05초` (`3.96 req/s`), `W = 10`: `5.52초` (`4.35 req/s`), **`W = 12` (최적점)**: **`4.44초` (`5.41 req/s`, `p95 2331ms`, 오류 0건)**, `W = 16`: `4.26초` (`5.64 req/s`, `p95 2539ms`로 수확 체감)
  - 50프레임 동시 스트레스(`W = 12`): 50/50 `HTTP/2 200`, `8.99초` (`5.56 req/s`), 오류 0건
  - 업로드(`Register.tsx`)는 `initial = 4`, `min = 1`, `max = 12`, 썸네일 다운로드(`SourcePicker.tsx`)는 `initial = 4`, `min = 1`, `max = 10`으로 AIMD 가변 윈도우를 운용합니다.
- **유지보수성**:
  - 운영 웹서버와 무거운 AI 런타임(`torch`, `ultralytics`)을 물리적으로 분리하여 의존성 충돌을 막고, `202446129`가 작업 중이거나 중지되어도 웹 PACS 서비스는 중단 없이 동작합니다.
