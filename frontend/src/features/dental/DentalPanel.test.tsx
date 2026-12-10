import { useState } from "react";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../../shared/api";
import type { DicomSource } from "../../entities";
import { DentalPanel, axisNames, errorRange, reviewFirst, zAngle } from "./DentalPanel";
import { useDental } from "./useDental";
import {
  clearDentalDrafts,
  forgetDentalDraft,
  hasDentalDrafts,
  loadDentalDraft,
  saveDentalDraft,
} from "./draftStore";
import {
  BOX_EDGES,
  axesAboutZ,
  boxLines,
  guideIndexOf,
  guideToLps,
  lpsToGuide,
  boxSummary,
  sourceLabel,
  type DentalCard,
  type DentalDraft,
  type Guide,
  type Vec3,
} from "./dental";

const dicom = {
  hash: "h",
  study: { study_id: "1.2", issuer: "SYN", patient_id: "P" },
  series: { series_id: "1.3" },
} as DicomSource;
const base = {
  series_uid: "1.3",
  frame_of_reference_uid: "1.4",
  source_snapshot_id: "sha256:a",
  shape: [24, 48, 48] as Vec3,
  spacing_mm: [0.5, 0.5, 0.5] as Vec3,
  center_lps: [0, 0, 0] as Vec3,
};
const card = (id: string, change: Partial<DentalCard["finding"]> = {}, simulated = false): DentalCard => ({
  finding: {
    ...base,
    finding_id: id,
    center_mm: [1, 2, 3],
    size_mm: [8, 6, 10],
    axes_lps: axesAboutZ(0),
    source: "manual",
    region: null,
    model_version: null,
    detector_score: null,
    schema_version: 1,
    coordinate_system: "DICOM_LPS_MM",
    ...change,
  },
  measurement: { axis_lengths_mm: [8, 6, 10], volume_mm3: 480, error_mm: null, reliability: "not_computed" },
  placement: "inside",
  simulated,
  corners_lps: Array.from({ length: 8 }, (_, n) => [n & 4 ? 1 : -1, n & 2 ? 1 : -1, n & 1 ? 1 : -1] as Vec3),
});
const guide = {
  png_b64: "AA==",
  width: 48,
  height: 48,
  index: 12,
  slice_count: 24,
  origin_lps: [-12, -12, 0] as Vec3,
  row_step_lps: [0, 0.5, 0] as Vec3,
  column_step_lps: [0.5, 0, 0] as Vec3,
  up: [0, 0, 1] as Vec3,
};

type Handler = (body: any) => any;
let handlers: Record<string, Handler>;
let post: ReturnType<typeof vi.spyOn>;
let api: ApiClient;
const moved = vi.fn();
const KEY = JSON.stringify(["u1", "SYN", "P", "1.2", "1.3"]);

beforeEach(() => {
  moved.mockReset();
  localStorage.clear();
  api = new ApiClient();
  handlers = {
    "findings/load": () => ({ findings: [], arch: null, cards: [], revision: 0, version_token: null, reason: "" }),
  };
  post = vi.spyOn(api, "post").mockImplementation(async (path: string, body: any) => {
    const name = path.replace("/plugins/", "");
    const result = await handlers[name in handlers ? name : "fallback"](body);
    return { source: { ...base, request_id: body.request_id }, ...result };
  });
});

function Host({ start = null, measurement = true, panorama = true, aiMode = "off", canFit = false }: {
  start?: DentalDraft | null;
  measurement?: boolean;
  panorama?: boolean;
  aiMode?: string;
  canFit?: boolean;
}) {
  const [draft, setDraft] = useState<DentalDraft | null>(start);
  return (
    <DentalPanel
      source={dicom}
      api={api}
      measurement={measurement}
      panorama={panorama}
      aiMode={aiMode}
      draft={draft}
      position={[4, 5, 6]}
      onDraft={(next) => {
        setDraft(next);
        if (next.dirty) saveDentalDraft(KEY, next);
      }}
      onMove={moved}
      canFit={canFit}
      savedDraft={() => loadDentalDraft(KEY)}
      onForget={() => forgetDentalDraft(KEY)}
    />
  );
}
const draftOf = (cards: DentalCard[], change: Partial<DentalDraft> = {}): DentalDraft => ({
  source: { ...base, request_id: "r" },
  cards,
  arch: null,
  version: null,
  revision: 0,
  dirty: true,
  pending: null,
  ...change,
});
const calls = (name: string) => post.mock.calls.filter(([p]: any) => p === "/plugins/" + name);
const click = (name: string | RegExp) => userEvent.setup().click(screen.getByRole("button", { name }));

it("labels each source and never shows a score as an error range", () => {
  render(
    <Host
      start={draftOf([
        card("e", { source: "expert_label" }),
        card("m"),
        card("a", { source: "ai_prediction", model_version: "m1", detector_score: 0.9 }),
        card("s", { source: "ai_prediction", model_version: "mock-v1", detector_score: 0.5 }, true),
      ])}
    />,
  );
  for (const label of ["전문가 ROI", "수동", "AI 예측", "모의값 (모델 결과 아님)"])
    expect(screen.getByLabelText(`계측 카드 ${label}`)).toBeInTheDocument();
  expect(screen.getAllByText(/축1 8.0 mm · 축2 6.0 mm · 축3 10.0 mm/)).toHaveLength(4);
  expect(screen.getAllByText(/오차 범위 미산출/)).toHaveLength(4);
  expect(screen.getByText(/검출 점수 0.90 \(계측 오차 아님\)/)).toBeInTheDocument();
});

