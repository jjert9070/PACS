import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";
import App from "../app/App";
import type { ReportSnapshot } from "../entities";

vi.mock("../entities/dicom", () => ({
  readSource: async (_blob: Blob, study: any, series: any, instance: any) => ({
    blob: new Blob(["DICOM"]),
    hash: "a".repeat(64),
    columns: 17,
    rows: 11,
    frameCount: instance?.frame_count ?? 4,
    study,
    series,
    instance,
    modality: "CT",
    metadata: { name: "SYNTHETIC", center: "40", width: "400", acquired: "" },
  }),
}));
vi.mock("../features/viewer-2d", () => ({
  clearViewerMemory: vi.fn(),
  ViewportGroup: ({ pane, onFrame, onView }: any) => (
    <section aria-label="시험 뷰포트">
      <p>시험 프레임 {pane.frame + 1}</p>
      <output aria-label="시험 보기">{JSON.stringify(pane.frames[pane.frame].view)}</output>
      <button
        onClick={() =>
          onView({
            ...pane.frames[pane.frame].view,
            center: 100,
            width: 800,
            turns: 1,
          })
        }
      >
        시험 보기 변경
      </button>
      <button onClick={() => onFrame(0)}>시험 프레임 1로</button>
      <button onClick={() => onFrame(1)}>시험 프레임 2로</button>
    </section>
  ),
}));
beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});
const study = {
  issuer: "HOSP-A",
  patient_id: "synthetic-id",
  study_id: "study-1",
};
let head: ReportSnapshot | null,
  saveMode: "ok" | "fail" | "conflict" | "missing",
  saveBodies: any[],
  owner: string,
  expire: boolean;
