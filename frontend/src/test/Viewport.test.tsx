import { fireEvent, render, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ApiClient } from "../shared/api";
import { newFrame } from "../entities/report";
import type { Pane, SourceRef } from "../entities";
import { Viewport } from "../features/viewer-2d/Viewport";

const gpu = vi.hoisted(() => ({
  render: vi.fn(),
  setStack: vi.fn(async () => {}),
  getCurrentImageIdIndex: () => 0,
  setViewPresentation: () => {},
  setCamera: () => {},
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

it.each([
  ["classic CT", "1.2.840.10008.5.1.4.1.1.2", false],
  ["Enhanced CT", "1.2.840.10008.5.1.4.1.1.2.1", true],
  ["Enhanced MR", "1.2.840.10008.5.1.4.1.1.4.1", true],
])(
  "%s shows geometry only after a trusted frame is displayed",
  async (_name, sopClassUid, serverOnly) => {
    gpu.render.mockClear();
    gpu.setStack.mockClear();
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
        metadata: { center: "0", width: "10", sopClassUid },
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
      const props = {
        pane,
        api,
        active: true,
        tool: "line" as const,
        overlays: true,
        onActive: handler,
        onFrame: handler,
        onView: handler,
        onGeometry: handler,
        onSelect: handler,
        onError: handler,
      };
      const { container, rerender, unmount } = render(<Viewport {...props} />);
      const restoredPane: Pane = {
        ...pane,
        frames: {
          0: {
            ...frame,
            ref: Object.fromEntries(Object.entries(ref).reverse()) as SourceRef,
          },
        },
      };
      expect(JSON.stringify(restoredPane.frames[0].ref)).not.toBe(
        JSON.stringify(ref),
      );
      const viewport = within(
        container.getElementsByClassName("image-area")[0] as HTMLElement,
      );
      const host = container.querySelector<HTMLElement>(".cornerstone-host")!;
      if (!serverOnly) {
        await waitFor(() => expect(gpu.render).toHaveBeenCalled());
        expect(host.style.visibility).toBe("hidden");
        expect(container.querySelector(".canvas-overlay")).toBeNull();

        fireEvent(host, new Event("frame-rendered"));
        await waitFor(() => expect(host.style.visibility).toBe("visible"));
        expect(container.querySelector(".canvas-overlay")).not.toBeNull();

        rerender(<Viewport {...props} pane={restoredPane} />);
        expect(host.style.visibility).toBe("visible");
        expect(container.querySelector(".canvas-overlay")).not.toBeNull();

        fireEvent(gpu.canvas, new Event("webglcontextlost"));
      }
      let image: SVGImageElement;
      await waitFor(() => {
        image = container.querySelector("svg image")!;
        expect(image).not.toBeNull();
      });
      if (serverOnly) expect(gpu.setStack).not.toHaveBeenCalled();
      expect(host.style.visibility).toBe("hidden");
      expect(
        viewport.getByText("현재 프레임을 표시하는 중입니다."),
      ).toBeVisible();
      expect(container.querySelector("svg image + g")).toBeNull();
      expect(viewport.queryByText(/45.*°/)).toBeNull();

      fireEvent.load(image!);
      expect(
        viewport.queryByText("현재 프레임을 표시하는 중입니다."),
      ).toBeNull();
      expect(container.querySelector("svg image + g")).not.toBeNull();
      expect(viewport.getByText(/45.*°/)).toBeVisible();
      rerender(<Viewport {...props} pane={restoredPane} />);
      expect(
        viewport.queryByText("현재 프레임을 표시하는 중입니다."),
      ).toBeNull();
      expect(api.binary).toHaveBeenCalledTimes(1);
      unmount();
    } finally {
      resizeObserver.unstubAllGlobals();
    }
  },
);

it("shows selected object quick HUD and opens right-click quick toolbox on short right-click", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    {} as WebGL2RenderingContext,
  );
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:synthetic-frame-2");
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
    width: 100,
    height: 100,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const frame = newFrame(ref);
  frame.annotations = [
    {
      schema: "pacs_annotation_v1",
      annotation_id: "ann-line-1",
      source_ref: ref,
      kind: "line",
      points: [
        [10, 10],
        [50, 10],
      ],
      label: "병변 길이",
      calibration: {},
      measurement: {
        pixel_value: 40,
        pixel_unit: "px",
        physical_value: 20.5,
        physical_unit: "mm",
        calibration_status: "verified",
        calibration_reason: "",
        method_version: "b_v1",
      },
    },
  ];
  frame.drawings = [
    {
      id: "polygon-1",
      kind: "polygon",
      points: [
        [23, 18],
        [33, 18],
        [29, 24],
      ],
      areaPx: 30,
      perimeterPx: 25,
      areaMm2: null,
      perimeterMm: null,
      color: "#f43f5e",
      label: "다각형 ROI",
    },
  ];
  const pane: Pane = {
    id: "qa-hud",
    source: {
      blob: new Blob(),
      hash: "synthetic-2",
      frameCount: 1,
      columns: 100,
      rows: 100,
      metadata: { center: "40", width: "400" },
      study: { study_id: "2.25.1", issuer: "QA", patient_id: "P1" },
      modality: "CT",
      series: {
        study_id: "2.25.1",
        series_id: "2.25.2",
        modality: "CT",
        body_region: "CHEST",
      },
      instance: {
        sop_uid: "2.25.3",
        sop_class_uid: "1.2.840.10008.5.1.4.1.1.2",
        frame_count: 1,
        modality: "CT",
        body_region: "CHEST",
        original_key: "synthetic.dcm",
      },
    },
    frames: { 0: frame },
    frame: 0,
    selected: "ann-line-1",
    error: null,
    viewRevision: 0,
    generation: 0,
  };
  const api = new ApiClient();
  const onToolChange = vi.fn();
  const onErase = vi.fn();
  const onSelect = vi.fn();
  const handler = vi.fn();
  const resizeObserver = vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  (gpu as any).canvasToWorld = (p: number[]) => [p[0], p[1], 0];
  (gpu as any).getImageData = () => ({
    imageData: {
      worldToIndex: (p: number[]) => p,
      indexToWorld: (p: number[]) => p,
    },
  });
  (gpu as any).worldToCanvas = (p: number[]) => [p[0], p[1]];
  try {
    const { container, unmount } = render(
      <Viewport
        pane={pane}
        api={api}
        active
        tool="select"
        overlays
        onActive={handler}
        onFrame={handler}
        onView={handler}
        onGeometry={handler}
        onSelect={onSelect}
        onErase={onErase}
        onToolChange={onToolChange}
        onError={handler}
      />,
    );
    const host = container.querySelector<HTMLElement>(".cornerstone-host")!;
    await waitFor(() => expect(gpu.render).toHaveBeenCalled());
    fireEvent(host, new Event("frame-rendered"));

    const hud = await waitFor(() => {
      const el = container.querySelector<HTMLElement>(".selected-object-hud");
      expect(el).not.toBeNull();
      return el!;
    });
    expect(within(hud).getByText("20.5 mm")).toBeVisible();
    fireEvent.click(within(hud).getByRole("button", { name: "삭제 (Del)" }));
    expect(onErase).toHaveBeenCalledWith("ann-line-1");

    const area = container.querySelector<HTMLElement>(".image-area")!;
    area.setPointerCapture = vi.fn();
    fireEvent.pointerDown(area, {
      button: 2,
      clientX: 50,
      clientY: 50,
      pointerId: 1,
    });
    fireEvent.pointerUp(area, {
      button: 2,
      clientX: 51,
      clientY: 51,
      pointerId: 1,
    });

    const menu = await waitFor(() => {
      const el = document.querySelector<HTMLElement>(".viewport-context-menu");
      expect(el).not.toBeNull();
      return el!;
    });
    fireEvent.click(within(menu).getByRole("menuitem", { name: "이동 (P)" }));
    expect(onToolChange).toHaveBeenCalledWith("pan");

    const pointer = (x: number, y: number) => ({
      button: 0,
      clientX: x,
      clientY: y,
      pointerId: 1,
      altKey: true,
    });
    const lasso = () => {
      fireEvent.pointerDown(area, pointer(5, 5));
      fireEvent.pointerMove(area, pointer(42, 5));
      fireEvent.pointerMove(area, pointer(42, 30));
      fireEvent.pointerMove(area, pointer(5, 30));
    };
    lasso();
    expect(
      container.querySelectorAll('[data-selection="preview"]'),
    ).toHaveLength(2);
    fireEvent.pointerCancel(area, pointer(5, 5));
    expect(
      container.querySelectorAll('[data-selection="preview"]'),
    ).toHaveLength(0);

    lasso();
    fireEvent.pointerUp(area, pointer(5, 5));
    expect(
      container.querySelectorAll('[data-selection="selected"]'),
    ).toHaveLength(2);
    expect(
      container.querySelectorAll('[data-vertex-state="selected"] circle'),
    ).toHaveLength(0);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onErase).toHaveBeenLastCalledWith(["ann-line-1", "polygon-1"]);
    unmount();
  } finally {
    resizeObserver.unstubAllGlobals();
  }
});

