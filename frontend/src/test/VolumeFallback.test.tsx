import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { VolumeView } from "../features/viewer-3d/VolumeView";
import { prefetchVolumeBundle } from "../features/viewer-3d/volumeCache";
import { ApiClient } from "../shared/api";
import type { DicomSource, Instance } from "../entities";
const source = {
  blob: new Blob(["synthetic"]),
  hash: "a".repeat(64),
  frameCount: 1,
  rows: 2,
  columns: 2,
  metadata: {},
  modality: "CT",
  study: { study_id: "s1", issuer: "H1", patient_id: "SYN" },
  series: {
    study_id: "s1",
    series_id: "se1",
    modality: "CT",
    body_region: "HEAD",
  },
  instance: {
    sop_uid: "sop1",
    frame_count: 1,
    original_key: "a".repeat(64) + ".dcm",
    sop_class_uid: "ct",
    modality: "CT",
    body_region: "HEAD",
  },
} satisfies DicomSource;
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
function bundle(sliceCount = 2) {
  const scalarCount = 4 * sliceCount;
  const bytes = new Uint8Array(4 * scalarCount);
  return {
    series_uid: "se1",
    slice_count: sliceCount,
    vtk_image_data: {
      dimensions: [2, 2, sliceCount],
      spacing: [1, 1, 1],
      origin: [0, 0, 0],
      direction: [1, 0, 0, 0, 1, 0, 0, 0, 1],
      data_range: [0, 1],
      scalars_dtype: "float32",
      scalars_length: scalarCount,
      scalars_b64: btoa(String.fromCharCode(...bytes)),
      derivation: { source: "B" },
    },
    vtk_surface_points: null,
  };
}
function sessionClient() {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  const api = new ApiClient();
  api.setSession({
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "memory",
  });
  return api;
}
function mount(api = sessionClient(), indexedOriginals?: Instance[]) {
  return render(<VolumeView api={api} source={source} indexedOriginals={indexedOriginals} onError={vi.fn()} />);
}
it("retries the volume directly when an in-flight background request fails", async () => {
  let rejectPrefetch!: (error: Error) => void;
  const pendingPrefetch = new Promise<Response>((_, reject) => {
    rejectPrefetch = reject;
  });
  let volumeCalls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/instances")) {
      return json({ instances: [{ frame_count: 3 }] });
    }
    if (path.endsWith("/vtk-bundle")) {
      return ++volumeCalls === 1 ? pendingPrefetch : json(bundle(3));
    }
    if (path.endsWith("/mpr-fallback")) {
      return json({ png_b64: "iVBORw0KGgo=", derivation: { source: "B" } });
    }
    throw Error(path);
  });

  const api = sessionClient();
  prefetchVolumeBundle(api, source);
  await waitFor(() => expect(volumeCalls).toBe(1));
  mount(api);
  rejectPrefetch(new Error("background request failed"));

  expect(await screen.findByText("로드됨 3/3")).toBeVisible();
  expect(volumeCalls).toBe(2);
  expect(screen.queryByText(/백그라운드 3D 준비가 중단/)).not.toBeInTheDocument();
});
it("starts the volume stream before a slow original listing finishes", async () => {
  let resolveList!: (response: Response) => void;
  const pendingList = new Promise<Response>((resolve) => {
    resolveList = resolve;
  });
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/instances")) return pendingList;
    if (path.endsWith("/vtk-bundle")) return json(bundle());
    if (path.endsWith("/mpr-fallback")) {
      return json({ png_b64: "iVBORw0KGgo=", derivation: {} });
    }
    throw Error(path);
  });
  mount();
  await waitFor(() => expect(fetch.mock.calls.some(([path]) => String(path).endsWith("/vtk-bundle"))).toBe(true));
  resolveList(json({ instances: [source.instance, { ...source.instance, sop_uid: "sop2" }] }));
  expect(await screen.findByText("로드됨 2/2")).toBeVisible();
});
it("reuses the verified native stack instead of listing its originals again", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.endsWith("/vtk-bundle")) return json(bundle());
    if (path.endsWith("/mpr-fallback")) {
      return json({ png_b64: "iVBORw0KGgo=", derivation: {} });
    }
    throw Error(path);
  });
  mount(sessionClient(), [source.instance, { ...source.instance, sop_uid: "sop2" }]);
  expect(await screen.findByText("로드됨 2/2")).toBeVisible();
  expect(fetch.mock.calls.some(([path]) => String(path).includes("/instances"))).toBe(false);
});
it("loads every source page, falls back without WebGL and retries a failed slice without displaying an old image", async () => {
  const calls: string[] = [];
  let fail = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    calls.push(path);
    if (path.includes("/instances"))
      return json({
        instances: [{ frame_count: 1 }],
        next_page_token: path.includes("page_token") ? "" : "second",
      });
    if (path.endsWith("/vtk-bundle")) return json(bundle());
    if (path.endsWith("/mpr-fallback"))
      return fail
        ? json({ detail: "unavailable" }, 503)
        : json({ png_b64: "iVBORw0KGgo=", derivation: { source: "B" } });
    throw Error(path);
  });
  mount();
  await screen.findByText(/단면 조회 실패/);
  expect(calls.filter((x) => x.includes("/instances"))).toHaveLength(2);
  expect(screen.getByText("로드됨 2/2")).toBeVisible();
  expect(screen.queryByRole("img", { name: /파생 영상, 단면/ })).toBeNull();
  expect(screen.getByText(/단면 조회 실패/)).toHaveTextContent("Orthanc");
  expect(screen.queryByText(/2장 이상의 연속 단면/)).toBeNull();
  fail = false;
  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: "단면 다시 요청" }));
  await screen.findByRole("img", { name: /axial orthogonal 파생 영상/ });
  expect(screen.queryByText(/단면 조회 실패/)).toBeNull();
});
it("aborts an in-flight volume request when the source view unmounts", async () => {
  let signal: AbortSignal | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (String(input).includes("/instances"))
      return json({ instances: [{ frame_count: 1 }], next_page_token: "" });
    signal = init?.signal as AbortSignal;
    return new Promise(() => {});
  });
  const view = mount();
  await waitFor(() => expect(signal).toBeDefined());
  view.unmount();
  expect(signal!.aborted).toBe(true);
});