it("shows only the enabled plugin", () => {
  const { rerender } = render(<Host key="m" start={draftOf([])} panorama={false} />);
  expect(screen.queryByText("파노라마 (CPR)")).not.toBeInTheDocument();
  expect(screen.getByText("3D 결손 공간 계측")).toBeInTheDocument();
  rerender(<Host key="p" start={draftOf([])} measurement={false} />);
  expect(screen.getByText("파노라마 (CPR)")).toBeInTheDocument();
  expect(screen.queryByText("3D 결손 공간 계측")).not.toBeInTheDocument();
});

it("measures a manual box at the MPR position and moves to it", async () => {
  handlers["dental-measurement/analyze"] = () => ({ status: "ok", fallback: null, cards: [card("m")] });
  render(<Host />);
  await click("이 시리즈로 시작");
  await screen.findByText("계측 결과가 없습니다.");
  await click("현재 MPR 위치를 중심으로");
  await click("박스 추가");
  await screen.findByLabelText("계측 카드 수동");
  const [, body] = calls("dental-measurement/analyze")[0] as any;
  expect(body.boxes[0]).toEqual({ center_mm: [4, 5, 6], size_mm: [8, 8, 10], axes_lps: axesAboutZ(0) });
  await click("위치로 이동");
  expect(moved).toHaveBeenCalledWith([1, 2, 3], "m");
  await click("박스 추가");
  await screen.findByText(/이미 있는 1개는 건너뛰었습니다/);
  expect(screen.getAllByLabelText("계측 카드 수동")).toHaveLength(1);
});

it("separates selecting an AI location from changing the 3D camera framing", async () => {
  render(<Host start={draftOf([card("ai-1", { source: "ai_prediction" })])} canFit />);
  await click("위치로 이동");
  await click("상자에 맞추기");
  expect(moved.mock.calls).toEqual([[[1, 2, 3], "ai-1"], [[1, 2, 3], "ai-1", true]]);
});

it("rejects empty numbers before sending", async () => {
  render(<Host start={draftOf([])} />);
  await click("박스 추가");
  expect(screen.getByRole("alert")).toHaveTextContent("숫자를 입력");
  expect(calls("dental-measurement/analyze")).toHaveLength(0);
});

it("sends an expert ROI file with the confirmed unit choice", async () => {
  handlers["dental-measurement/analyze"] = () => ({
    status: "ok", fallback: null, cards: [card("e", { source: "expert_label" })],
  });
  render(<Host start={draftOf([])} />);
  const user = userEvent.setup();
  await user.click(screen.getByLabelText(/단위가 없는 파일/));
  await user.upload(screen.getByLabelText(/전문가 ROI/), new File(["{}"], "roi.mrk.json", { type: "application/json" }));
  await screen.findByLabelText("계측 카드 전문가 ROI");
  const [, body] = calls("dental-measurement/analyze")[0] as any;
  expect([body.mode, body.label_json, body.assume_mm]).toEqual(["expert_label", "{}", true]);
});

it("keeps manual measurement usable when AI is unavailable", async () => {
  handlers["dental-measurement/analyze"] = () => ({
    status: "unavailable", fallback: { code: "detector_off", message: "수동을 사용하세요." }, cards: [],
  });
  render(<Host start={draftOf([card("m")])} />);
  await click("AI 예측 불러오기");
  await screen.findByText("수동을 사용하세요.");
  expect(screen.getByLabelText("계측 카드 수동")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "박스 추가" })).toBeEnabled();
});

it("gives CPU inference time and explains an empty result", async () => {
  handlers["dental-measurement/analyze"] = () => ({ status: "ok", fallback: null, cards: [] });
  render(<Host start={draftOf([])} aiMode="runtime" />);
  await click("AI 예측 불러오기");
  expect(await screen.findByText("이 시리즈에서 표시 기준을 통과한 AI 상자가 없습니다.")).toBeVisible();
  expect(calls("dental-measurement/analyze")[0][4]).toBe(420_000);
});

it.each([
  ["another request", { request_id: "old" }],
  ["another series", { series_uid: "9.9" }],
  ["changed originals", { source_snapshot_id: "sha256:b" }],
])("drops an answer for %s", async (_name, change) => {
  handlers["dental-measurement/analyze"] = (body) => ({
    source: { ...base, request_id: body.request_id, ...change },
    status: "ok", fallback: null, cards: [card("wrong")],
  });
  render(<Host start={draftOf([])} aiMode="mock" />);
  await click("모의 예측 불러오기");
  await screen.findByText("다른 원본의 결과라서 표시하지 않았습니다.");
  expect(screen.queryByLabelText(/계측 카드/)).not.toBeInTheDocument();
});

it("ignores an answer that arrives after the panel closed", async () => {
  let finish: (v: unknown) => void = () => {};
  handlers["dental-measurement/analyze"] = () => new Promise((resolve) => (finish = resolve));
  const changed = vi.fn();
  const view = render(
    <DentalPanel source={dicom} api={api} measurement panorama aiMode="mock" draft={draftOf([])}
      position={null} onDraft={changed} onMove={moved} savedDraft={() => null} onForget={() => {}} />,
  );
  await click("모의 예측 불러오기");
  view.unmount();
  await act(async () => finish({ status: "ok", fallback: null, cards: [card("late")] }));
  expect(changed).not.toHaveBeenCalled();
});