const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
beforeEach(() => {
  head = null;
  saveMode = "ok";
  saveBodies = [];
  owner = "owner";
  expire = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input).replace("/api/v1", "").split("?")[0];
    if (path === "/health") return json({ status: "ok" });
    if (path === "/auth/login")
      return json({
        uid: owner,
        email: "qa@example.com",
        id_token: "token-" + owner,
      });
    if (expire) return json({ detail: "expired" }, 401);
    if (path === "/auth/me") return json({ uid: owner, role: "viewer" });
    if (path.endsWith("/import-manifest")) return json(null);
    if (path.endsWith("/context")) {
      const index = Number(path.match(/frames\/(\d+)\/context/)?.[1] || 0);
      const source_ref = {
        schema: "pacs_source_ref_v1",
        owner_uid: owner,
        project_id: __PACS_PROJECT_ID__,
        patient_issuer: study.issuer,
        patient_id: study.patient_id,
        study_id: study.study_id,
        series_id: "series-1",
        object_id: "sop-1",
        source_id: "a".repeat(64),
        file_format: "DICOM",
        frame_index: index,
        width: 17,
        height: 11,
        coordinate_space: "exif_transposed_original_pixels_v1",
      };
      return json({
        source_ref,
        display_mapping: { test: "canonical B" },
        calibration: { source_id: source_ref.source_id, status: "unverified" },
        frame_count: 4,
        frame_index: index,
        window_center: 40,
        window_width: 400,
        modality: "CT",
      });
    }
    if (path === "/dicomweb/status")
      return json({ detail: "not configured" }, 503);
    if (path === "/studies")
      return json({ studies: [study], next_page_token: "" });
    if (path === "/studies/study-1/series")
      return json({
        series: [
          {
            study_id: "study-1",
            series_id: "series-1",
            modality: "CT",
            body_region: "HEAD",
          },
        ],
        next_page_token: "",
      });
    if (path.endsWith("/instances"))
      return json({
        instances: [
          {
            sop_uid: "sop-1",
            sop_class_uid: "ct",
            frame_count: 4,
            modality: "CT",
            body_region: "HEAD",
            original_key: "a".repeat(64) + ".dcm",
          },
        ],
        next_page_token: "",
      });
    if (path.endsWith("/raw")) return new Response(new Blob(["synthetic"]));
    if (path === "/reports") {
      const body = JSON.parse(String(init?.body));
      saveBodies.push(body);
      if (saveMode === "missing")
        return json({ detail: "report module unavailable" }, 404);
      if (saveMode === "fail")
        return json({ detail: { code: "remote_failure" } }, 503);
      if (saveMode === "conflict")
        return json(
          {
            detail: {
              status: "conflict",
              code: "stale_version",
              snapshot: null,
              current_version: "v2",
              operation_id: body.operation_id,
            },
          },
          409,
        );
      head = {
        ...body.draft,
        version_token: "v1",
        revision: 1,
        saved_at: "2026-11-24T00:00:00Z",
      };
      return json({
        status: "saved",
        code: "ok",
        snapshot: head,
        current_version: "v1",
        operation_id: body.operation_id,
      });
    }
    if (path === "/reports/list")
      return json({
        status: "ok",
        code: "ok",
        reports: head ? [head] : [],
        next_page_token: "",
      });
    if (path.endsWith("/load"))
      return json({ status: "ok", code: "ok", snapshot: head });
    if (path === "/measurements/evaluate")
      return json({
        calibration: { status: "unverified" },
        measurement: {
          pixel_value: 10,
          pixel_unit: "px",
          physical_value: null,
          physical_unit: null,
          calibration_reason: "unknown",
          method_version: "B-test",
          calibration_status: "unverified",
        },
      });
    if (path === "/measurements/line-profile")
      return json({
        unit: "HU",
        values: [-100, 0, 50],
        minimum: -100,
        maximum: 50,
        mean: -16.67,
      });
    if (path === "/audit/events") return json({ events: [] });
    throw new Error("Unexpected test route: " + path);
  });
});
async function loginAndOpen() {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("이메일"), "qa@example.com");
  await user.type(screen.getByLabelText("비밀번호"), "test-only");
  await user.click(screen.getByRole("button", { name: "로그인 →" }));
  await user.click(await screen.findByRole("button", { name: "검사 열기 →" }));
  await screen.findByRole("region", { name: "시험 뷰포트" });
  return user;
}
it.each([
  { received: ["sop-1"], enabled: false },
  { received: ["sop-1", "sop-2"], enabled: true },
])("checks registration after a quota error before allowing 3D (enabled=$enabled)", async ({ received, enabled }) => {
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  let quotaExceeded = true;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (String(input).split("?")[0].endsWith("/import-manifest")) {
      return quotaExceeded
        ? json({ detail: { code: "firestore_quota_exceeded" } }, 429)
        : json({ total: 2, received });
    }
    return base(input, init);
  });
  render(<App />);
  const user = await loginAndOpen();
  expect(await screen.findByText(/원본 등록 상태를 확인할 수 없습니다/)).toHaveTextContent("Firestore");
  const volume = screen.getByRole("button", { name: "MPR/3D" });
  expect(volume).toBeDisabled();
  quotaExceeded = false;
  await user.click(screen.getByRole("button", { name: "등록 상태 다시 조회" }));
  await waitFor(() => expect(screen.queryByText(/원본 등록 상태를 확인할 수 없습니다/)).toBeNull());
  if (enabled) expect(volume).toBeEnabled();
  else {
    expect(volume).toBeDisabled();
    expect(screen.getByText(/원본 1\/2개 저장/)).toBeVisible();
  }
});
it("previews the report form before selecting a study and never saves the preview", async () => {
  render(<App />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("이메일"), "qa@example.com");
  await user.type(screen.getByLabelText("비밀번호"), "test-only");
  await user.click(screen.getByRole("button", { name: "로그인 →" }));
  await user.click(
    await screen.findByRole("button", { name: "보고서 양식 미리보기" }),
  );
  const modal = screen.getByRole("dialog");
  expect(within(modal).getByLabelText("소견 양식")).toHaveAttribute("readonly");
  expect(
    within(modal).getByText("양식 미리보기는 저장되지 않습니다."),
  ).toBeVisible();
  expect(saveBodies).toHaveLength(0);
});
it("reopens a stored report and keeps unsaved text when the report service is unavailable", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "stored findings");
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await screen.findByText("저장됨 Rev 1");
  await user.click(screen.getByRole("button", { name: "저장 기록 새로고침" }));
  await user.clear(screen.getByLabelText("소견"));
  await user.type(screen.getByLabelText("소견"), "local edit");
  await user.click(
    await screen.findByRole("button", { name: "해당 버전 열기" }),
  );
  await user.click(screen.getByRole("button", { name: "확인 후 계속" }));
  await waitFor(() =>
    expect(screen.getByLabelText("소견")).toHaveValue("stored findings"),
  );
  saveMode = "missing";
  await user.type(screen.getByLabelText("소견"), " retained");
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await screen.findByText("요청한 기록이나 원본이 없습니다.");
  expect(screen.getByLabelText("소견")).toHaveValue("stored findings retained");
  expect(
    screen.getByRole("button", { name: "같은 요청 다시 시도" }),
  ).toBeEnabled();
});
it("keeps different multiframe drafts separate and ignores viewer shortcuts inside text", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "W Z P 0 first frame");
  await user.click(screen.getByRole("button", { name: "시험 프레임 2로" }));
  expect(screen.getByLabelText("소견")).toHaveValue("");
  await user.type(screen.getByLabelText("소견"), "second frame");
  await user.click(screen.getByRole("button", { name: "시험 프레임 1로" }));
  expect(screen.getByLabelText("소견")).toHaveValue("W Z P 0 first frame");
  expect(screen.getByRole("button", { name: "선택 도구" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});
it("retries the frozen failed operation and keeps typing made after that request dirty", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "first payload");
  saveMode = "fail";
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await screen.findByRole("button", { name: "같은 요청 다시 시도" });
  await user.clear(screen.getByLabelText("소견"));
  await user.type(screen.getByLabelText("소견"), "later typing");
  saveMode = "ok";
  await user.click(screen.getByRole("button", { name: "같은 요청 다시 시도" }));
  await screen.findByRole("button", { name: "저장 버전 PDF" });
  expect(saveBodies).toHaveLength(2);
  expect(saveBodies[1]).toEqual(saveBodies[0]);
  expect(head!.note).toContain("first payload");
  expect(screen.getByLabelText("소견")).toHaveValue("later typing");
  expect(
    within(screen.getByRole("region", { name: "판독 보고서" })).getByText(
      "미저장 초안",
    ),
  ).toBeVisible();
});
it("loads the current head after a 409 without a snapshot, preserving the draft until explicit rebase", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "initial");
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await screen.findByRole("button", { name: "저장 버전 PDF" });
  head = {
    ...head!,
    note: "소견\nother session\n\n결론\nserver",
    revision: 2,
    version_token: "v2",
  };
  saveMode = "conflict";
  await user.clear(screen.getByLabelText("소견"));
  await user.type(screen.getByLabelText("소견"), "my draft");
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await screen.findByText("최신 Rev 2와 비교하세요.");
  const conflict = await screen.findByRole("dialog", {
    name: "보고서 저장 충돌",
  });
  expect(within(conflict).getByLabelText("작성 중 소견")).toHaveValue(
    "my draft",
  );
  expect(screen.getByLabelText("소견")).toHaveValue("my draft");
  await user.click(
    within(conflict).getByRole("button", {
      name: "최신 버전 기준으로 내 초안 다시 준비",
    }),
  );
  expect(screen.getByLabelText("소견")).toHaveValue("my draft");
  saveMode = "fail";
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await waitFor(() => expect(saveBodies).toHaveLength(3));
  expect(saveBodies[2].expected_version).toBe("v2");
  expect(saveBodies[2].operation_id).not.toBe(saveBodies[1].operation_id);
});
it("requires explicit discard on logout and clears only the owner drafts and the in-memory session", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "unsaved");
  await user.click(screen.getByRole("button", { name: "로그아웃" }));
  expect(screen.getByRole("dialog")).toBeVisible();
  expect(screen.queryByRole("region", { name: "시험 뷰포트" })).toBeNull();
  await screen.findByRole("heading", { name: "로그인" });
  await user.click(
    screen.getByRole("button", { name: "초안 보존 후 로그인 화면으로" }),
  );
  await loginAndOpen();
  expect(screen.getByLabelText("소견")).toHaveValue("unsaved");
  expect(JSON.stringify(localStorage)).not.toContain("token-owner");
  await user.click(screen.getByRole("button", { name: "로그아웃" }));
  await user.click(
    screen.getByRole("button", { name: "초안 폐기 후 로그아웃" }),
  );
  await screen.findByRole("heading", { name: "로그인" });
  expect(
    Object.keys(localStorage).filter((k) => k.startsWith("pacs.report.")),
  ).toHaveLength(0);
});
it("warns when draft storage is full during explicit logout", async () => {
  render(<App />);
  const user = await loginAndOpen();
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Draft storage full", "QuotaExceededError");
  });
  await user.type(screen.getByLabelText("소견"), "unwritten draft");
  await user.click(screen.getByRole("button", { name: "로그아웃" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("기기에 저장하지 못한 초안이 있습니다");
  expect(within(dialog).queryByRole("button", { name: "초안 보존 후 로그인 화면으로" })).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: /^로그인 화면으로$/ }));
  expect(screen.getByRole("alert")).toHaveTextContent("기기에 저장하지 못한 초안이 있습니다");
});