it("supports inline callout color and meaning editing, double-click note edit, and clinical measurement tools", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    {} as WebGL2RenderingContext,
  );
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:synthetic-frame-3");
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
    width: 100,
    height: 100,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const frame = newFrame(ref);
  frame.drawings = [
    {
      id: "note-1",
      kind: "note",
      point: [30, 30],
      text: "초기 메모",
      color: "#fde047",
    },
  ];
  const pane: Pane = {
    id: "qa-clinical",
    source: {
      blob: new Blob(),
      hash: "synthetic-3",
      frameCount: 1,
      columns: 100,
      rows: 100,
      metadata: { center: "40", width: "400" },
      study: { study_id: "2.25.1", issuer: "QA", patient_id: "P1" },
      modality: "CT",
      series: {
        study_id: "2.25.1",
        series_id: "2.25.2",
        modality: "CT",
        body_region: "CHEST",
      },
      instance: {
        sop_uid: "2.25.3",
        sop_class_uid: "1.2.840.10008.5.1.4.1.1.2",
        frame_count: 1,
        modality: "CT",
        body_region: "CHEST",
        original_key: "synthetic.dcm",
      },
    },
    frames: { 0: frame },
    frame: 0,
    selected: "note-1",
    error: null,
    viewRevision: 0,
    generation: 0,
  };
  const api = new ApiClient();
  const onDrawing = vi.fn();
  const onUpdateDrawing = vi.fn();
  const handler = vi.fn();
  const resizeObserver = vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  const scalars = new Int16Array(100 * 100).fill(45);
  (gpu as any).canvasToWorld = (p: number[]) => [p[0], p[1], 0];
  (gpu as any).getImageData = () => ({
    imageData: {
      worldToIndex: (p: number[]) => [p[0], p[1], 0],
      indexToWorld: (p: number[]) => p,
      getDimensions: () => [100, 100, 1],
      getPointData: () => ({
        getScalars: () => ({ getData: () => scalars }),
      }),
    },
  });
  (gpu as any).worldToCanvas = (p: number[]) => [p[0], p[1]];
  try {
    const { container, rerender, unmount } = render(
      <Viewport
        pane={pane}
        api={api}
        active
        tool="select"
        overlays
        onActive={handler}
        onFrame={handler}
        onView={handler}
        onGeometry={handler}
        onDrawing={onDrawing}
        onUpdateDrawing={onUpdateDrawing}
        onSelect={handler}
        onError={handler}
      />,
    );
    const host = container.querySelector<HTMLElement>(".cornerstone-host")!;
    await waitFor(() => expect(gpu.render).toHaveBeenCalled());
    fireEvent(host, new Event("frame-rendered"));

    const area = container.querySelector<HTMLElement>(".image-area")!;
    area.setPointerCapture = vi.fn();
    area.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 400,
        height: 400,
        right: 400,
        bottom: 400,
        x: 0,
        y: 0,
        toJSON: () => {},
      }) as DOMRect;

    // 1. Double-click existing note on canvas to edit inline (meaning + text + color)
    fireEvent.doubleClick(area, { clientX: 30, clientY: 30 });
    const editor = await waitFor(() => {
      const el = document.querySelector<HTMLFormElement>(".callout-editor");
      expect(el).not.toBeNull();
      return el!;
    });
    fireEvent.click(within(editor).getByRole("button", { name: "병변 의심" }));
    fireEvent.change(within(editor).getByLabelText("주석 메모 입력"), {
      target: { value: "수정된 메모" },
    });
    fireEvent.submit(editor);
    expect(onUpdateDrawing).toHaveBeenCalledWith(
      expect.objectContaining({
        id: "note-1",
        kind: "note",
        meaning: "병변 의심",
        text: "수정된 메모",
        color: "#f43f5e",
      }),
    );

    // 2. Spot probe click reads scalar HU value
    rerender(
      <Viewport
        pane={pane}
        api={api}
        active
        tool="probe"
        overlays
        onActive={handler}
        onFrame={handler}
        onView={handler}
        onGeometry={handler}
        onDrawing={onDrawing}
        onUpdateDrawing={onUpdateDrawing}
        onSelect={handler}
        onError={handler}
      />,
    );
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 50,
      clientY: 50,
      pointerId: 2,
    });
    expect(onDrawing).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "probe",
        point: [50, 50],
        value: 45,
        unit: "HU",
      }),
    );

    // 3. Bidirectional RECIST drag creates long + perpendicular short axis
    rerender(
      <Viewport
        pane={pane}
        api={api}
        active
        tool="bidirectional"
        overlays
        onActive={handler}
        onFrame={handler}
        onView={handler}
        onGeometry={handler}
        onDrawing={onDrawing}
        onUpdateDrawing={onUpdateDrawing}
        onSelect={handler}
        onError={handler}
      />,
    );
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 20,
      clientY: 50,
      pointerId: 3,
    });
    fireEvent.pointerUp(area, {
      button: 0,
      clientX: 60,
      clientY: 50,
      pointerId: 3,
    });
    expect(onDrawing).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "bidirectional",
        longPx: 40,
      }),
    );
    unmount();
  } finally {
    resizeObserver.unstubAllGlobals();
  }
});