it("saves with a reason, the edited version and one operation ID per content", async () => {
  let fail = true;
  handlers["findings/save"] = () => {
    if (fail) throw new ApiError(504);
    return { revision: 4, version_token: "v4" };
  };
  render(<Host start={draftOf([card("m")], { version: "v3", revision: 3 })} />);
  expect(screen.getByRole("button", { name: "검토 후 저장" })).toBeDisabled();
  await userEvent.setup().type(screen.getByLabelText("수정 사유"), "확인");
  await click("검토 후 저장");
  await screen.findByText(/응답 대기 시간/);
  fail = false;
  await click("검토 후 저장");
  await screen.findByText("버전 4(으)로 저장했습니다.");
  const [first, second] = calls("findings/save").map(([, body]: any) => body);
  expect(first.expected_version).toBe("v3");
  expect(first.source_snapshot_id).toBe("sha256:a");
  expect(second.operation_id).toBe(first.operation_id);
  expect(screen.getByText(/저장 버전 4/)).toBeInTheDocument();
});

it("uses a new operation ID after the content changed", async () => {
  handlers["findings/save"] = () => {
    throw new ApiError(502);
  };
  render(<Host start={draftOf([card("m"), card("n")])} />);
  await userEvent.setup().type(screen.getByLabelText("수정 사유"), "확인");
  await click("검토 후 저장");
  await screen.findByRole("alert");
  await userEvent.setup().click(screen.getAllByRole("button", { name: "목록에서 빼기" })[0]);
  await click("검토 후 저장");
  await waitFor(() => expect(calls("findings/save")).toHaveLength(2));
  const [first, second] = calls("findings/save").map(([, body]: any) => body);
  expect(second.operation_id).not.toBe(first.operation_id);
});

it("keeps the draft on a version conflict until the user reloads", async () => {
  handlers["findings/save"] = () => {
    throw new ApiError(409, { code: "stale_version", current_version: "v9" });
  };
  handlers["findings/load"] = () => ({
    findings: [], arch: null, cards: [card("e", { source: "expert_label" })], revision: 9, version_token: "v9",
    reason: "", source: { ...base, request_id: "x" },
  });
  render(<Host start={draftOf([card("m")])} />);
  await userEvent.setup().type(screen.getByLabelText("수정 사유"), "확인");
  await click("검토 후 저장");
  await screen.findByText(/현재 초안은 그대로/);
  expect(screen.getByLabelText("계측 카드 수동")).toBeInTheDocument();
  handlers["findings/load"] = () => ({
    findings: [], arch: null, cards: [card("e", { source: "expert_label" })], revision: 9, version_token: "v9", reason: "",
  });
  await click(/저장된 결과 불러오기/);
  await screen.findByLabelText("계측 카드 전문가 ROI");
  expect(screen.queryByLabelText("계측 카드 수동")).not.toBeInTheDocument();
});

it("draws a curve, builds a panorama and moves the MPR to the clicked place", async () => {
  handlers["dental-panorama/guide"] = () => guide;
  const spec = {
    control_points: [[-6, 0, 0], [0, -4, 0], [6, 0, 0]], above_mm: 20, below_mm: 20, step_mm: 0.3,
    thickness_mm: 8, mode: "mean",
  };
  handlers["dental-panorama/reconstruct"] = () => ({
    artifact_id: "a".repeat(32), sampling_id: "s1", spec, png_b64: "AA==", width: 100, height: 50,
    valid_fraction: 1, sampled_thickness_mm: 7.8,
    overlay: [
      { finding_id: "m", visible: true, center: [25, 50], depth_mm: 0, in_slab: true, bounds: [20, 40, 30, 60] },
      { finding_id: "n", visible: false, reason: "outside_panorama" },
    ],
  });
  handlers["dental-panorama/locate"] = (body) => ({
    source: undefined, request_id: body.request_id, artifact_id: body.artifact_id, series_uid: "1.3",
    sampling_id: "s1", point_lps: [1, -3, 2], row: body.row, col: body.col, depth_mm: 0, depth_source: "curve",
    in_slab: true, cross_section: { center_mm: [1, -3, 2], normal: [1, 0, 0], up: [0, 0, 1] },
  });
  handlers.fallback = () => ({ png_b64: "BB==" });
  render(<Host start={draftOf([card("m"), card("n")])} />);
  await click("축상 영상 열기");
  const board = await screen.findByLabelText("치열 곡선");
  board.getBoundingClientRect = () => ({ left: 0, top: 0, width: 480, height: 480 }) as DOMRect;
  for (const [x, y] of [[120, 240], [240, 160], [360, 240]]) {
    fireEvent.pointerDown(board, { clientX: x, clientY: y, button: 0, pointerId: 1 });
    fireEvent.pointerUp(board, { pointerId: 1 });
  }
  expect(board.querySelectorAll("circle")).toHaveLength(3);
  // Dragging an existing point moves it instead of adding one.
  fireEvent.pointerDown(board, { clientX: 360, clientY: 240, button: 0, pointerId: 1 });
  fireEvent.pointerMove(board, { clientX: 370, clientY: 240, pointerId: 1 });
  fireEvent.pointerUp(board, { pointerId: 1 });
  expect(board.querySelectorAll("circle")).toHaveLength(3);
  await click("파노라마 만들기");
  const image = await screen.findByLabelText("파노라마 위치 선택");
  const [, sent] = calls("dental-panorama/reconstruct")[0] as any;
  expect(sent.curve.control_points[0]).toEqual([-6.25, -0.25, 0]);
  expect(sent.curve.control_points[2][0]).toBeCloseTo(6.25);
  expect(sent.findings).toHaveLength(2);
  expect(image.querySelectorAll("rect")).toHaveLength(1);
  expect(screen.getByText(/표시할 수 없는 결과 1개/)).toBeInTheDocument();
  image.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 }) as DOMRect;
  fireEvent.pointerDown(image, { clientX: 101, clientY: 51, button: 0 });
  await screen.findByAltText("선택한 위치의 치열 단면");
  expect(moved).toHaveBeenCalledWith([1, -3, 2]);
  expect(screen.getByText(/곡선 위 대표 깊이/)).toBeInTheDocument();
  const [, where] = calls("dental-panorama/locate")[0] as any;
  expect([where.row, where.col]).toEqual([25, 50]);
  await userEvent.setup().click(screen.getAllByRole("button", { name: "목록에서 빼기" })[0]);
  expect(screen.getByText(/파노라마를 다시 만드세요/)).toBeInTheDocument();
  expect(image.querySelectorAll("rect")).toHaveLength(0);
});