it("clears the workspace on 401 but restores drafts only to the same owner", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "owner A draft");
  expire = true;
  await user.click(screen.getByRole("menuitem", { name: "감사" }));
  await user.click(screen.getByRole("menuitem", { name: "감사 로그 조회" }));
  await screen.findByRole("heading", { name: "로그인" });
  owner = "different-owner";
  expire = false;
  await loginAndOpen();
  expect(screen.getByLabelText("소견")).toHaveValue("");
  await user.click(screen.getByRole("button", { name: "로그아웃" }));
  owner = "owner";
  await loginAndOpen();
  expect(screen.getByLabelText("소견")).toHaveValue("owner A draft");
});
it("reports an unsuccessful draft write when the session expires during report save", async () => {
  render(<App />);
  const user = await loginAndOpen();
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Draft storage full", "QuotaExceededError");
  });
  await user.type(screen.getByLabelText("소견"), "unsaved findings");
  expire = true;
  await user.click(screen.getByRole("button", { name: "보고서 저장" }));
  await screen.findByRole("heading", { name: "로그인" });
  expect(screen.getByRole("alert")).toHaveTextContent(
    "기기에 저장하지 못한 초안이 있습니다",
  );
});

it("opens real menu dropdown actions and allows one-click representative frame pinning", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.click(screen.getByRole("menuitem", { name: "도움말" }));
  await user.click(
    screen.getByRole("menuitem", { name: "단축키 안내 및 라이선스 고지" }),
  );
  expect(screen.getByRole("dialog")).toBeVisible();
  await user.keyboard("{Escape}");
  await user.click(
    screen.getByRole("button", { name: "현재 프레임 대표 지정" }),
  );
  expect(
    screen.getByRole("button", { name: "대표 프레임 지정됨" }),
  ).toBeVisible();
});

