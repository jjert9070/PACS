import { Dialog } from "../../shared/ui";

export function Help({ onClose }: { onClose: () => void }) {
  return (
    <Dialog title="조작 안내와 연결 상태" onClose={onClose}>
      <h3>2D 뷰어 단축키 (한글 입력기 IME 지원)</h3>
      <p>
        Q/V/Esc 선택 모드 (취소 및 선택 해제), W 밝기 및 대비(W/L), E/Z 확대, R/P 이동,
        O 회전, L 선 길이, B 양방향 RECIST, U HU 스팟 프로브, Y 다각형 ROI, D 자유곡선 ROI,
        N 꺾은선 길이, A 각도기, C Cobb 각도, K 심흉비, H 선 프로파일, G 화살표, F 펜,
        T 메모, M 돋보기, X 지우개, I 명암 반전, 0 보기 초기화, Delete 선택 객체 삭제,
        Ctrl+Z 실행 취소, Ctrl+Y 다시 실행, Shift+H 전체 주석 숨김, Space Cine 재생,
        PageUp/PageDown 또는 [/] 슬라이스 이동, Home/End 처음 및 끝 슬라이스,
        1~4 CT 프리셋, ? 단축키 안내
      </p>
      <h3>MPR 및 3D 뷰어 단축키</h3>
      <p>
        1 Sagittal, 2 Coronal, 3 Axial, 4 3D Volume 활성 패인 선택.
        MPR 단면 선택 시 Q W/L, W 확대, E 이동, R/0 초기화.
        3D Volume 선택 시 Q 회전, W 확대, E 이동, R 전체 맞춤, 0 시점 초기화.
        3D 영역에 포커스가 있을 때 방향키로 회전, +/-로 확대 및 축소, Home으로 전체 맞춤을 실행합니다.
      </p>
      <h3>마우스 조작</h3>
      <p>
        짧은 우클릭 빠른 도구 메뉴, 우클릭 드래그 W/L 조절,
        가운데 버튼 또는 Shift+좌클릭 드래그 이동(Pan), 가운데 버튼 더블클릭 보기 초기화,
        휠 슬라이스 이동 (단일 프레임 또는 Ctrl+휠 확대 및 축소). 입력란에서는 단축키가 실행되지 않으며 Esc로 이 창을 닫습니다.
      </p>
      <h3>지원 범위</h3>
      <p>
        원본 DICOM, 멀티프레임, 보고서와 PDF, 서버 계측, MPR/3D, Orthanc 연결을
        제공합니다. 검토 및 처리 탭에서 B 서버의 ROI 통계와 처리 결과를 저장하고
        복원합니다. 보류 해결 이력과 역할 관리는 서버가 확인한 목록과 권한을
        사용합니다.
      </p>
      <h3>교육용 고지</h3>
      <p>
        의료기기로 검증되지 않았습니다. 환자 정보와 좌표 및 원본 식별자를 확인하고,
        미확인 물리 단위는 임의로 해석하지 마세요.
      </p>
      <p>
        <a href={`${import.meta.env.BASE_URL}third-party-notices.txt`} target="_blank" rel="noreferrer">
          오픈소스 라이선스 및 저작권 고지 (새 탭)
        </a>
      </p>
    </Dialog>
  );
}

export function Profile({ data }: { data: any }) {
  const values: number[] = data.values || [];
  const low = values.length ? Math.min(...values) : 0,
    high = values.length ? Math.max(...values) : 0,
    range = high - low || 1;
  const fmtNum = (v: unknown) =>
    typeof v === "number" && Number.isFinite(v)
      ? String(Math.round(v * 100) / 100)
      : String(v ?? "-");
  return (
    <section aria-label="B 선 프로파일">
      <h3>선 프로파일 · {data.unit}</h3>
      <p>
        최소 {fmtNum(data.minimum)} · 최대 {fmtNum(data.maximum)} · 평균 {fmtNum(data.mean)}
      </p>
      <svg
        viewBox="0 0 240 100"
        role="img"
        aria-label={`${values.length}개 샘플의 원본 값 그래프`}
      >
        <polyline
          fill="none"
          stroke="#38bdf8"
          strokeWidth="1"
          points={values
            .map(
              (v, i) =>
                `${(i / Math.max(1, values.length - 1)) * 238 + 1},${98 - ((v - low) / range) * 96}`,
            )
            .join(" ")}
        />
      </svg>
      <details>
        <summary>실제 샘플 값 / provenance</summary>
        <pre>{JSON.stringify(data, null, 2)}</pre>
      </details>
    </section>
  );
}