it("edits contour vertices without deleting fixed-shape control points or locked objects", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    {} as WebGL2RenderingContext,
  );
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:synthetic-frame-3");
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
    width: 100,
    height: 100,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const frame = newFrame(ref);
  frame.drawings = [
    {
      id: "polygon-1",
      kind: "polygon",
      points: [
        [20, 20],
        [80, 20],
        [80, 80],
        [20, 80],
      ],
      areaPx: 3600,
      areaMm2: null,
      perimeterPx: 240,
      perimeterMm: null,
      label: "QA polygon",
      color: "#fff",
    },
  ];
  const pane: Pane = {
    id: "qa-clinical",
    source: {
      blob: new Blob(),
      hash: "synthetic-3",
      frameCount: 1,
      columns: 100,
      rows: 100,
      metadata: { center: "40", width: "400" },
      study: { study_id: "2.25.1", issuer: "QA", patient_id: "P1" },
      modality: "CT",
      series: {
        study_id: "2.25.1",
        series_id: "2.25.2",
        modality: "CT",
        body_region: "CHEST",
      },
      instance: {
        sop_uid: "2.25.3",
        sop_class_uid: "1.2.840.10008.5.1.4.1.1.2",
        frame_count: 1,
        modality: "CT",
        body_region: "CHEST",
        original_key: "synthetic.dcm",
      },
    },
    frames: { 0: frame },
    frame: 0,
    selected: "polygon-1",
    error: null,
    viewRevision: 0,
    generation: 0,
  };
  const api = new ApiClient();
  const onDrawing = vi.fn();
  const onUpdateDrawing = vi.fn();
  const handler = vi.fn();
  const resizeObserver = vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  const scalars = new Int16Array(100 * 100).fill(45);
  (gpu as any).canvasToWorld = (p: number[]) => [p[0], p[1], 0];
  (gpu as any).getImageData = () => ({
    imageData: {
      worldToIndex: (p: number[]) => [p[0], p[1], 0],
      indexToWorld: (p: number[]) => p,
      getDimensions: () => [100, 100, 1],
      getPointData: () => ({
        getScalars: () => ({ getData: () => scalars }),
      }),
    },
  });
  (gpu as any).worldToCanvas = (p: number[]) => [p[0], p[1]];
  const onErase = vi.fn();
  const onUpdateAnnotation = vi.fn();
  const onVisibilityChange = vi.fn();
  const onToggleAnnotationsHidden = vi.fn();
  const bubbledDelete = vi.fn();
  let locked = false;
  let allHidden = false;
  let isActive = true;
  let tool: React.ComponentProps<typeof Viewport>["tool"] = "select";
  const props = () => (
    <Viewport
      pane={pane}
      api={api}
      active={isActive}
      tool={tool}
      overlays
      annotationsHidden={allHidden}
      annotationsLocked={locked}
      onActive={handler}
      onFrame={handler}
      onView={handler}
      onGeometry={handler}
      onUpdateAnnotation={onUpdateAnnotation}
      onDrawing={onDrawing}
      onUpdateDrawing={onUpdateDrawing}
      onSelect={handler}
      onErase={onErase}
      onVisibilityChange={onVisibilityChange}
      onToggleAnnotationsHidden={onToggleAnnotationsHidden}
      onError={handler}
    />
  );
  const { container, rerender, unmount } = render(props());
  try {
    const host = container.querySelector<HTMLElement>(".cornerstone-host")!;
    await waitFor(() => expect(gpu.render).toHaveBeenCalled());
    fireEvent(host, new Event("frame-rendered"));
    const area = container.querySelector<HTMLElement>(".image-area")!;
    area.setPointerCapture = vi.fn();
    area.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 400,
        height: 400,
        right: 400,
        bottom: 400,
        x: 0,
        y: 0,
        toJSON: () => {},
      }) as DOMRect;
    const click = (x: number, y: number, ctrlKey = false) => {
      fireEvent.pointerDown(area, {
        button: 0,
        clientX: x,
        clientY: y,
        pointerId: 1,
        ctrlKey,
      });
      fireEvent.pointerUp(area, {
        button: 0,
        clientX: x,
        clientY: y,
        pointerId: 1,
        ctrlKey,
      });
    };
    const acceptUpdate = () => {
      const updated = onUpdateDrawing.mock.lastCall![0];
      frame.drawings = [updated];
      onUpdateDrawing.mockClear();
      rerender(props());
      return updated;
    };
    // Adding on a straight edge preserves area, including the closing edge.
    click(50, 20, true);
    expect(onUpdateDrawing).toHaveBeenCalledWith(
      expect.objectContaining({
        points: [
          [20, 20],
          [50, 20],
          [80, 20],
          [80, 80],
          [20, 80],
        ],
        areaPx: 3600,
      }),
    );
    acceptUpdate();
    click(20, 50, true);
    expect(onUpdateDrawing.mock.lastCall![0].points).toEqual([
      [20, 20],
      [50, 20],
      [80, 20],
      [80, 80],
      [20, 80],
      [20, 50],
    ]);
    acceptUpdate();
    click(20, 50, true);
    expect(acceptUpdate().points).toHaveLength(5);
    // Delete acts on the selected point and never reaches whole-object Delete.
    window.addEventListener("keydown", bubbledDelete);
    click(50, 20);
    expect(
      container.querySelector('[data-control-selected="true"]'),
    ).not.toBeNull();
    fireEvent.keyDown(window, { key: "Delete" });
    expect(bubbledDelete).not.toHaveBeenCalled();
    expect(acceptUpdate().points).toHaveLength(4);
    click(20, 20, true);
    expect(acceptUpdate().points).toHaveLength(3);
    click(80, 20, true);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    expect(onErase).not.toHaveBeenCalled();
    // Dragging a handle must commit under the same stable source key.
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 80,
      clientY: 20,
      pointerId: 2,
    });
    fireEvent.pointerMove(area, {
      button: 0,
      clientX: 70,
      clientY: 20,
      pointerId: 2,
    });
    fireEvent.pointerUp(area, {
      button: 0,
      clientX: 70,
      clientY: 20,
      pointerId: 2,
    });
    expect(onUpdateDrawing.mock.lastCall![0].points[0]).toEqual([70, 20]);
    acceptUpdate();
    // Circle handles are movable but cannot be deleted, with no message.
    frame.drawings = [
      {
        id: "circle",
        kind: "circle3",
        points: [
          [20, 50],
          [50, 20],
          [80, 50],
        ],
        center: [50, 50],
        radiusPx: 30,
        radiusMm: null,
        color: "#fff",
        label: "QA circle",
      },
    ];
    pane.selected = "circle";
    rerender(props());
    click(20, 50);
    handler.mockClear();
    bubbledDelete.mockClear();
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    expect(onErase).not.toHaveBeenCalled();
    expect(handler).not.toHaveBeenCalled();
    expect(bubbledDelete).not.toHaveBeenCalled();
    // Returning to a whole-object selection lets the parent handle Delete.
    click(50, 50);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(bubbledDelete).toHaveBeenCalledOnce();
    // Locked annotations and inactive panes do not accept contour edits.
    frame.drawings = [
      {
        id: "line",
        kind: "polyline",
        points: [
          [20, 20],
          [50, 20],
          [80, 20],
        ],
        lengthPx: 60,
        lengthMm: null,
        color: "#fff",
        label: "QA line",
      },
    ];
    pane.selected = "line";
    locked = true;
    rerender(props());
    click(35, 20, true);
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    locked = false;
    isActive = false;
    rerender(props());
    click(35, 20, true);
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    locked = false;
    isActive = true;
    rerender(props());
    click(50, 20, true);
    expect(acceptUpdate().points).toEqual([
      [20, 20],
      [80, 20],
    ]);
    expect(
      container.querySelector('polyline[points="20,20 80,20"]'),
    ).not.toBeNull();
    click(20, 20, true);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    expect(onErase).not.toHaveBeenCalled();
    frame.drawings = [];
    frame.annotations = [
      {
        schema: "pacs_annotation_v1",
        annotation_id: "qa-line",
        source_ref: ref,
        kind: "line",
        points: [
          [10, 10],
          [50, 10],
        ],
        label: "병변 길이",
        calibration: {},
        measurement: {
          pixel_value: 40,
          pixel_unit: "px",
          physical_value: 20.5,
          physical_unit: "mm",
          calibration_status: "verified",
          calibration_reason: "",
          method_version: "b_v1",
        },
      },
    ];
    pane.selected = "qa-line";
    rerender(props());
    expect(
      container
        .querySelector('[data-vertex-state="selected"]')
        ?.querySelectorAll("circle"),
    ).toHaveLength(2);
    expect(container.querySelectorAll('[data-ruler-cap="true"]')).toHaveLength(
      2,
    );
    expect(
      container.querySelector('[data-ruler-label="true"] text'),
    ).toHaveTextContent("20.5 mm");
    // Dragging a line endpoint in Select mode commits updated geometry via onUpdateAnnotation.
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 50,
      clientY: 10,
      pointerId: 5,
    });
    fireEvent.pointerMove(area, {
      button: 0,
      clientX: 70,
      clientY: 10,
      pointerId: 5,
    });
    fireEvent.pointerUp(area, {
      button: 0,
      clientX: 70,
      clientY: 10,
      pointerId: 5,
    });
    expect(onUpdateAnnotation).toHaveBeenCalledWith(
      "qa-line",
      expect.objectContaining({
        kind: "line",
        points: [
          [10, 10],
          [70, 10],
        ],
      }),
    );
    onUpdateAnnotation.mockClear();
    // Box-selecting control points must never delete the entire polygon.
    frame.annotations = [];
    frame.drawings = [
      {
        id: "multi",
        kind: "polygon",
        points: [
          [20, 20],
          [50, 20],
          [80, 20],
          [80, 80],
          [50, 80],
          [20, 80],
        ],
        areaPx: 3600,
        areaMm2: null,
        perimeterPx: 240,
        perimeterMm: null,
        label: "多点 QA",
        color: "#fff",
      },
    ];
    pane.selected = "multi";
    rerender(props());
    fireEvent.click(
      within(container).getByRole("button", { name: "점 선택 OFF" }),
    );
    const lasso = (path: number[][], cancel = false) => {
      const event = ([clientX, clientY]: number[]) => ({
        button: 0,
        pointerId: 3,
        altKey: true,
        clientX,
        clientY,
      });
      fireEvent.pointerDown(area, event(path[0]));
      for (const point of path.slice(1))
        fireEvent.pointerMove(area, event(point));
      if (cancel) fireEvent.pointerCancel(area, event(path.at(-1)!));
      else fireEvent.pointerUp(area, event(path.at(-1)!));
    };
    const topLeft = [
      [10, 10],
      [60, 10],
      [60, 30],
      [10, 30],
      [10, 10],
    ];
    lasso([
      [10, 10],
      [39, 39],
    ]);
    expect(
      container.querySelectorAll('[data-control-selected="true"]'),
    ).toHaveLength(0);
    lasso(topLeft, true);
    expect(
      container.querySelectorAll('[data-control-selected="true"]'),
    ).toHaveLength(0);
    lasso(topLeft);
    expect(
      container.querySelectorAll('[data-control-selected="true"]'),
    ).toHaveLength(2);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onUpdateDrawing).toHaveBeenCalledWith(
      expect.objectContaining({
        points: [
          [80, 20],
          [80, 80],
          [50, 80],
          [20, 80],
        ],
      }),
    );
    onUpdateDrawing.mockClear();
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 10,
      clientY: 10,
      pointerId: 3,
    });
    fireEvent.pointerMove(area, {
      button: 0,
      clientX: 60,
      clientY: 30,
      pointerId: 3,
    });
    fireEvent.pointerUp(area, {
      button: 0,
      clientX: 60,
      clientY: 30,
      pointerId: 3,
    });
    expect(
      container.querySelectorAll('[data-control-selected="true"]'),
    ).toHaveLength(2);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(acceptUpdate().points).toEqual([
      [80, 20],
      [80, 80],
      [50, 80],
      [20, 80],
    ]);
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 1,
      clientY: 1,
      pointerId: 3,
    });
    fireEvent.pointerMove(area, {
      button: 0,
      clientX: 99,
      clientY: 99,
      pointerId: 3,
    });
    fireEvent.pointerUp(area, {
      button: 0,
      clientX: 99,
      clientY: 99,
      pointerId: 3,
    });
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    expect(onErase).not.toHaveBeenCalled();
    // An ellipse exposes its center and four edge handles; dragging recomputes ROI statistics.
    frame.drawings = [
      {
        id: "ellipse",
        kind: "ellipse",
        bounds: [20, 20, 80, 60],
        areaPx: 1885,
        perimeterPx: 158.7,
        areaMm2: null,
        perimeterMm: null,
        label: "ellipse QA",
        color: "#fff",
      },
    ];
    pane.selected = "ellipse";
    rerender(props());
    expect(
      container
        .querySelector('[data-vertex-state="selected"]')
        ?.querySelectorAll("circle"),
    ).toHaveLength(5);
    fireEvent.pointerDown(area, {
      button: 0,
      clientX: 80,
      clientY: 40,
      pointerId: 4,
    });
    fireEvent.pointerMove(area, {
      button: 0,
      clientX: 90,
      clientY: 40,
      pointerId: 4,
    });
    fireEvent.pointerUp(area, {
      button: 0,
      clientX: 90,
      clientY: 40,
      pointerId: 4,
    });
    const ellipse = acceptUpdate();
    expect(ellipse.bounds).toEqual([20, 20, 90, 60]);
    expect(ellipse.areaPx).toBeCloseTo(2199.1, 1);
    expect(ellipse.stats.mean).toBe(45);
    expect(ellipse.stats.count).toBeGreaterThan(0);
    expect(
      container.querySelectorAll('[data-control-selected="true"]'),
    ).toHaveLength(1);
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onUpdateDrawing).not.toHaveBeenCalled();
    expect(onErase).not.toHaveBeenCalled();
    // Hiding is reversible and does not erase or edit stored geometry.
    fireEvent.click(
      within(container).getByRole("button", { name: "선택 도형 숨기기" }),
    );
    expect(onVisibilityChange).toHaveBeenLastCalledWith(["ellipse"]);
    frame.hiddenObjectIds = ["ellipse"];
    pane.selected = null;
    rerender(props());
    expect(container.querySelector('[data-overlay-id="ellipse"]')).toBeNull();
    expect(frame.drawings).toHaveLength(1);
    click(55, 40);
    expect(handler).not.toHaveBeenLastCalledWith("ellipse");
    fireEvent.click(
      within(container).getByRole("button", { name: /^다시 표시:/ }),
    );
    expect(onVisibilityChange).toHaveBeenLastCalledWith([]);
    frame.hiddenObjectIds = [];
    rerender(props());
    expect(
      container.querySelector('[data-overlay-id="ellipse"]'),
    ).not.toBeNull();
    // Temporarily hiding all annotations also exposes them in the hidden-object list.
    allHidden = true;
    rerender(props());
    expect(container.querySelector('[data-overlay-id="ellipse"]')).toBeNull();
    expect(within(container).getByText("숨긴 도형 1개")).not.toBeNull();
    fireEvent.click(
      within(container).getByRole("button", { name: /^다시 표시:/ }),
    );
    expect(onToggleAnnotationsHidden).toHaveBeenCalledOnce();
    allHidden = false;
    rerender(props());
    expect(container.querySelector('[data-overlay-id="ellipse"]')).not.toBeNull();

    tool = "pen";
    rerender(props());
    const drag = (x: number, y: number, button = 0) => ({
      button, clientX: x, clientY: y, pointerId: 7,
    });
    fireEvent.pointerDown(area, drag(30, 30));
    fireEvent.pointerMove(area, drag(65, 60));
    expect(container.querySelector(".canvas-overlay path")).not.toBeNull();
    onDrawing.mockClear();

    allHidden = true;
    rerender(props());
    expect(container.querySelector(".canvas-overlay path")).toBeNull();
    fireEvent.pointerUp(area, drag(65, 60));
    fireEvent.pointerDown(area, drag(35, 35));
    fireEvent.pointerMove(area, drag(70, 65));
    fireEvent.pointerUp(area, drag(70, 65));
    expect(onDrawing).not.toHaveBeenCalled();

    tool = "stamp";
    rerender(props());
    click(50, 50);
    expect(onDrawing).not.toHaveBeenCalled();

    tool = "pan";
    rerender(props());
    handler.mockClear();
    fireEvent.pointerDown(area, drag(30, 30));
    fireEvent.pointerMove(area, drag(65, 60));
    fireEvent.pointerUp(area, drag(65, 60));
    expect(handler).toHaveBeenCalledWith(expect.objectContaining({ pan: [35, 30] }));

    tool = "pen";
    allHidden = false;
    rerender(props());
    expect(container.querySelector(".canvas-overlay path")).toBeNull();
    fireEvent.pointerDown(area, drag(30, 30));
    fireEvent.pointerMove(area, drag(65, 60));
    fireEvent.pointerUp(area, drag(65, 60));
    expect(onDrawing).toHaveBeenCalledWith(expect.objectContaining({ kind: "pen" }));

    tool = "select";
    frame.drawings = [{
      id: "pen-transform",
      kind: "pen",
      points: [[20, 20], [80, 20]],
      color: "#fff",
      label: "QA pen",
    }];
    pane.selected = "pen-transform";
    rerender(props());
    fireEvent.click(within(container).getByRole("button", { name: "도형 오른쪽 15°" }));
    expect(acceptUpdate().points).toEqual([[21, 12], [79, 28]]);
    fireEvent.click(within(container).getByRole("button", { name: "도형 확대" }));
    expect(acceptUpdate().points).toEqual([[18, 11], [82, 29]]);
    locked = true;
    rerender(props());
    expect(within(container).queryByRole("button", { name: "도형 확대" })).toBeNull();
  } finally {
    window.removeEventListener("keydown", bubbledDelete);
    unmount();
    resizeObserver.unstubAllGlobals();
  }
});