it("selects a line on its own source frame and preserves its original coordinates and B result through view and frame changes", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.click(screen.getByRole("tab", { name: "측정 추적" }));
  await user.click(screen.getByText("키보드로 원본 좌표 입력"));
  await user.click(
    screen.getByRole("button", { name: "서버에서 계측 / 프로파일 계산" }),
  );
  const line = await screen.findByRole("button", {
    name: /\[Im 1\] 길이 \(10 px/,
  });
  await user.click(screen.getByRole("button", { name: "시험 보기 변경" }));
  await user.click(screen.getByRole("button", { name: "시험 프레임 2로" }));
  await user.click(line);
  await screen.findByRole("region", { name: "B 선 프로파일" });
  expect(screen.getByText("시험 프레임 1")).toBeVisible();
  expect(screen.getByText("최소 -100 · 최대 50 · 평균 -16.67")).toBeVisible();
  expect(
    screen.getByRole("button", { name: /\[Im 1\] 길이 \(10 px/ }),
  ).toBeVisible();
  const request = vi
    .mocked(fetch)
    .mock.calls.find(([input]) =>
      String(input).endsWith("/measurements/line-profile"),
    );
  const body = JSON.parse(String(request![1]?.body));
  expect(body.source_ref.frame_index).toBe(0);
  expect(body.source_ref.width).toBe(17);
  expect(body.source_ref.height).toBe(11);
  expect(body.geometry).toEqual({
    kind: "line",
    points: [
      [0, 0],
      [1, 1],
    ],
  });
});

it("maps a dragged source to the target pane and synchronizes only matching source frames", async () => {
  const { container } = render(<App />);
  const user = await loginAndOpen();
  await user.selectOptions(
    screen.getByRole("combobox", { name: "뷰어 레이아웃" }),
    "1x2",
  );
  const card = container.querySelector(".instance-card")!;
  const transfer = new Map<string, string>();
  const dataTransfer = {
    setData: (type: string, value: string) => transfer.set(type, value),
    getData: (type: string) => transfer.get(type) || "",
  };
  fireEvent.dragStart(container.querySelector(".series-title")!, { dataTransfer });
  fireEvent.drop(container.querySelectorAll(".viewport-slot")[1], {
    dataTransfer,
  });
  await waitFor(() =>
    expect(screen.getAllByRole("region", { name: "시험 뷰포트" })).toHaveLength(
      2,
    ),
  );
  expect(card).toHaveClass("mapped-first", "mapped-second");
  await waitFor(() => expect(screen.getByRole("button", { name: "보고서 저장" })).toBeEnabled());
  expect(within(card as HTMLElement).getByText("창 1 · 창 2")).toBeVisible();
  await user.click(screen.getByText("보기 조작"));
  const linked = screen.getByRole("button", {
    name: "동일 원본 프레임 동기화",
  });
  expect(linked).toBeEnabled();
  await user.click(linked);
  await user.click(
    within(screen.getAllByRole("region", { name: "시험 뷰포트" })[0]).getByRole(
      "button",
      { name: "시험 프레임 2로" },
    ),
  );
  expect(screen.getAllByText("시험 프레임 2")).toHaveLength(2);
});

it("keeps the current W/L and rotation when navigating to a new frame and back", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.click(screen.getByRole("button", { name: "시험 보기 변경" }));
  const before = screen.getByLabelText("시험 보기").textContent;
  await user.click(screen.getByRole("button", { name: "시험 프레임 2로" }));
  expect(screen.getByLabelText("시험 보기")).toHaveTextContent(before!);
  await user.click(screen.getByRole("button", { name: "시험 프레임 1로" }));
  expect(screen.getByLabelText("시험 보기")).toHaveTextContent(before!);
});