it("extracts an automatic arch curve and falls back to manual editing on failure", async () => {
  handlers["dental-panorama/guide"] = () => guide;
  handlers["dental-panorama/auto-curve"] = () => ({
    status: "unavailable",
    method: "mip_polar_v1",
    index: 5,
    control_points: [],
    pixel_points: [],
    metrics: null,
    fallback: { code: "insufficient_arch", message: "치열 후보 영역을 찾지 못했습니다. 수동으로 점을 찍어 주세요.", use: "manual" },
  });
  render(<Host start={draftOf([])} />);
  await click("축상 영상 열기");
  const board = await screen.findByLabelText("치열 곡선");
  await click("자동 곡선 추출");
  expect(await screen.findByText(/수동으로 점을 찍어 주세요/)).toBeInTheDocument();
  expect(board.querySelectorAll("circle")).toHaveLength(0);

  handlers["dental-panorama/auto-curve"] = () => ({
    status: "ok",
    method: "mip_polar_v1",
    index: 5,
    control_points: [[-6, 0, 0], [-3, -3, 0], [0, -4, 0], [3, -3, 0], [6, 0, 0]],
    pixel_points: [[24, 12], [18, 18], [16, 24], [18, 30], [24, 36]],
    metrics: { bin_coverage: 1, arch_length_mm: 24, angular_span_deg: 120, foreground_pixels: 400 },
    fallback: null,
  });
  await click("자동 곡선 추출");
  expect(await screen.findByText(/자동 곡선 후보\(5점\)/)).toBeInTheDocument();
  expect(board.querySelectorAll("circle")).toHaveLength(5);
  expect(screen.getByRole("button", { name: "파노라마 만들기" })).toBeEnabled();
});

it("ignores an earlier click whose answer arrives after a later one", async () => {
  handlers["dental-panorama/guide"] = () => guide;
  handlers["dental-panorama/reconstruct"] = () => ({
    artifact_id: "a".repeat(32), sampling_id: "s1",
    spec: { control_points: [], above_mm: 1, below_mm: 1, step_mm: 1, thickness_mm: 0, mode: "single" },
    png_b64: "AA==", width: 10, height: 10, valid_fraction: 1, sampled_thickness_mm: 0, overlay: [],
  });
  const waiting: ((v: unknown) => void)[] = [];
  handlers["dental-panorama/locate"] = (body) =>
    new Promise((resolve) =>
      waiting.push(() =>
        resolve({
          source: undefined, request_id: body.request_id, series_uid: "1.3", sampling_id: "s1", artifact_id: body.artifact_id,
          point_lps: [body.col, 0, 0], row: body.row, col: body.col, depth_mm: 0, depth_source: "curve",
          in_slab: true, cross_section: {},
        }),
      ),
    );
  handlers.fallback = () => ({ png_b64: "BB==" });
  render(<Host start={draftOf([])} />);
  await click("축상 영상 열기");
  const board = await screen.findByLabelText("치열 곡선");
  board.getBoundingClientRect = () => ({ left: 0, top: 0, width: 480, height: 480 }) as DOMRect;
  for (const x of [100, 240, 380]) {
    fireEvent.pointerDown(board, { clientX: x, clientY: 240, button: 0, pointerId: 1 });
    fireEvent.pointerUp(board, { pointerId: 1 });
  }
  await click("파노라마 만들기");
  const image = await screen.findByLabelText("파노라마 위치 선택");
  image.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 }) as DOMRect;
  fireEvent.pointerDown(image, { clientX: 15, clientY: 15, button: 0 });
  fireEvent.pointerDown(image, { clientX: 85, clientY: 15, button: 0 });
  await waitFor(() => expect(waiting).toHaveLength(2));
  await act(async () => waiting[1](null));
  await act(async () => waiting[0](null));
  expect(moved.mock.calls).toEqual([[[8, 0, 0]]]);
});

