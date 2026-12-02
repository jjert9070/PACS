import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { PanoramaSection } from "./PanoramaSection";
import type { DentalDraft, Guide, LocateResult, PanoramaResult, Send } from "./dental";

const source: DentalDraft["source"] = {
  request_id: "request", series_uid: "2.25.1", frame_of_reference_uid: "2.25.2",
  source_snapshot_id: "original", shape: [8, 8, 12], spacing_mm: [1, 1, 1], center_lps: [0, 0, 0],
};
const draft: DentalDraft = {
  source, cards: [], arch: null, version: null, revision: 0, dirty: false, pending: null,
};
const guide: Guide = {
  source, width: 12, height: 8, index: 0, slice_count: 8, png_b64: "guide",
  origin_lps: [0, 0, 0], row_step_lps: [0, 1, 0], column_step_lps: [1, 0, 0], up: [0, 0, 1],
};
const built: PanoramaResult = {
  source, artifact_id: "artifact", sampling_id: "sampling", width: 12, height: 8,
  png_b64: "panorama", valid_fraction: 1, sampled_thickness_mm: 8, overlay: [],
  spec: {
    control_points: [[1, 1, 0], [5, 2, 0], [10, 1, 0]],
    above_mm: 20, below_mm: 20, thickness_mm: 8, step_mm: 0.3, mode: "mean",
  },
};
const location: LocateResult = {
  request_id: "request", artifact_id: built.artifact_id, sampling_id: built.sampling_id,
  series_uid: source.series_uid, row: 3, col: 5, depth_mm: 0, depth_source: "curve",
  point_lps: [1, 2, 3], in_slab: true,
  cross_section: { center_mm: [1, 2, 3], normal: [1, 0, 0], up: [0, 0, 1] },
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}

async function openPanorama() {
  let rebuild: Promise<PanoramaResult> | null = null;
  let locate = Promise.resolve(location);
  const request = vi.fn(async (path: string, _body?: object) => {
    switch (path) {
      case "dental-panorama/guide": return guide;
      case "dental-panorama/auto-curve":
        return { source, status: "ok", control_points: built.spec.control_points };
      case "dental-panorama/reconstruct": return rebuild ?? built;
      case "dental-panorama/locate": return locate;
      default: throw Error(path);
    }
  });
  const onMove = vi.fn();
  const crossSection = vi.fn(async () => ({ png_b64: "section" }));
  const props = {
    draft, busy: false, send: request as Send, onMove, crossSection, onArch: vi.fn(),
    run: (_label: string, work: () => Promise<void>) => work(),
  };
  const view = render(<PanoramaSection {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "축상 영상 열기" }));
  fireEvent.click(await screen.findByRole("button", { name: "자동 곡선 추출" }));
  const build = screen.getByRole("button", { name: "파노라마 만들기" });
  await waitFor(() => expect(build).toBeEnabled());
  fireEvent.click(build);
  const image = await screen.findByLabelText("파노라마 위치 선택");
  vi.spyOn(image, "getBoundingClientRect").mockReturnValue(new DOMRect(10, 20, 60, 40));
  const point = () => fireEvent.pointerDown(image, { button: 0, clientX: 37.5, clientY: 37.5 });
  return {
    request, onMove, crossSection, point, build,
    deferLocation: (value: Promise<LocateResult>) => { locate = value; },
    deferRebuild: (value: Promise<PanoramaResult>) => { rebuild = value; },
    switchOriginal: () => view.rerender(<PanoramaSection {...props} draft={{ ...draft,
      source: { ...source, source_snapshot_id: "updated-original" },
    }} />),
  };
}

it("maps a scaled image click and rejects the wrong artifact even if sampling is unchanged", async () => {
  const harness = await openPanorama();
  harness.deferLocation(Promise.resolve({ ...location, artifact_id: "obsolete" }));
  await act(async () => { harness.point(); });
  expect(harness.request).toHaveBeenLastCalledWith("dental-panorama/locate", {
    artifact_id: built.artifact_id, row: 3, col: 5,
  });
  expect(harness.onMove).not.toHaveBeenCalled();
  harness.deferLocation(Promise.resolve(location));
  await act(async () => { harness.point(); });
  expect(harness.onMove).toHaveBeenCalledWith(location.point_lps);
  expect(harness.crossSection).toHaveBeenCalledWith(location.cross_section);
});

it("invalidates a pending location immediately when reconstruction starts", async () => {
  const harness = await openPanorama();
  const pending = deferred<LocateResult>();
  const replacement = deferred<PanoramaResult>();
  harness.deferLocation(pending.promise);
  harness.deferRebuild(replacement.promise);
  harness.point();
  fireEvent.click(harness.build);
  await act(async () => { pending.resolve(location); });
  expect(harness.onMove).not.toHaveBeenCalled();
  await act(async () => { replacement.resolve({ ...built, artifact_id: "new-artifact" }); });
});

it("clears a prior guide, image, and pending movement when the originals change", async () => {
  const harness = await openPanorama();
  const pending = deferred<LocateResult>();
  harness.deferLocation(pending.promise);
  harness.point();
  harness.switchOriginal();
  await act(async () => { pending.resolve(location); });
  expect(harness.onMove).not.toHaveBeenCalled();
  expect(screen.queryByLabelText("파노라마 위치 선택")).toBeNull();
  expect(screen.queryByLabelText("치열 곡선")).toBeNull();
});
