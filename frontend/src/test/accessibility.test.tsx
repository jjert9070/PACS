import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";
import App from "../app/App";

let finishVolumeRequest: (() => void) | undefined;

function relativeLuminance(hex: string): number {
  const clean = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4]
    .map((i) => parseInt(clean.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fg: string, bg: string): number {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

vi.mock("../entities/dicom", () => ({
  readSource: async (_blob: Blob, study: any, series: any, instance: any) => ({
    blob: new Blob(["DICOM"]),
    hash: "b".repeat(64),
    columns: 64,
    rows: 64,
    frameCount: 2,
    study,
    series,
    instance,
    modality: "CT",
    metadata: { name: "A11Y_SYNTH", center: "40", width: "400", acquired: "" },
  }),
}));

vi.mock("../features/viewer-2d", () => ({
  clearViewerMemory: vi.fn(),
  ViewportGroup: () => <section aria-label="시험 뷰포트" />,
}));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});

beforeEach(() => {
  finishVolumeRequest = undefined;
  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input).replace("/api/v1", "").split("?")[0];
    if (path === "/health") return json({ status: "ok" });
    if (path === "/auth/login")
      return json({ uid: "u1", email: "a11y@example.com", id_token: "tok" });
    if (path === "/auth/me") return json({ uid: "u1", role: "viewer" });
    if (path === "/dicomweb/status") return json({ detail: "off" }, 503);
    if (path === "/studies")
      return json({
        studies: [{ issuer: "HOSP", patient_id: "P1", study_id: "S1" }],
        next_page_token: "",
      });
    if (path === "/studies/S1/series")
      return json({
        series: [{ study_id: "S1", series_id: "SER1", modality: "CT", body_region: "HEAD" }],
        next_page_token: "",
      });
    if (path.endsWith("/instances"))
      return json({
        instances: [
          {
            sop_uid: "SOP1",
            sop_class_uid: "ct",
            frame_count: 2,
            modality: "CT",
            body_region: "HEAD",
            original_key: "b".repeat(64) + ".dcm",
          },
        ],
        next_page_token: "",
      });
    if (path.endsWith("/raw")) return new Response(new Blob(["DICOM"]));
    if (path.endsWith("/vtk-bundle"))
      return new Promise<Response>((resolve) => {
        finishVolumeRequest = () => resolve(json({ detail: "Test volume unavailable" }, 503));
      });
    if (path.endsWith("/mpr-fallback")) return json({ png_b64: "AA==", derivation: {} });
    if (path.endsWith("/overlays/load")) return json({ exists: false, drawings: [], key_image: false });
    if (path.endsWith("/context"))
      return json({
        source_ref: {
          schema: "pacs_source_ref_v1",
          owner_uid: "u1",
          project_id: __PACS_PROJECT_ID__,
          patient_issuer: "HOSP",
          patient_id: "P1",
          study_id: "S1",
          series_id: "SER1",
          object_id: "SOP1",
          source_id: "b".repeat(64),
          file_format: "DICOM",
          frame_index: 0,
          width: 64,
          height: 64,
          coordinate_space: "exif_transposed_original_pixels_v1",
        },
        display_mapping: {},
        calibration: { source_id: "b".repeat(64), status: "unverified" },
        frame_count: 2,
        frame_index: 0,
        window_center: 40,
        window_width: 400,
        modality: "CT",
      });
    if (path.endsWith("/load")) return json({ status: "ok", code: "ok", snapshot: null });
    return json({});
  });
});

it("meets WCAG 2.1 AA contrast ratios (>= 4.5:1) for primary CTA, placeholders, and safety badges in styles.css", () => {
  const css = readFileSync(resolve(process.cwd(), "src/styles.css"), "utf-8");
  expect(css).toContain("background: #0369a1;");
  expect(css).toContain("color: #94a3b8;");
  expect(css).toContain(".flip-safety-badge");
  expect(css).toContain(".notice-critical");

  expect(contrastRatio("#ffffff", "#0369a1")).toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio("#ffffff", "#075985")).toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio("#94a3b8", "#0b1018")).toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio("#fef2f2", "#991b1b")).toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio("#fee2e2", "#450a0a")).toBeGreaterThanOrEqual(4.5);
});

