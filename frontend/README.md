# A React PACS 프론트엔드

기준: `intergrationBCv3@5d9a79f` (API `530eda1` 및 후속 Lean 정리 포함), Issue #48, `docs/design/UI_DESIGN_SPEC.md`.
이 디렉터리는 새 웹 프론트엔드입니다. 기존 Streamlit과 B/C 모듈·API·Firestore 규칙을 변경하지 않습니다. PR 검토 후 통합하며 자동 병합·배포는 하지 않습니다.

## 실행

Node.js 24 LTS와 npm을 사용합니다. 저장소 루트의 Git 제외 `.env`에 팀이 제공한 Firebase project ID/API key를 설정합니다. 프론트는 키를 번들에 넣지 않고 `/api/v1/auth/login`을 사용합니다.

```dotenv
PACS_FIREBASE_PROJECT_ID=pacs-3f4f6
PACS_FIREBASE_API_KEY=팀에서_제공한_값
PACS_API_PROXY_TARGET=http://127.0.0.1:8000
```

```sh
cd frontend
npm ci
npm run dev
npm test
npm run build
npm audit
```

개발 주소는 `http://127.0.0.1:5173`입니다. 개발/preview 프록시만 `PACS_API_PROXY_TARGET`을 사용합니다. 배포 빌드는 `/api/v1` 동일 출처 API를 필요로 합니다. 로그인 계정은 해당 Firebase 프로젝트의 이메일/비밀번호 계정이어야 합니다. 브라우저의 Google 로그인 상태는 Firebase ID token을 대신하지 않습니다.

`deploy/nginx.example.conf`는 HTTPS에서 정적 빌드와 API를 함께 제공하는 예시입니다. 운영 DNS와 일치하는 호스트명, 발급받은 인증서, 외부 TLS 포트를 설정한 뒤 `nginx -t`로 검증합니다. API 토큰과 로그인 비밀번호는 메모리에만 보관합니다. 401은 토큰과 영상 작업 공간을 즉시 비우고, 보고서·주석 초안은 계정/프로젝트/환자/검사/시리즈/원본 해시/프레임별로 기기에 보존합니다. 명시적 로그아웃은 해당 계정의 기기 초안도 지웁니다.

## 연결한 흐름

- 환자 목록, 검사 검색/페이지, 시리즈/원본 페이지, 환자·검사 생성과 20 MB 이하 DICOM 원본 등록
- C의 원본 재열기 → SHA-256 및 환자/Study/Series/SOP 확인 → Cornerstone3D 멀티프레임 표시. SourceRef는 0부터, Cornerstone frame query는 1부터 사용
- 원본 좌표 주석·서버 계측/선 프로파일, W/L·확대·이동·회전·반전·보기 초기화. 키보드 좌표 입력 제공
- 보고서 템플릿, 소견/결론, 저장·동일 요청 재시도, 409 최신 내용 비교/명시적 재기준 설정, 저장 버전 목록/재열기/PDF
- 동일 발급 주체+환자 ID의 다른 검사 비교. 서로 다른 원본의 물리적 슬라이스 동기화는 검증하지 않아 차단. 같은 원본 프레임만 동기화
- B VTK bundle → little-endian 스칼라 검증 → vtkImageData와 실제 LPS 방향/간격. 세계 좌표 MPR/로컬 3D 회전, 임계값 표면 점 vtkPolyData, 서버 MPR/MIP/사선 2D 대체 표시
- Orthanc QIDO 페이지/STOW 업로드/C 원본 가져오기, 해결 이력·사유 기록·감사 조회, 비식별 반출의 육안 검토 안내
- frame-context의 정규 SourceRef/표시 문맥/보정을 사용한 검토 저장, B의 ROI 통계·처리 결과 PNG 및 P03 호환성 복원
- 미해결 보류 큐와 해결 이력 분리, 재연결 재시도, 서버 역할 조회와 관리자에게만 활성화되는 사유 필수 역할 변경
- Orthanc 가져오기 완료 후 인증된 WADO 원본과 C 등록 해시를 비교하고 해당 바이트를 뷰어에 직접 전달