it("reopens a saved curve on its own slice", async () => {
  handlers["dental-panorama/guide"] = (body) => ({
    ...guide,
    index: body.index ?? 12,
    origin_lps: [-12, -12, ((body.index ?? 12) - 12) * 0.5],
  });
  const arch = {
    control_points: [[-6, 0, 2], [0, -4, 2], [6, 0, 2]] as Vec3[],
    above_mm: 11, below_mm: 12, step_mm: 0.4, thickness_mm: 0, mode: "single" as const,
  };
  render(<Host start={draftOf([], { arch })} />);
  await click("저장된 곡선 열기");
  const board = await screen.findByLabelText("치열 곡선");
  expect(calls("dental-panorama/guide").map(([, b]: any) => b.index)).toEqual([null, 16]);
  expect([...board.querySelectorAll("circle")].map((c) => c.getAttribute("cx"))).toEqual(["12", "24", "36"]);
  expect(screen.getByLabelText("위 mm")).toHaveValue(11);
});

it("maps guide pixels to LPS and back, including a reversed stack", () => {
  const view = { ...guide, source: { ...base, request_id: "r" } } as Guide;
  expect(guideToLps(view, 24, 10)).toEqual([-7, 0, 0]);
  expect(lpsToGuide(view, [-7, 0, 0])).toEqual([24, 10]);
  expect(guideIndexOf(view, [0, 0, 2])).toBe(16);
  expect(guideIndexOf({ ...view, row_step_lps: [0, -0.5, 0] }, [0, 0, 2])).toBe(8);
});

it("draws twelve box edges and labels mocks before anything else", () => {
  expect(BOX_EDGES).toHaveLength(12);
  const shape = boxLines([card("a").corners_lps, card("b").corners_lps]);
  expect([shape.points.length, shape.lines.length]).toEqual([48, 72]);
  expect(Math.max(...shape.lines)).toBe(15);
  for (const [a, b] of BOX_EDGES) {
    const [p, q] = [card("a").corners_lps[a], card("a").corners_lps[b]];
    expect(p.filter((v, n) => v !== q[n])).toHaveLength(1);
  }
  expect(sourceLabel(card("x", { source: "ai_prediction" }, true))).toContain("모의값");
  expect(boxSummary([])).toBe("");
  expect(
    boxSummary([
      card("e", { source: "expert_label" }),
      card("s", { source: "ai_prediction" }, true),
      card("f", { source: "expert_label" }),
      card("a", { source: "ai_prediction" }),
    ]),
  ).toBe("상자: 전문가 ROI 2개 · 모의값 (모델 결과 아님) 1개 · AI 예측 1개");
});

it("asks for plugins only in volume mode and hides everything when they are off", async () => {
  const get = vi.spyOn(api, "get").mockResolvedValue({
    plugins: [{ id: "dental-panorama", enabled: true, api_version: 1, reason: "" }], ai_mode: "off",
  });
  const hook = renderHook(({ uid, volume }) => useDental(api, uid, dicom, volume), {
    initialProps: { uid: "u1" as string | null, volume: false },
  });
  expect(get).not.toHaveBeenCalled();
  hook.rerender({ uid: "u1", volume: true });
  await waitFor(() => expect(hook.result.current.available).toBe(true));
  expect([hook.result.current.measurement, hook.result.current.panorama]).toEqual([false, true]);
  act(() => hook.result.current.setDraft(draftOf([card("m")])));
  expect(hook.result.current.boxes).toBeUndefined();
  expect(hook.result.current.boxLabel).toBe("");
  hook.rerender({ uid: "u2", volume: true });
  expect(hook.result.current.available).toBe(false);
  expect(hook.result.current.draft).toBeNull();

  get.mockRejectedValue(new ApiError(404));
  const broken = renderHook(() => useDental(api, "u3", dicom, true));
  await waitFor(() => expect(get).toHaveBeenCalled());
  expect(broken.result.current.available).toBe(false);
});