it("defaults to the select tool, supports 2D QWER shortcuts with Korean IME, and toggles the right panel from its header", async () => {
  render(<App />);
  const user = await loginAndOpen();
  expect(screen.getByRole("button", { name: "선택 도구" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(screen.getByRole("button", { name: "선택 도구" })).toHaveAttribute(
    "aria-keyshortcuts",
    "q",
  );
  expect(screen.getByRole("button", { name: "W/L 도구" })).toHaveAttribute(
    "aria-keyshortcuts",
    "w",
  );
  expect(screen.getByRole("button", { name: "확대 도구" })).toHaveAttribute(
    "aria-keyshortcuts",
    "e",
  );
  expect(screen.getByRole("button", { name: "이동 도구" })).toHaveAttribute(
    "aria-keyshortcuts",
    "r",
  );

  fireEvent.keyDown(window, { key: "ㅈ", code: "KeyW" });
  expect(screen.getByRole("button", { name: "W/L 도구" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  fireEvent.keyDown(window, { key: "ㄷ", code: "KeyE" });
  expect(screen.getByRole("button", { name: "확대 도구" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  fireEvent.keyDown(window, { key: "ㄱ", code: "KeyR" });
  expect(screen.getByRole("button", { name: "이동 도구" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  fireEvent.keyDown(window, { key: "ㅂ", code: "KeyQ" });
  expect(screen.getByRole("button", { name: "선택 도구" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  expect(screen.getByRole("complementary", { name: "시리즈 목록" })).toBeVisible();
  await user.click(screen.getByRole("button", { name: "좌측 패널 숨기기" }));
  expect(
    screen.queryByRole("complementary", { name: "시리즈 목록" }),
  ).not.toBeInTheDocument();

  expect(screen.getByRole("complementary", { name: "판독 패널" })).toBeVisible();
  await user.click(screen.getByRole("button", { name: "우측 패널 숨기기" }));
  expect(
    screen.queryByRole("complementary", { name: "판독 패널" }),
  ).not.toBeInTheDocument();
});

it("navigates 2D frames via keyboard slice keys and opens the updated shortcut help dialog with ?", async () => {
  render(<App />);
  await loginAndOpen();
  expect(screen.getByText("시험 프레임 1")).toBeVisible();

  fireEvent.keyDown(window, { key: "PageDown", code: "PageDown" });
  expect(screen.getByText("시험 프레임 2")).toBeVisible();

  fireEvent.keyDown(window, { key: "End", code: "End" });
  expect(screen.getByText("시험 프레임 4")).toBeVisible();

  fireEvent.keyDown(window, { key: "PageUp", code: "PageUp" });
  expect(screen.getByText("시험 프레임 3")).toBeVisible();

  fireEvent.keyDown(window, { key: "Home", code: "Home" });
  expect(screen.getByText("시험 프레임 1")).toBeVisible();

  fireEvent.keyDown(window, { key: "?", code: "Slash", shiftKey: true });
  const dialog = await screen.findByRole("dialog", {
    name: "조작 안내와 연결 상태",
  });
  expect(within(dialog).getByText(/2D 뷰어 단축키/)).toBeVisible();
  expect(within(dialog).getByText(/MPR 및 3D 뷰어 단축키/)).toBeVisible();
});

it("enables slice navigation for a single-frame series opened from the pane source picker", async () => {
  const base = (globalThis.fetch as any).getMockImplementation();
  const stackOrder: string[] = [];
  const slices = ["sop-2a", "sop-2b"].map((sop_uid) => ({
    sop_uid,
    sop_class_uid: "ct",
    frame_count: 1,
    modality: "CT",
    body_region: "HEAD",
    original_key: sop_uid.padEnd(64, "0") + ".dcm",
  }));
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const path = String(input).replace("/api/v1", "").split("?")[0];
    if (path === "/studies/study-1/series")
      return json({
        series: [
          { study_id: "study-1", series_id: "series-1", modality: "CT", body_region: "HEAD" },
          { study_id: "study-1", series_id: "series-2", modality: "CT", body_region: "STACK" },
        ],
        next_page_token: "",
      });
    if (path === "/studies/study-1/series/series-2/instances")
      return json({ instances: slices, next_page_token: "" });
    if (path === "/studies/study-1/series/series-2/stack-order") {
      stackOrder.push(path);
      return json({ instances: slices });
    }
    return base(input, init);
  });
  render(<App />);
  const user = await loginAndOpen();
  await user.selectOptions(screen.getByLabelText("영상 1 시리즈"), "series-2");
  const source = screen.getByLabelText("영상 1 원본");
  await waitFor(() => expect(source).toBeEnabled());
  await waitFor(() => expect(within(source).getAllByRole("option")).toHaveLength(3));
  await user.selectOptions(source, "sop-2a");
  await waitFor(() => expect(stackOrder).toHaveLength(1));
});