`/reviews`의 provenance 검증은 JSON 숫자의 `1.0`과 `1` 표기도 구분합니다. `canonical-json.ts`는 frame-context 응답에서 받은 `display_mapping` 원문을 보존하고, 파싱한 객체가 현재 초안과 같은 경우에만 저장 요청에 삽입합니다. 클라이언트 보조 필드는 서버로 보내지 않습니다. B/C 계산·검증 규칙을 변경하지 않습니다.

## 아직 완료로 체크하지 않는 항목

완료/부분 구현 범위와 검증 증거를 Issue #48 및 검증 기록에 구분합니다.

1. PNG/JPEG 원본은 현재 REST 경로가 없어 기존 Streamlit을 사용합니다. 각도·타원 도구와 서로 다른 원본 사이 물리 좌표 동기화는 구현하지 않았습니다. 3D 파생 주석은 원본 프레임 보고서로 섞지 않습니다.
2. 실제 Firebase/JCloud/Orthanc 검증은 제공받은 팀 계정과 명확히 표시한 합성 CT 55장으로 수행했습니다. 임상 CT/MR 검증, 실제 사용자 역할 변경, 보류 정정의 실데이터 변경은 수행하지 않았습니다. 실제 역할 변경·보류 실패/성공 분기는 자동 시험으로 구분합니다.
3. 자유 사선 각도·교차선 이동, 방향 큐브, CT 3D 프리셋, 모든 메뉴 세부 도구 및 60fps 측정은 남아 있습니다. 서버 2D 사선은 현재 LPS 중심 45도입니다.
4. Worklist 날짜/영상 종류/이름 검색과 전체 서버 검색은 현재 API 계약이 제공하지 않습니다. 현재 페이지 검색 범위를 화면에 표시합니다. 메타데이터 누락은 미상으로 유지합니다.
5. 실제 JCloud 정적 프론트 배포, 팀원의 PR 승인 및 병합은 별도입니다. 기존 Streamlit 및 서버 설정을 자동 교체하지 않습니다.

## 재현 가능한 로컬 통합 시험

Python 의존성을 `uv sync --locked --python 3.12`로 설치한 뒤 저장소 루트에서 아래를 실행합니다. 서버는 `127.0.0.1:8781`에만 바인딩하며 B/C/FastAPI는 실제 모듈을, 인증과 Firestore는 명시적인 시험 대역을 사용합니다. 외부 Firebase 요청은 차단합니다. 55개 CT 슬라이스, 같은 환자의 두 번째 검사/4프레임 원본, 영상 없는 검사를 준비합니다.

```sh
uv run python verification/frontend_preview.py
```

다른 터미널에서 환경 변수 `PACS_FIREBASE_PROJECT_ID=pacs-test`, `PACS_API_PROXY_TARGET=http://127.0.0.1:8781`을 설정한 뒤 `npm run dev -- --mode qa` 또는 `npm run build -- --mode qa && npm run preview`를 실행합니다. 시험 계정은 `owner@example.com / pacs-local-only`입니다. 이 계정은 실제 Firebase 계정이 아니며 프로덕션 앱에는 시험 로그인 경로가 없습니다.

검증 기록과 캡처: `verification/frontend/20261124/`.

실서버 재현 스크립트는 `verification/frontend/live_check.py`와 `live-js-check.mjs`입니다. 자격 증명은 프로세스 환경 변수로만 받습니다. Python 스크립트는 `--allow-server-writes` 명시 시 합성 검사·원본·검토·보고서를 생성하며, 운영 데이터 삭제·역할 변경·보안 규칙 배포는 하지 않습니다. 비밀번호/토큰을 명령 파일이나 검증 결과에 기록하지 마세요.