it("keeps unsaved work over a reload and lets the user continue or discard it", async () => {
  saveDentalDraft(KEY, draftOf([card("m")], { version: null }));
  const first = render(<Host />);
  await click("이 시리즈로 시작");
  await screen.findByText(/저장하지 않은 작업이 있습니다 \(계측 1개/);
  expect(screen.queryByRole("button", { name: "박스 추가" })).not.toBeInTheDocument();
  await click("이어서 하기");
  expect(screen.getByLabelText("계측 카드 수동")).toBeInTheDocument();
  expect(screen.getByText(/저장하지 않은 변경 있음/)).toBeInTheDocument();
  first.unmount();
  render(<Host />);
  await click("이 시리즈로 시작");
  await screen.findByText(/저장하지 않은 작업이 있습니다/);
  await click("버리기");
  expect(loadDentalDraft(KEY)).toBeNull();
  expect(screen.getByRole("button", { name: "박스 추가" })).toBeInTheDocument();
});

it("asks again when the panel is reopened before the user answered", async () => {
  saveDentalDraft(KEY, draftOf([card("m")]));
  const view = render(<Host start={draftOf([], { dirty: false })} />);
  expect(screen.getByRole("button", { name: "이어서 하기" })).toBeInTheDocument();
  view.unmount();
  expect(loadDentalDraft(KEY)?.cards).toHaveLength(1);
});

it("warns about a later save and refuses work made from other originals", async () => {
  saveDentalDraft(KEY, draftOf([card("m")], { version: "v1" }));
  handlers["findings/load"] = () => ({ findings: [], arch: null, cards: [], revision: 2, version_token: "v2", reason: "" });
  const view = render(<Host />);
  await click("이 시리즈로 시작");
  await screen.findByText(/저장할 때 충돌합니다/);
  view.unmount();
  handlers["findings/load"] = (body) => ({
    findings: [], arch: null, cards: [], revision: 0, version_token: null, reason: "",
    source: { ...base, request_id: body.request_id, source_snapshot_id: "sha256:b" },
  });
  render(<Host />);
  await click("이 시리즈로 시작");
  await screen.findByText(/원본이 바뀌어 이어서 할 수 없습니다/);
  expect(screen.queryByRole("button", { name: "이어서 하기" })).not.toBeInTheDocument();
});

it("forgets the kept work only after the server saved it", async () => {
  let fail = true;
  handlers["findings/save"] = () => {
    if (fail) throw new ApiError(502);
    return { revision: 1, version_token: "v1" };
  };
  render(<Host start={draftOf([card("m"), card("n")])} />);
  await userEvent.setup().click(screen.getAllByRole("button", { name: "목록에서 빼기" })[0]);
  await userEvent.setup().type(screen.getByLabelText("수정 사유"), "확인");
  await click("검토 후 저장");
  await screen.findByRole("alert");
  expect(loadDentalDraft(KEY)?.cards).toHaveLength(1);
  expect(loadDentalDraft(KEY)?.pending?.operation_id).toMatch(/^[0-9a-f]{32}$/);
  fail = false;
  await click("검토 후 저장");
  await screen.findByText("버전 1(으)로 저장했습니다.");
  expect(loadDentalDraft(KEY)).toBeNull();
});

it("does not trust damaged or altered kept work", () => {
  const good = draftOf([card("m")]);
  saveDentalDraft(KEY, good);
  expect(loadDentalDraft(KEY)?.cards).toHaveLength(1);
  const bad = (change: (d: any) => void) => {
    const copy = structuredClone(good) as any;
    change(copy);
    saveDentalDraft(KEY, copy);
    return loadDentalDraft(KEY);
  };
  expect(bad((d) => (d.cards[0].measurement.axis_lengths_mm = [1, 1, 1]))).toBeNull();
  expect(bad((d) => (d.cards[0].measurement.error_mm = [0.1, 0.1, 0.1]))).toBeNull();
  expect(bad((d) => (d.cards[0].finding.series_uid = "9"))).toBeNull();
  expect(bad((d) => (d.cards[0].finding.source_snapshot_id = "x"))).toBeNull();
  expect(bad((d) => (d.cards[0].finding.center_mm = [0, 0]))).toBeNull();
  expect(bad((d) => (d.cards[0].finding.model_version = "mock-v1"))).toBeNull();
  expect(bad((d) => (d.cards = Array(65).fill(d.cards[0])))).toBeNull();
  expect(bad((d) => (d.arch = { control_points: [] }))).toBeNull();
  localStorage.setItem("pacs.dental." + KEY, "{");
  expect(loadDentalDraft(KEY)).toBeNull();
});

it("separates users and clears only the one who discards at logout", () => {
  const other = JSON.stringify(["u2", "SYN", "P", "1.2", "1.3"]);
  saveDentalDraft(KEY, draftOf([card("m")]));
  saveDentalDraft(other, draftOf([card("m")]));
  localStorage.setItem("pacs.report.x", "keep");
  clearDentalDrafts("u1");
  expect([hasDentalDrafts("u1"), hasDentalDrafts("u2")]).toEqual([false, true]);
  expect(localStorage.getItem("pacs.report.x")).toBe("keep");
});

it("reports when the device could not keep the draft", async () => {
  vi.spyOn(api, "get").mockResolvedValue({
    plugins: [{ id: "dental-measurement", enabled: true, api_version: 1, reason: "" }], ai_mode: "off",
  });
  const hook = renderHook(() => useDental(api, "u1", dicom, true));
  await waitFor(() => expect(hook.result.current.available).toBe(true));
  act(() => hook.result.current.setDraft(draftOf([card("m")])));
  expect(hook.result.current.savedDraft()?.cards).toHaveLength(1);
  expect(hook.result.current.hasDrafts()).toBe(true);
  const broken = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("quota");
  });
  act(() => hook.result.current.setDraft(draftOf([card("m"), card("n")])));
  expect(hook.result.current.storageFailed).toBe(true);
  broken.mockRestore();
});