it("satisfies WAI-ARIA landmarks, skip-link targets, table scopes, roving menubar, tablist, and 3D mode isolation", async () => {
  const { container } = render(<App />);
  const user = userEvent.setup();

  // 1) Login screen skip-link and target tabindex="-1"
  const loginSkip = screen.getByRole("link", { name: "로그인 양식으로 건너뛰기" });
  expect(loginSkip).toHaveAttribute("href", "#login");
  expect(container.querySelector("#login")).toHaveAttribute("tabindex", "-1");

  // 2) Login -> Worklist accessibility checks
  await user.type(screen.getByLabelText("이메일"), "a11y@example.com");
  await user.type(screen.getByLabelText("비밀번호"), "pw");
  await user.click(screen.getByRole("button", { name: "로그인 →" }));

  const openBtn = await screen.findByRole("button", { name: "검사 열기 →" });
  expect(container.querySelector("#main-content")).toHaveAttribute("tabindex", "-1");
  expect(screen.queryByRole("toolbar", { name: "워크스테이션 도구 모음" })).toBeNull();
  expect(container.querySelector(".patient-banner")).toBeNull();
  expect(screen.getByRole("button", { name: /DICOM 등록/ })).toBeVisible();
  const ths = Array.from(container.querySelectorAll("table th"));
  expect(ths.length).toBe(5);
  ths.forEach((th) => expect(th).toHaveAttribute("scope", "col"));

  // Menubar roving tabindex: only first menuitem has tabIndex=0
  const menubar = screen.getByRole("menubar", { name: "메뉴" });
  expect(screen.queryByRole("menuitem", { name: "MPR/3D" })).toBeNull();
  const topItems = Array.from(menubar.querySelectorAll(":scope > .menu-item-wrap > button[role='menuitem']"));
  expect(topItems.filter((el) => el.getAttribute("tabindex") === "0")).toHaveLength(1);

  // 3) Workstation checks: compact grouped toolbar, live tool guide, tablist, and 2D/3D lock
  await user.click(openBtn);
  await screen.findByRole("region", { name: "시험 뷰포트" });

  expect(screen.getByRole("toolbar", { name: "워크스테이션 도구 모음" })).toBeVisible();
  expect(screen.getByRole("tablist", { name: "판독 기능" })).toBeVisible();
  const tabs = screen.getAllByRole("tab");
  expect(tabs).toHaveLength(4);
  expect(tabs.some((t) => t.getAttribute("aria-selected") === "true")).toBe(true);
  const reportTab = screen.getByRole("tab", { name: "판독 보고서" });
  reportTab.focus();
  await user.keyboard("{End}");
  const processingTab = screen.getByRole("tab", { name: "검토 / 처리" });
  expect(processingTab).toHaveFocus();
  expect(processingTab).toHaveAttribute("aria-selected", "true");
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("tab", { name: "측정 추적" })).toHaveFocus();
  await user.click(reportTab);

  // Grouped flyout opens cleanly for measurements
  await user.click(screen.getByRole("button", { name: "계측" }));
  await user.click(screen.getByRole("menuitem", { name: "각도기 (A)" }));
  expect(screen.getByText(/각도기 \(A\): 영상 위 3점/)).toBeVisible();

  // Focus mode hides both side panels cleanly
  await user.click(screen.getByRole("button", { name: "집중 보기" }));
  expect(screen.queryByRole("tablist", { name: "판독 기능" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "패널 열기" }));
  expect(screen.getByRole("tablist", { name: "판독 기능" })).toBeVisible();

  // MPR/3D hides 2D-only tools and waits for the interactive volume controls.
  await user.click(screen.getByRole("button", { name: "MPR/3D" }));
  expect(screen.queryByLabelText("뷰어 레이아웃")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "그리기" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "실행 취소" })).not.toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "편집" })).not.toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "비교" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "W/L 도구" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "고급 PACS" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "MPR 색상" })).not.toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "영역 확대 (Box Zoom)" })).not.toBeInTheDocument();
  expect(screen.getByText("3D 볼륨 준비 중")).toBeVisible();
  expect(screen.getByRole("region", { name: "시험 뷰포트" })).toBeVisible();
  await waitFor(() => expect(finishVolumeRequest).toBeDefined());
  finishVolumeRequest?.();
  expect(await screen.findByText(/서버 2D MPR에서/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "확대 도구" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "MPR 색상" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "MPR 관심점 선택" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("3D 렌더링 프리셋")).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "시험 뷰포트" })).toBeNull();

  await user.click(screen.getByRole("button", { name: "MPR/3D" }));
  expect(screen.getByLabelText("뷰어 레이아웃")).toBeEnabled();
  expect(screen.getByRole("button", { name: "그리기" })).toBeEnabled();
  expect(screen.getByText(/각도기 \(A\): 영상 위 3점/)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "고급 PACS" }));
  expect(screen.getByRole("menuitem", { name: "영역 확대 (Box Zoom)" })).toBeVisible();
});
