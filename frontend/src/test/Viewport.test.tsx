import { fireEvent, render, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ApiClient } from "../api";
import { newFrame } from "../model";
import type { Pane, SourceRef } from "../types";
import { Viewport } from "../Viewport";

const gpu = vi.hoisted(() => ({
  render: vi.fn(),
  setStack: vi.fn(async () => {}),
  getCurrentImageIdIndex: () => 0,
  setViewPresentation: () => {},
  setPan: () => {},
  setProperties: () => {},
  resetProperties: () => {},
  canvas: document.createElement("canvas"),
}));

vi.mock("@cornerstonejs/core", () => ({
  init: async () => {},
  cache: { setMaxCacheSize: () => {}, removeImageLoadObject: () => {} },
  Enums: {
    ViewportType: { STACK: "stack" },
    Events: { IMAGE_RENDERED: "frame-rendered" },
  },
  RenderingEngine: class {
    enableElement() {}
    getViewport() {
      return gpu;
    }
    getOffscreenMultiRenderWindow() {
      return { getOpenGLRenderWindow: () => ({ getCanvas: () => gpu.canvas }) };
    }
    destroy() {}
  },
}));
vi.mock("@cornerstonejs/dicom-image-loader", () => ({
  init: () => {},
  wadouri: { fileManager: { add: () => "dicomfile:1", remove: () => {} } },
}));
vi.mock("@cornerstonejs/tools", () => ({ init: async () => {} }));

it("shows geometry only after GPU render or successful server PNG decode", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    {} as WebGL2RenderingContext,
  );
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:synthetic-frame");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  const ref: SourceRef = {
    schema: "pacs_source_ref_v1",
    owner_uid: "owner",
    project_id: "qa",
    patient_issuer: "QA",
    patient_id: "P1",
    study_id: "2.25.1",
    series_id: "2.25.2",
    object_id: "2.25.3",
    source_id: "synthetic",
    file_format: "DICOM",
    frame_index: 0,
    width: 16,
    height: 16,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const frame = newFrame(ref);
  frame.drawings = [
    {
      id: "angle",
      kind: "angle",
      points: [
        [1, 1],
        [3, 3],
        [6, 3],
      ],
      degrees: 45,
      color: "#fff",
      label: "Test angle",
    },
  ];
  const pane: Pane = {
    id: "qa",
    source: {
      blob: new Blob(),
      hash: "synthetic",
      frameCount: 1,
      columns: 16,
      rows: 16,
      metadata: { center: "0", width: "10" },
      study: { study_id: "2.25.1", issuer: "QA", patient_id: "P1" },
      modality: "CT",
      series: {
        study_id: "2.25.1",
        series_id: "2.25.2",
        modality: "CT",
        body_region: "HEAD",
      },
      instance: {
        sop_uid: "2.25.3",
        sop_class_uid: "1.2.840.10008.5.1.4.1.1.2",
        frame_count: 1,
        modality: "CT",
        body_region: "HEAD",
        original_key: "synthetic.dcm",
      },
    },
    frames: { 0: frame },
    frame: 0,
    selected: null,
    error: null,
    viewRevision: 0,
    generation: 0,
  };
  const api = new ApiClient();
  vi.spyOn(api, "binary").mockResolvedValue({
    blob: new Blob(),
    headers: new Headers(),
  });
  const handler = vi.fn();
  const resizeObserver = vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  try {
    const { container, unmount } = render(
      <Viewport
        pane={pane}
        api={api}
        active
        tool="line"
        overlays
        onActive={handler}
        onFrame={handler}
        onView={handler}
        onGeometry={handler}
        onSelect={handler}
        onError={handler}
      />,
    );
    const viewport = within(
      container.getElementsByClassName("image-area")[0] as HTMLElement,
    );
    const host = container.querySelector<HTMLElement>(".cornerstone-host")!;
    await waitFor(() => expect(gpu.render).toHaveBeenCalled());
    expect(host.style.visibility).toBe("hidden");
    expect(container.querySelector(".canvas-overlay")).toBeNull();

    fireEvent(host, new Event("frame-rendered"));
    await waitFor(() => expect(host.style.visibility).toBe("visible"));
    expect(container.querySelector(".canvas-overlay")).not.toBeNull();

    fireEvent(gpu.canvas, new Event("webglcontextlost"));
    let image: SVGImageElement;
    await waitFor(() => {
      image = container.querySelector("svg image")!;
      expect(image).not.toBeNull();
    });
    expect(host.style.visibility).toBe("hidden");
    expect(
      viewport.getByText("현재 프레임을 표시하는 중입니다."),
    ).toBeVisible();
    expect(container.querySelector("svg image + g")).toBeNull();
    expect(viewport.queryByText(/45.*°/)).toBeNull();

    fireEvent.load(image!);
    expect(viewport.queryByText("현재 프레임을 표시하는 중입니다.")).toBeNull();
    expect(container.querySelector("svg image + g")).not.toBeNull();
    expect(viewport.getByText(/45.*°/)).toBeVisible();
    unmount();
  } finally {
    resizeObserver.unstubAllGlobals();
  }
});