it("shows an error range only with its calibration and puts low reliability first (#105)", () => {
  const ai = { source: "ai_prediction" as const, model_version: "m1", detector_score: 0.8 };
  const calibrated = (id: string, reliability: string, version = "cal-v1") => {
    const item = card(id, ai);
    item.measurement = {
      ...item.measurement,
      error_mm: [1.2, 1.1, 1.6],
      reliability,
      calibration_version: version,
      calibration_samples: 41,
    } as DentalCard["measurement"];
    return item;
  };
  expect(errorRange(card("m"))).toBe("오차 범위 미산출");
  expect(errorRange(calibrated("c", "calibrated"))).toBe("오차 범위 ±1.2 / ±1.1 / ±1.6 mm (보정 cal-v1, 표본 41명)");
  expect(errorRange(calibrated("l", "low"))).toContain("낮은 신뢰도, 먼저 확인");
  expect(errorRange(calibrated("k", "mock", "mock-calibration-v1"))).toBe("모의 보정 ±1.2 / ±1.1 / ±1.6 mm (실제 보정 아님)");
  expect(errorRange(calibrated("u", "something-else"))).toBe("오차 범위 미산출");
  const cards = [card("m"), calibrated("c", "calibrated"), calibrated("l", "low"), card("n"), calibrated("l2", "low")];
  expect(reviewFirst(cards).map((c) => c.finding.finding_id)).toEqual(["l", "l2", "m", "c", "n"]);
  render(<Host start={draftOf(cards)} />);
  const shown = screen.getAllByRole("article").map((a) => a.textContent ?? "");
  expect(shown[0]).toContain("낮은 신뢰도");
  expect(shown.filter((t) => t.includes("오차 범위 미산출"))).toHaveLength(2);
  expect(shown.join(" ")).toContain("검출 점수 0.80 (계측 오차 아님)");
});

it("edits an AI box into a separate manual box and saves both with a reason (#105 B3.2)", async () => {
  const ai = card("a", { source: "ai_prediction", model_version: "m1", detector_score: 0.8, axes_lps: axesAboutZ(30) });
  let analyzed: any = null,
    saved: any = null;
  handlers["dental-measurement/analyze"] = (body) => {
    analyzed = body;
    return { mode: "manual", status: "ok", fallback: null, cards: [card("m-edit", { size_mm: [7, 6, 10] })] };
  };
  handlers["findings/save"] = (body) => {
    saved = body;
    return { findings: body.findings, arch: null, cards: [], revision: 1, version_token: "v1", reason: body.reason };
  };
  render(<Host start={draftOf([ai])} />);
  await click("고쳐서 수동으로 추가");
  expect(screen.getByLabelText("중심 X")).toHaveValue("1.00");
  expect(screen.getByLabelText("크기 축1")).toHaveValue("8.00");
  expect(screen.getByLabelText("Z축 회전 각도")).toHaveValue("30.0");
  await screen.findByText(/원본은 그대로 두고 수동 수정본이 추가됩니다/);
  fireEvent.change(screen.getByLabelText("크기 축1"), { target: { value: "7" } });
  await click("박스 추가");
  await screen.findByLabelText("계측 카드 수동");
  expect(analyzed.mode).toBe("manual");
  expect(analyzed.boxes[0].size_mm).toEqual([7, 6, 10]);
  expect(analyzed.boxes[0].axes_lps[0][0]).toBeCloseTo(Math.cos(Math.PI / 6), 5);
  expect(screen.getByLabelText("계측 카드 AI 예측")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "검토 후 저장" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("수정 사유"), { target: { value: "축1을 1mm 줄임" } });
  await click("검토 후 저장");
  await screen.findByText(/버전 1\(으\)로 저장했습니다/);
  expect(saved.reason).toBe("축1을 1mm 줄임");
  expect(saved.findings.map((f: any) => [f.finding_id, f.source, f.model_version])).toEqual([
    ["a", "ai_prediction", "m1"],
    ["m-edit", "manual", null],
  ]);
});

it("does not offer edits for manual boxes and refuses tilted ones", async () => {
  expect(zAngle(axesAboutZ(-45))).toBeCloseTo(-45, 6);
  expect(zAngle([[1, 0, 0], [0, 0.8, 0.6], [0, -0.6, 0.8]])).toBeNull();
  expect(zAngle([[1, 0, 0], [0, -1, 0], [0, 0, -1]])).toBeNull();
  const tilted = card("t", { source: "expert_label", axes_lps: [[1, 0, 0], [0, 0.8, 0.6], [0, -0.6, 0.8]] });
  render(<Host start={draftOf([card("m"), tilted])} />);
  expect(screen.getAllByRole("button", { name: "고쳐서 수동으로 추가" })).toHaveLength(1);
  await click("고쳐서 수동으로 추가");
  await screen.findByText(/기울어진 상자는/);
  expect(screen.getByLabelText("크기 축1")).toHaveValue("8");
});

it("sends one AI request per click while busy and works with the panorama plugin off (#105 BT-07)", async () => {
  let finish: (v: unknown) => void = () => {};
  handlers["dental-measurement/analyze"] = () => new Promise((resolve) => (finish = resolve));
  handlers["findings/save"] = (body) => ({
    findings: body.findings, arch: null, cards: [], revision: 1, version_token: "v1", reason: body.reason,
  });
  render(<Host start={draftOf([])} panorama={false} aiMode="mock" />);
  expect(screen.queryByText("파노라마 (CPR)")).not.toBeInTheDocument();
  const button = screen.getByRole("button", { name: "모의 예측 불러오기" });
  fireEvent.click(button);
  fireEvent.click(button);
  fireEvent.click(button);
  expect(calls("dental-measurement/analyze")).toHaveLength(1);
  expect(button).toBeDisabled();
  await act(async () =>
    finish({ status: "ok", fallback: null, cards: [card("s", { source: "ai_prediction", model_version: "mock-v1", detector_score: 0.5 }, true)] }),
  );
  await screen.findByLabelText("계측 카드 모의값 (모델 결과 아님)");
  expect(screen.getAllByLabelText(/계측 카드/)).toHaveLength(1);
  fireEvent.change(screen.getByLabelText("수정 사유"), { target: { value: "모의 결과 확인" } });
  await click("검토 후 저장");
  await screen.findByText(/버전 1\(으\)로 저장했습니다/);
  expect(calls("findings/save")[0][1].arch).toBeNull();
});

