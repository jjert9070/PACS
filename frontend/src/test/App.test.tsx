import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";
import App from "../App";
import type { ReportSnapshot } from "../types";

vi.mock("../dicom", () => ({
  readSource: async (_blob: Blob, study: any, series: any, instance: any) => ({
    blob: new Blob(["DICOM"]),
    hash: "a".repeat(64),
    columns: 17,
    rows: 11,
    frameCount: 4,
    study,
    series,
    instance,
    modality: "CT",
    metadata: { name: "SYNTHETIC", center: "40", width: "400", acquired: "" },
  }),
}));
vi.mock("../Viewport", () => ({
  clearViewerMemory: vi.fn(),
  ViewportGroup: ({ pane, onFrame }: any) => (
    <section aria-label="시험 뷰포트">
      <p>시험 프레임 {pane.frame + 1}</p>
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
  saveMode: "ok" | "fail" | "conflict",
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
    if (path.endsWith("/load"))
      return json({ status: "ok", code: "ok", snapshot: head });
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
it("keeps different multiframe drafts separate and ignores viewer shortcuts inside text", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "W Z P 0 first frame");
  await user.click(screen.getByRole("button", { name: "시험 프레임 2로" }));
  expect(screen.getByLabelText("소견")).toHaveValue("");
  await user.type(screen.getByLabelText("소견"), "second frame");
  await user.click(screen.getByRole("button", { name: "시험 프레임 1로" }));
  expect(screen.getByLabelText("소견")).toHaveValue("W Z P 0 first frame");
  expect(screen.getByRole("button", { name: "W/L 도구" })).toHaveAttribute(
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
  expect(screen.getByLabelText("소견")).toHaveValue("my draft");
  await user.click(
    screen.getByRole("button", {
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
  await user.click(screen.getByRole("button", { name: "돌아가서 계속 편집" }));
  expect(screen.getByLabelText("소견")).toHaveValue("unsaved");
  expect(JSON.stringify(localStorage)).not.toContain("token-owner");
  await user.click(screen.getByRole("button", { name: "로그아웃" }));
  await user.click(
    screen.getByRole("button", { name: "초안 폐기 후 로그아웃" }),
  );
  await screen.findByRole("heading", { name: "워크스테이션 로그인" });
  expect(
    Object.keys(localStorage).filter((k) => k.startsWith("pacs.report.")),
  ).toHaveLength(0);
});
it("clears the workspace on 401 but restores drafts only to the same owner", async () => {
  render(<App />);
  const user = await loginAndOpen();
  await user.type(screen.getByLabelText("소견"), "owner A draft");
  expire = true;
  await user.click(screen.getByRole("menuitem", { name: "감사" }));
  await user.click(screen.getByRole("menuitem", { name: "감사 로그 조회" }));
  await screen.findByRole("heading", { name: "워크스테이션 로그인" });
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
  await screen.findByRole("heading", { name: "워크스테이션 로그인" });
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
