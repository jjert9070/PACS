# PACS JCloud 하드웨어 토폴로지 및 운영 설계

서버 간 WADO-RS 실측 추가: 2026-12-10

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
        Pilot["임시 Orthanc\n(전송 실험용)"]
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
    WorkerApp -.->|"실험 경로: TCP + TLS 1.3 + WADO-RS"| Pilot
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

### 두 서버 간 TCP, TLS 1.3 및 WADO-RS 실측

고용량 서버가 내부망으로 웹서버의 임시 Orthanc에 접속해 시리즈 전체를 WADO-RS로 받았습니다. 실험 경로는 TCP와 TLS 1.3 위의 HTTP/1.x입니다. 요청마다 새 TCP와 TLS 연결을 열고 Orthanc의 DICOM 멀티파트 응답을 마지막 바이트까지 받는 시간을 쟀습니다. 원본과의 대조는 수신 뒤 별도로 수행했습니다.

Linux 기본 자동 조절과 테스트 소켓에만 적용한 유효 수신 버퍼 2 MiB를 비교했습니다. 조건마다 6번씩 측정하고 두 조건의 순서를 번갈아 바꿨습니다. 시리즈별 첫 요청은 워밍업으로 처리했습니다. 각 응답은 DICOM 개수, Study/Series/SOP Instance UID와 원본 파일 SHA-256을 모두 대조했습니다.

| 시리즈 | DICOM 객체 / 프레임 | 응답 (MiB) | 자동 조절 중앙값 (초) | 2 MiB 중앙값 (초) | 2 MiB가 빠른 쌍 |
|---|---:|---:|---:|---:|---:|
| N09 치과 CBCT | 510 / 510 | 255.824 | 1.1004 | 1.0801 | 3/6 |
| 복부 CT | 950 / 950 | 476.794 | 2.4219 | 2.5910 | 1/6 |
| 흉부 CT | 396 / 396 | 198.936 | 0.8710 | 0.8450 | 3/6 |
| JPEG 압축 컬러 초음파 | 1 / 120 | 5.860 | 0.1161 | 0.1132 | 4/6 |

자료 출처는 [ScienceDB N09](https://doi.org/10.57760/sciencedb.26465), [TCIA CT Colonography](https://www.cancerimagingarchive.net/collection/ct-colonography/), [TCIA Low Dose CT Image and Projection Data](https://www.cancerimagingarchive.net/collection/ldct-and-projection-data/), [pydicom 컬러 초음파 예제](https://github.com/pydicom/pydicom-data/blob/master/data_store/data/color3d_jpeg_baseline.dcm)입니다. 흉부 CT는 이 컬렉션의 통상 선량 재구성 영상입니다.

추가 시험에서는 자동 조절과 1, 2, 4 MiB 고정을 조건당 4회 비교했습니다. 각 조건이 첫 번째부터 네 번째 위치에 한 번씩 오도록 순서를 돌렸습니다.

| 추가 시험 | 자동 조절 (초) | 1 MiB (초) | 2 MiB (초) | 4 MiB (초) |
|---|---:|---:|---:|---:|
| 복부 CT, 950장 | 2.2151 | 2.1802 | 2.0883 | 2.1454 |
| 흉부 CT, 396장 | 0.8709 | 1.0075 | 0.8462 | 0.8536 |
| 컬러 초음파, 120프레임 | 0.1207 | 0.1259 | 0.1258 | 0.1217 |

기존 치과 CBCT 기록을 합쳐 워밍업을 제외한 96개 응답에서 원본과 모두 일치했습니다. 2 MiB는 추가 시험의 두 CT에서 가장 짧은 중앙값을 보였지만, 복부 CT의 첫 비교에서는 자동 조절보다 7.0% 느렸고 추가 시험에서는 5.7% 빨랐습니다. 1 MiB는 흉부 CT에서 15.7% 느렸으며 4 MiB도 모든 자료에서 빨라지지는 않았습니다. 현재 운영 기준은 Linux의 TCP 수신 버퍼 자동 조절입니다.

서버 간 실험은 브라우저의 HTTP/2 요청 동시성 `W`와 별개입니다. Linux의 자동 수신 버퍼 상한은 두 서버 모두 6 MiB이며, TCP 헤더의 광고 윈도 크기는 연결 상태에 따라 달라집니다. 이 실험의 시간에는 3D 볼륨 생성, 브라우저 렌더링, AI 추론이 포함되지 않습니다. 임시 Orthanc와 실험용 방화벽 규칙은 시험을 마친 뒤 제거했습니다.