it("names box axes from the arch curve only when every axis lines up (#105 B2.2)", () => {
  const arch = {
    control_points: [[-20, 0, 0], [0, 0, 0], [20, 20, 0]] as Vec3[],
    above_mm: 9, below_mm: 9, step_mm: 0.3, thickness_mm: 0, mode: "single" as const, up: [0, 0, 1] as Vec3,
  };
  const at = (center: Vec3, degrees: number) => card("x", { center_mm: center, axes_lps: axesAboutZ(degrees) });
  expect(axisNames(at([-10, 1, 0], 0), null)).toEqual({ names: ["축1", "축2", "축3"], anatomical: false });
  expect(axisNames(at([-10, 1, 0], 0), arch)).toEqual({ names: ["근원심", "협설", "높이"], anatomical: true });
  expect(axisNames(at([-10, 1, 0], 90), arch).names).toEqual(["협설", "근원심", "높이"]);
  expect(axisNames(at([10, 10, 0], 45), arch).names).toEqual(["근원심", "협설", "높이"]); // on the 45° segment
  expect(axisNames(at([10, 10, 0], 0), arch).anatomical).toBe(false); // 45° off that segment
  expect(axisNames(at([-10, 1, 0], 15), arch).anatomical).toBe(true);
  expect(axisNames(at([-10, 1, 0], 30), arch).anatomical).toBe(false);
  const tilted = card("t", { center_mm: [-10, 1, 0], axes_lps: [[1, 0, 0], [0, 0.8, 0.6], [0, -0.6, 0.8]] });
  expect(axisNames(tilted, arch).anatomical).toBe(false);
  render(<Host start={draftOf([at([-10, 1, 0], 0)], { arch })} />);
  expect(screen.getByText("근원심 8.0 mm · 협설 6.0 mm · 높이 10.0 mm (치열 곡선 기준)")).toBeInTheDocument();
});

it("keeps calibrated cards on the device only with their calibration (#113 B6.2, #105 B3.1)", () => {
  const calibrated = card("c", { source: "ai_prediction", model_version: "m1", detector_score: 0.8 });
  calibrated.measurement = {
    ...calibrated.measurement, error_mm: [1.2, 1.1, 1.6], reliability: "low",
    calibration_version: "cal-v1", calibration_samples: 41,
  } as DentalCard["measurement"];
  const good = draftOf([calibrated]);
  saveDentalDraft(KEY, good);
  expect(loadDentalDraft(KEY)?.cards[0].measurement.error_mm).toEqual([1.2, 1.1, 1.6]);
  const bad = (change: (m: any) => void) => {
    const copy = structuredClone(good) as any;
    change(copy.cards[0].measurement);
    saveDentalDraft(KEY, copy);
    return loadDentalDraft(KEY);
  };
  expect(bad((m) => (m.error_mm = [-1, 1, 1]))).toBeNull();
  expect(bad((m) => (m.calibration_version = ""))).toBeNull();
  expect(bad((m) => (m.calibration_samples = 0))).toBeNull();
  expect(bad((m) => (m.reliability = "mock"))).toBeNull(); // mock needs a mock- version
  expect(bad((m) => (m.reliability = "not_computed"))).toBeNull();
  expect(bad((m) => ((m.error_mm = null), (m.reliability = "low")))).toBeNull();
});

it("shows an indeterminate progressbar with elapsed time while AI inference is running", async () => {
  let resolveAnalyze!: (value: unknown) => void;
  let capturedRequestId = "";
  const pending = new Promise((resolve) => {
    resolveAnalyze = resolve;
  });
  const api = {
    getSession: () => ({ uid: "u1" }),
    post: vi.fn((path: string, body: { request_id?: string }) => {
      if (path.endsWith("/analyze")) {
        capturedRequestId = body.request_id ?? "";
        return pending;
      }
      return Promise.resolve({ source: { ...base, request_id: body.request_id }, cards: [], arch: null, version_token: "v1", revision: 1 });
    }),
  } as any;
  render(
    <DentalPanel
      source={dicom}
      api={api}
      measurement
      panorama={false}
      aiMode="runtime"
      draft={draftOf([])}
      position={null}
      onDraft={vi.fn()}
      onMove={vi.fn()}
      savedDraft={() => null}
      onForget={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "AI 예측 불러오기" }));
  expect(screen.getByRole("progressbar")).toBeTruthy();
  expect(screen.getByText(/경과/)).toBeTruthy();
  resolveAnalyze({ source: { ...base, request_id: capturedRequestId }, status: "ok", fallback: null, cards: [] });
  await waitFor(() => expect(screen.queryByRole("progressbar")).toBeNull());
});
