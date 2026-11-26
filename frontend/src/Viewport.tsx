import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiClient, query, seriesPath } from "./api";
import {
  computeAngleDegrees,
  computeCobbDegrees,
  computeCtrRatio,
  geometryFor,
  id,
  pointInImage,
} from "./model";
import { orientationLabels } from "./orientation";
import type {
  Annotation,
  DrawingOverlay,
  Geometry,
  Pane,
  Point,
  Tool,
  View,
} from "./types";

let initialization: Promise<any> | null = null;
let library: any = null;
export function clearViewerMemory() {
  if (!library) return;
  library.core.cache.purgeCache();
  library.loader.wadouri.dataSetCacheManager.purge();
  library.core.getWebWorkerManager().terminate("dicomImageLoader");
}
async function cornerstone(progress: (text: string) => void) {
  if (!initialization)
    initialization = (async () => {
      progress("GPU 코어 준비 중…");
      const core = await import("@cornerstonejs/core");
      progress("DICOM 코덱 준비 중…");
      const loader = await import("@cornerstonejs/dicom-image-loader");
      progress("뷰어 도구 준비 중…");
      const tools = await import("@cornerstonejs/tools");
      await core.init({ rendering: { webGlContextCount: 1 } } as any);
      // Part 10 blobs use wadouri's dataset metadata provider, not the WADO-RS registry.
      loader.init({ maxWebWorkers: 1, useLegacyMetadataProvider: true });
      await tools.init();
      library = { core, loader, tools };
      core.cache.setMaxCacheSize(256 * 1024 * 1024);
      return library;
    })();
  return initialization;
}

export function Viewport({
  pane,
  active,
  tool,
  api,
  overlays,
  scoutRatio,
  onActive,
  onFrame,
  onView,
  onGeometry,
  onDrawing,
  onSelect,
  onErase,
  onError,
}: {
  pane: Pane;
  active: boolean;
  tool: Tool;
  api: ApiClient;
  overlays: boolean;
  scoutRatio?: number | null;
  onActive: () => void;
  onFrame: (frame: number) => void;
  onView: (view: View) => void;
  onGeometry: (geometry: Geometry, profile: boolean) => void;
  onDrawing?: (drawing: DrawingOverlay) => void;
  onSelect: (id: string) => void;
  onErase?: (id: string) => void;
  onError: (text: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null),
    wrapper = useRef<HTMLDivElement>(null),
    loupeCanvas = useRef<HTMLCanvasElement>(null);
  const viewport = useRef<any>(null),
    runtime = useRef<any>(null);
  const current = useRef({
    pane,
    tool,
    onGeometry,
    onDrawing,
    onView,
    onFrame,
    onSelect,
    onErase,
  });
  current.current = {
    pane,
    tool,
    onGeometry,
    onDrawing,
    onView,
    onFrame,
    onSelect,
    onErase,
  };
  const [status, setStatus] = useState<"loading" | "ready" | "fallback">(
    "loading",
  );
  const [fallback, setFallback] = useState<{
    key: string;
    url: string;
    error?: string;
  }>({ key: "", url: "" }),
    [fallbackAttempt, setFallbackAttempt] = useState(0),
    [draw, setDraw] = useState<{ a: Point; b: Point } | null>(null),
    [penDraft, setPenDraft] = useState<Point[] | null>(null),
    [angleDraft, setAngleDraft] = useState<Point[]>([]),
    [angleHover, setAngleHover] = useState<Point | null>(null),
    [quadDraft, setQuadDraft] = useState<Point[]>([]),
    [quadHover, setQuadHover] = useState<Point | null>(null),
    [probe, setProbe] = useState<{
      x: number;
      y: number;
      value: number | null;
    } | null>(null),
    [loupePos, setLoupePos] = useState<Point | null>(null),
    [noteDraft, setNoteDraft] = useState<{
      point: Point;
      screen: Point;
      text: string;
    } | null>(null),
    [paint, setPaint] = useState(0);
  const [fallbackReason, setFallbackReason] = useState("");
  const [loadingStage, setLoadingStage] = useState("DICOM 디코딩 중…");
  const [loadedFrames, setLoadedFrames] = useState<Set<number>>(new Set());
  const [displayedFrame, setDisplayedFrame] = useState<number | null>(null),
    [calibration, setCalibration] = useState<{ key: string; data: any } | null>(
      null,
    );
  const renderQueue = useRef(Promise.resolve()),
    renderSerial = useRef(0);
  const renderGpuFrame = useRef<((index: number) => void) | null>(null);
  const requestServerFrame = useRef<((reason: string) => void) | null>(null);
  const gesture = useRef<{
    start: Point;
    client: Point;
    view: View;
    revision: number;
    ref: string;
    button: number;
    tool: Tool;
    startAngle?: number;
    penPoints?: Point[];
  } | null>(null);
  const frame = pane.frames[pane.frame],
    view = frame.view;
  const rotationDeg =
    (((view.turns * 90 + (view.angle ?? 0)) % 360) + 360) % 360;
  const processed = pane.displaymode === "processed";
  const processedUrl =
    processed && frame.evaluation?.result_png_base64
      ? "data:image/png;base64," + frame.evaluation.result_png_base64
      : "";
  const [processedFailed, setProcessedFailed] = useState(false);
  const [decodedImageUrl, setDecodedImageUrl] = useState("");
  useEffect(() => setProcessedFailed(false), [processedUrl]);
  const frameKey = JSON.stringify(frame.ref),
    fallbackKey = JSON.stringify([
      frameKey,
      view.center,
      view.width,
      view.invert,
    ]);
  const currentServerFrame = fallback.key === fallbackKey ? fallback : null;
  const visibleFallbackUrl = processed
    ? processedFailed
      ? ""
      : processedUrl
    : (currentServerFrame?.url ?? "");
  const fallbackError =
    !processed && status === "fallback" ? currentServerFrame?.error : undefined;
  const gpuFrameReady =
    status === "ready" && !processed && displayedFrame === pane.frame;
  const serverFrameReady =
    status === "fallback" &&
    visibleFallbackUrl !== "" &&
    decodedImageUrl === visibleFallbackUrl;
  const frameReady = gpuFrameReady || serverFrameReady;
  const waitingForImage =
    !frameReady &&
    !fallbackError &&
    (!processed || (processedUrl && !processedFailed));
  const bump = () => setPaint((n) => n + 1);
  useEffect(() => {
    if (!wrapper.current) return;
    const observer = new ResizeObserver(bump);
    observer.observe(wrapper.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (processed) {
      viewport.current = null;
      setStatus("fallback");
      setFallbackReason("B 서버 처리 결과");
      return;
    }
    let disposed = false;
    let usingServer = false;
    let engine: any;
    let renderHost: HTMLDivElement | null = null;
    let gpuCanvas: HTMLCanvasElement | undefined;
    let fileId: string | undefined;
    let imageIds: string[] = [];
    let observer: ResizeObserver | undefined;
    let expectedFrame: number | null = null;
    let renderDeadline: number | undefined;

    function confirmGpuFrame() {
      const frameIndex = expectedFrame;
      if (
        frameIndex === null ||
        viewport.current?.getCurrentImageIdIndex() !== frameIndex
      )
        return;
      window.clearTimeout(renderDeadline);
      expectedFrame = null;
      setDisplayedFrame(frameIndex);
      setLoadedFrames((old) => new Set(old).add(frameIndex));
      bump();
    }

    function releaseGpu() {
      window.clearTimeout(renderDeadline);
      expectedFrame = null;
      renderGpuFrame.current = null;
      requestServerFrame.current = null;
      observer?.disconnect();
      gpuCanvas?.removeEventListener("webglcontextlost", handleContextLoss);
      if (renderHost && runtime.current)
        renderHost.removeEventListener(
          runtime.current.core.Enums.Events.IMAGE_RENDERED,
          confirmGpuFrame,
        );
      viewport.current = null;
      renderSerial.current += 1;
      const activeEngine = engine;
      engine = undefined;
      try {
        activeEngine?.destroy();
      } catch {
        /* the browser may already have invalidated the rendering context */
      }
    }

    function showServerImage(reason: string) {
      if (disposed || usingServer) return;
      usingServer = true;
      releaseGpu();
      setFallbackReason(reason);
      setStatus("fallback");
    }

    function handleContextLoss() {
      showServerImage("그래픽 연결이 끊겼습니다. 서버 2D 표시로 전환했습니다.");
    }

    setStatus("loading");
    setDisplayedFrame(null);
    setLoadedFrames(new Set());
    requestServerFrame.current = showServerImage;
    gesture.current = null;
    (async () => {
      try {
        if (!document.createElement("canvas").getContext("webgl2"))
          throw new Error("WebGL 2 unavailable");
        const lib = await Promise.race([
          cornerstone((text) => {
            if (!disposed) setLoadingStage(text);
          }),
          new Promise<never>((_, reject) =>
            setTimeout(
              () => reject(new Error("GPU 모듈 준비 시간 초과")),
              15000,
            ),
          ),
        ]);
        if (disposed || !host.current) return;
        runtime.current = lib;
        renderHost = host.current;
        engine = new lib.core.RenderingEngine(
          `pacs-${pane.id}-${pane.generation}`,
        );
        engine.enableElement({
          viewportId: pane.id,
          type: lib.core.Enums.ViewportType.STACK,
          element: renderHost,
          defaultOptions: { background: [0, 0, 0] },
        });
        // Cornerstone draws to its offscreen canvas, which is separate from the displayed canvas.
        gpuCanvas = engine
          .getOffscreenMultiRenderWindow(pane.id)
          ?.getOpenGLRenderWindow()
          ?.getCanvas();
        gpuCanvas?.addEventListener("webglcontextlost", handleContextLoss);
        const vp = engine.getViewport(pane.id);
        viewport.current = vp;
        fileId = lib.loader.wadouri.fileManager.add(
          new File([pane.source.blob], `${pane.source.instance.sop_uid}.dcm`, {
            type: "application/dicom",
          }),
        );
        // Cornerstone's frame query is ONE based; SourceRef and B/C use ZERO based.
        const ids = Array.from(
          { length: pane.source.frameCount },
          (_, index) => `${fileId}?frame=${index + 1}`,
        );
        imageIds = ids;
        setLoadingStage("DICOM 픽셀 디코딩 중…");
        const initialFrame = current.current.pane.frame;
        await Promise.race([
          vp.setStack(ids, initialFrame),
          new Promise<never>((_, reject) =>
            setTimeout(
              () => reject(new Error("GPU DICOM 디코딩 시간 초과")),
              15000,
            ),
          ),
        ]);
        if (disposed || usingServer) return;
        observer = new ResizeObserver(() => {
          if (!disposed && !usingServer) {
            try {
              engine.resize(true, false);
              bump();
            } catch {
              showServerImage("GPU 화면 크기 변경에 실패했습니다.");
            }
          }
        });
        observer.observe(renderHost);
        renderHost.addEventListener(
          lib.core.Enums.Events.IMAGE_RENDERED,
          confirmGpuFrame,
        );
        renderGpuFrame.current = (index) => {
          expectedFrame = index;
          window.clearTimeout(renderDeadline);
          renderDeadline = window.setTimeout(
            () => showServerImage("GPU 프레임의 표시 완료를 확인하지 못했습니다."),
            3000,
          );
          vp.render();
        };
        setStatus("ready");
        renderGpuFrame.current(initialFrame);
      } catch (error) {
        showServerImage((error as Error).message);
      }
    })();
    return () => {
      disposed = true;
      gesture.current = null;
      releaseGpu();
      if (fileId && runtime.current)
        runtime.current.loader.wadouri.fileManager.remove(
          Number(fileId.split(":")[1]),
        );
      for (const imageId of imageIds) {
        try {
          runtime.current?.core.cache.removeImageLoadObject(imageId, {
            force: true,
          });
        } catch {
          /* image was never cached */
        }
      }
    };
  }, [pane.source.hash, pane.generation, pane.id, processed]);

  useLayoutEffect(() => {
    gesture.current = null;
    setDraw(null);
    setPenDraft(null);
    setAngleDraft([]);
    setAngleHover(null);
    setQuadDraft([]);
    setQuadHover(null);
    setNoteDraft(null);
    setDisplayedFrame(null);
    setProbe(null);
  }, [frameKey]);
  useEffect(() => {
    if (tool !== "angle") {
      setAngleDraft([]);
      setAngleHover(null);
    }
    if (tool !== "cobb" && tool !== "ctr") {
      setQuadDraft([]);
      setQuadHover(null);
    }
    if (tool !== "loupe") setLoupePos(null);
    if (tool !== "note") setNoteDraft(null);
  }, [tool]);
  useEffect(() => {
    setCalibration(null);
    if (frame.context)
      setCalibration({ key: frameKey, data: frame.context.calibration });
  }, [frameKey, frame.context]);
  useEffect(() => {
    if (
      gesture.current &&
      !["pan", "zoom", "window", "rotate"].includes(gesture.current.tool)
    ) {
      gesture.current = null;
      setDraw(null);
      setPenDraft(null);
    }
    if (status !== "ready" || !viewport.current) return;
    const vp = viewport.current;
    let cancelled = false;
    const serial = ++renderSerial.current;
    renderQueue.current = renderQueue.current
      .catch(() => {})
      .then(async () => {
        try {
          if (cancelled || serial !== renderSerial.current) return;
          if (vp.getCurrentImageIdIndex() !== pane.frame)
            await vp.setImageIdIndex(pane.frame);
          if (cancelled || serial !== renderSerial.current) return;
          vp.setViewPresentation({
            rotation: rotationDeg,
            flipHorizontal: view.flipH,
            flipVertical: view.flipV,
            zoom: view.zoom,
          });
          vp.setPan(view.pan);
          const originalCenter = Number(
              pane.source.metadata.center.split("\\")[0],
            ),
            originalWidth = Number(pane.source.metadata.width.split("\\")[0]);
          if (view.width === null && view.center === null) vp.resetProperties();
          vp.setProperties({
            invert: view.invert,
            ...(view.width !== null && view.center !== null
              ? {
                  voiRange: {
                    lower: view.center - view.width / 2,
                    upper: view.center + view.width / 2,
                  },
                }
              : originalWidth > 0
                ? {
                    voiRange: {
                      lower: originalCenter - originalWidth / 2,
                      upper: originalCenter + originalWidth / 2,
                    },
                  }
                : {}),
          });
          renderGpuFrame.current?.(pane.frame);
        } catch {
          if (!cancelled && serial === renderSerial.current)
            requestServerFrame.current?.("GPU 프레임을 표시하지 못했습니다.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [pane.frame, pane.viewRevision, status, view]);

  useEffect(() => {
    if (status !== "fallback" || processed) return;
    setFallback({ key: "", url: "" });
    let url = "";
    let cancelled = false;
    const src = pane.source;
    const path =
      seriesPath(src.study.study_id, src.series.series_id) +
      `/instances/${encodeURIComponent(src.instance.sop_uid)}/frames/${pane.frame}` +
      query({
        issuer: src.study.issuer,
        patient_id: src.study.patient_id,
        center: view.center,
        width: view.width,
        inverted: view.invert,
      });
    const timer = setTimeout(() => {
      api
        .binary(path)
        .then((result) => {
          url = URL.createObjectURL(result.blob);
          if (!cancelled) setFallback({ key: fallbackKey, url });
          else URL.revokeObjectURL(url);
        })
        .catch((error: unknown) => {
          if (!cancelled) {
            setFallback({
              key: fallbackKey,
              url: "",
              error:
                error instanceof Error && error.message
                  ? error.message
                  : "서버 2D 영상 요청에 실패했습니다.",
            });
          }
        });
    }, 100);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      if (url) URL.revokeObjectURL(url);
    };
  }, [
    status,
    processed,
    fallbackAttempt,
    fallbackKey,
    pane.source.hash,
    pane.frame,
    view.center,
    view.width,
    view.invert,
  ]);

  const original = (event: {
    clientX: number;
    clientY: number;
  }): Point | null => {
    if (!frameReady || !wrapper.current) return null;
    const box = wrapper.current.getBoundingClientRect();
    let xy: Point;
    if (status === "ready" && viewport.current && !processed) {
      const vp = viewport.current;
      const world = vp.canvasToWorld([
        event.clientX - box.left,
        event.clientY - box.top,
      ]);
      const point = vp.getImageData().imageData.worldToIndex(world);
      xy = [Math.floor(point[0] + 0.5), Math.floor(point[1] + 0.5)];
    } else {
      const image =
        wrapper.current.querySelector<SVGGraphicsElement>("[data-image-plane]");
      const matrix = image?.getScreenCTM();
      if (!matrix) return null;
      const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(
        matrix.inverse(),
      );
      xy = [Math.floor(point.x), Math.floor(point.y)];
    }
    return pointInImage(xy, frame.ref.width, frame.ref.height) ? xy : null;
  };
  const canvasPoint = (point: Point): Point => {
    try {
      const vp = viewport.current;
      if (!vp) return point;
      const world = vp
        .getImageData()
        .imageData.indexToWorld([point[0], point[1], 0]);
      return vp.worldToCanvas(world);
    } catch {
      return [-10000, -10000];
    }
  };
  const samplePixelValue = (pt: Point): number | null => {
    try {
      const vp = viewport.current;
      if (!vp || status !== "ready" || processed) return null;
      const imgData = vp.getImageData()?.imageData;
      const scalars = imgData?.getPointData()?.getScalars()?.getData();
      const dims = imgData?.getDimensions?.();
      if (!scalars || !dims || dims.length < 2) return null;
      const idx = pt[1] * dims[0] + pt[0];
      if (idx < 0 || idx >= scalars.length) return null;
      const raw = Number(scalars[idx]);
      return Number.isFinite(raw) ? Math.round(raw * 10) / 10 : null;
    } catch {
      return null;
    }
  };
  const findHitId = (pt: Point): string | null => {
    const hit = [...frame.annotations]
      .reverse()
      .find((a) =>
        a.kind === "rectangle"
          ? pt[0] >= a.bounds[0] &&
            pt[0] < a.bounds[2] &&
            pt[1] >= a.bounds[1] &&
            pt[1] < a.bounds[3]
          : a.points.some((p) => Math.hypot(p[0] - pt[0], p[1] - pt[1]) < 8),
      );
    if (hit) return hit.annotation_id;
    const drawingHit = [...(frame.drawings || [])].reverse().find((d) => {
      if (d.kind === "ellipse") {
        return (
          pt[0] >= d.bounds[0] &&
          pt[0] < d.bounds[2] &&
          pt[1] >= d.bounds[1] &&
          pt[1] < d.bounds[3]
        );
      }
      if (d.kind === "note") {
        return Math.hypot(d.point[0] - pt[0], d.point[1] - pt[1]) < 14;
      }
      return d.points.some((p) => Math.hypot(p[0] - pt[0], p[1] - pt[1]) < 10);
    });
    return drawingHit ? drawingHit.id : null;
  };
  const updateLoupe = (clientX: number, clientY: number) => {
    if (!wrapper.current) return;
    const box = wrapper.current.getBoundingClientRect();
    const sx = clientX - box.left;
    const sy = clientY - box.top;
    setLoupePos([sx, sy]);
    const srcCanvas = host.current?.querySelector("canvas");
    const dst = loupeCanvas.current;
    if (!srcCanvas || !dst) return;
    const ctx = dst.getContext("2d");
    if (!ctx) return;
    const sRect = srcCanvas.getBoundingClientRect();
    if (sRect.width <= 0 || sRect.height <= 0) return;
    const rx = (clientX - sRect.left) * (srcCanvas.width / sRect.width);
    const ry = (clientY - sRect.top) * (srcCanvas.height / sRect.height);
    const zoom = 2.5;
    const halfSrc = dst.width / (2 * zoom);
    ctx.clearRect(0, 0, dst.width, dst.height);
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, dst.width, dst.height);
    try {
      ctx.drawImage(
        srcCanvas,
        rx - halfSrc,
        ry - halfSrc,
        halfSrc * 2,
        halfSrc * 2,
        0,
        0,
        dst.width,
        dst.height,
      );
    } catch {
      /* ignore */
    }
    ctx.strokeStyle = "rgba(56,189,248,0.85)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(dst.width / 2 - 8, dst.height / 2);
    ctx.lineTo(dst.width / 2 + 8, dst.height / 2);
    ctx.moveTo(dst.width / 2, dst.height / 2 - 8);
    ctx.lineTo(dst.width / 2, dst.height / 2 + 8);
    ctx.stroke();
  };
  function pointerDown(event: React.PointerEvent) {
    if ((event.target as HTMLElement)?.closest(".inline-note-box")) return;
    onActive();
    if (!active || !frameReady) return;
    const point = original(event);
    if (!point) return;
    const effective =
      event.button === 2 ? "window" : event.button === 1 ? "pan" : tool;
    if (effective === "eraser") {
      const hitId = findHitId(point);
      if (hitId) current.current.onErase?.(hitId);
      event.preventDefault();
      return;
    }
    if (effective === "loupe") {
      updateLoupe(event.clientX, event.clientY);
      gesture.current = {
        start: point,
        client: [event.clientX, event.clientY],
        view: structuredClone(view),
        revision: pane.viewRevision,
        ref: JSON.stringify(frame.ref),
        button: event.button,
        tool: "loupe",
      };
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }
    if (effective === "note") {
      const box = wrapper.current?.getBoundingClientRect();
      const sx = box ? event.clientX - box.left : 20;
      const sy = box ? event.clientY - box.top : 20;
      setNoteDraft({ point, screen: [sx, sy], text: "" });
      event.preventDefault();
      return;
    }
    if (effective === "cobb" || effective === "ctr") {
      const next = [...quadDraft, point];
      if (next.length < 4) {
        setQuadDraft(next);
        setQuadHover(point);
      } else {
        const [p1, p2, p3, p4] = next as [Point, Point, Point, Point];
        if (effective === "cobb") {
          const degrees = computeCobbDegrees(p1, p2, p3, p4);
          current.current.onDrawing?.({
            id: id(),
            kind: "cobb",
            points: [p1, p2, p3, p4],
            degrees,
            color: "#fb923c",
            label: `Cobb ${degrees}°`,
          });
        } else {
          const { heartPx, thoraxPx, ratio } = computeCtrRatio(p1, p2, p3, p4);
          current.current.onDrawing?.({
            id: id(),
            kind: "ctr",
            points: [p1, p2, p3, p4],
            heartPx,
            thoraxPx,
            ratio,
            color: "#38bdf8",
            label: `CTR ${ratio.toFixed(2)} (${(ratio * 100).toFixed(1)}%)`,
          });
        }
        setQuadDraft([]);
        setQuadHover(null);
      }
      event.preventDefault();
      return;
    }
    if (effective === "angle") {
      if (angleDraft.length === 0) {
        setAngleDraft([point]);
        setAngleHover(point);
      } else if (angleDraft.length === 1) {
        setAngleDraft([angleDraft[0], point]);
        setAngleHover(point);
      } else {
        const [p1, vertex] = angleDraft;
        const degrees = computeAngleDegrees(p1, vertex, point);
        current.current.onDrawing?.({
          id: id(),
          kind: "angle",
          points: [p1, vertex, point],
          degrees,
          color: "#34d399",
          label: `각도 ${degrees}°`,
        });
        setAngleDraft([]);
        setAngleHover(null);
      }
      event.preventDefault();
      return;
    }
    let startAngle: number | undefined;
    if (effective === "rotate" && wrapper.current) {
      const box = wrapper.current.getBoundingClientRect();
      startAngle =
        (Math.atan2(
          event.clientY - (box.top + box.height / 2),
          event.clientX - (box.left + box.width / 2),
        ) *
          180) /
        Math.PI;
    }
    gesture.current = {
      start: point,
      client: [event.clientX, event.clientY],
      view: structuredClone(view),
      revision: pane.viewRevision,
      ref: JSON.stringify(frame.ref),
      button: event.button,
      tool: effective,
      startAngle,
      penPoints: effective === "pen" ? [point] : undefined,
    };
    if (effective === "pen") setPenDraft([point]);
    event.currentTarget.setPointerCapture(event.pointerId);
    event.preventDefault();
  }
  function pointerMove(event: React.PointerEvent) {
    const hoverPt = original(event);
    if (hoverPt) {
      setProbe({
        x: hoverPt[0],
        y: hoverPt[1],
        value: samplePixelValue(hoverPt),
      });
    } else {
      setProbe(null);
    }
    if (tool === "angle" && angleDraft.length > 0) {
      if (hoverPt) setAngleHover(hoverPt);
      return;
    }
    if ((tool === "cobb" || tool === "ctr") && quadDraft.length > 0) {
      if (hoverPt) setQuadHover(hoverPt);
      return;
    }
    const g = gesture.current;
    if (!g) return;
    if (g.tool === "loupe") {
      updateLoupe(event.clientX, event.clientY);
      return;
    }
    const x = event.clientX - g.client[0],
      y = event.clientY - g.client[1];
    if (g.tool === "pan")
      onView({ ...g.view, pan: [g.view.pan[0] + x, g.view.pan[1] + y] });
    else if (g.tool === "zoom")
      onView({
        ...g.view,
        zoom: Math.max(0.1, Math.min(10, g.view.zoom * Math.exp(-y / 200))),
      });
    else if (g.tool === "rotate" && wrapper.current) {
      const box = wrapper.current.getBoundingClientRect();
      const curAngle =
        (Math.atan2(
          event.clientY - (box.top + box.height / 2),
          event.clientX - (box.left + box.width / 2),
        ) *
          180) /
        Math.PI;
      const delta = curAngle - (g.startAngle ?? curAngle);
      const nextAngle = ((((g.view.angle ?? 0) + delta) % 360) + 360) % 360;
      onView({ ...g.view, angle: Math.round(nextAngle * 10) / 10 });
    } else if (g.tool === "window")
      onView({
        ...g.view,
        center:
          (g.view.center ??
            (Number(pane.source.metadata.center.split("\\")[0]) || 0)) + y,
        width: Math.max(
          1,
          (g.view.width ??
            (Number(pane.source.metadata.width.split("\\")[0]) || 400)) +
            x * 3,
        ),
      });
    else if (g.tool === "pen") {
      const point = original(event);
      if (point && g.penPoints) {
        const last = g.penPoints[g.penPoints.length - 1];
        if (Math.hypot(point[0] - last[0], point[1] - last[1]) >= 2) {
          g.penPoints.push(point);
          setPenDraft([...g.penPoints]);
        }
      }
    } else {
      const point = original(event);
      if (point) setDraw({ a: g.start, b: point });
    }
  }
  function pointerUp(event: React.PointerEvent) {
    const g = gesture.current;
    gesture.current = null;
    setDraw(null);
    setPenDraft(null);
    setLoupePos(null);
    if (!g) return;
    if (["pan", "zoom", "window", "rotate", "loupe"].includes(g.tool)) return;
    const now = current.current.pane;
    if (
      g.revision !== now.viewRevision ||
      g.ref !== JSON.stringify(now.frames[now.frame].ref)
    )
      return;
    const point = original(event);
    if (!point) return;
    if (["line", "rectangle", "profile"].includes(g.tool)) {
      try {
        onGeometry(
          geometryFor(
            g.tool as "line" | "rectangle" | "profile",
            g.start,
            point,
            frame.ref,
          ),
          g.tool === "profile",
        );
      } catch (error) {
        onError((error as Error).message);
      }
    } else if (g.tool === "pen" && g.penPoints && g.penPoints.length >= 2) {
      current.current.onDrawing?.({
        id: id(),
        kind: "pen",
        points: g.penPoints,
        color: "#22d3ee",
        label: "펜 그리기",
      });
    } else if (g.tool === "arrow") {
      if (Math.hypot(point[0] - g.start[0], point[1] - g.start[1]) >= 4) {
        current.current.onDrawing?.({
          id: id(),
          kind: "arrow",
          points: [g.start, point],
          text: "지시선",
          color: "#f43f5e",
        });
      }
    } else if (g.tool === "ellipse") {
      const x0 = Math.min(g.start[0], point[0]);
      const y0 = Math.min(g.start[1], point[1]);
      const x1 = Math.max(g.start[0], point[0]) + 1;
      const y1 = Math.max(g.start[1], point[1]) + 1;
      if (x1 - x0 >= 2 && y1 - y0 >= 2) {
        current.current.onDrawing?.({
          id: id(),
          kind: "ellipse",
          bounds: [x0, y0, x1, y1],
          color: "#a855f7",
          label: "원/타원",
        });
      }
    } else if (g.tool === "select") {
      const hitId = findHitId(g.start);
      if (hitId) onSelect(hitId);
    }
  }
  const renderAnnotation = (
    annotation:
      | Annotation
      | {
          kind: "line" | "rectangle";
          points?: [Point, Point];
          bounds?: number[];
        },
    key: string,
  ) => {
    const color =
      "annotation_id" in annotation &&
      annotation.annotation_id === pane.selected
        ? "#38bdf8"
        : "#f59e0b";
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    if (annotation.kind === "line") {
      const pts = annotation.points!.map(convert);
      return (
        <line
          key={key}
          x1={pts[0][0]}
          y1={pts[0][1]}
          x2={pts[1][0]}
          y2={pts[1][1]}
          stroke={color}
          strokeWidth={2}
          vectorEffect="non-scaling-stroke"
        />
      );
    }
    const b = annotation.bounds!;
    const corners: Point[] = [
      [b[0], b[1]],
      [b[2] - 1, b[1]],
      [b[2] - 1, b[3] - 1],
      [b[0], b[3] - 1],
    ];
    return (
      <polygon
        key={key}
        points={corners
          .map(convert)
          .map((p) => p.join(","))
          .join(" ")}
        stroke={color}
        fill="none"
        strokeWidth={2}
        vectorEffect="non-scaling-stroke"
      />
    );
  };
  const renderDrawing = (d: DrawingOverlay, key: string) => {
    const selected = d.id === pane.selected;
    const color = selected ? "#38bdf8" : d.color;
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    if (d.kind === "pen") {
      const pts = d.points.map(convert);
      return (
        <polyline
          key={key}
          points={pts.map((p) => p.join(",")).join(" ")}
          fill="none"
          stroke={color}
          strokeWidth={2.2}
          strokeLinecap="round"
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
      );
    }
    if (d.kind === "ellipse") {
      const [x0, y0, x1, y1] = d.bounds;
      const c = convert([(x0 + x1) / 2, (y0 + y1) / 2]);
      const pRight = convert([x1, (y0 + y1) / 2]);
      const pBottom = convert([(x0 + x1) / 2, y1]);
      const rx = Math.max(1, Math.hypot(pRight[0] - c[0], pRight[1] - c[1]));
      const ry = Math.max(1, Math.hypot(pBottom[0] - c[0], pBottom[1] - c[1]));
      return (
        <ellipse
          key={key}
          cx={c[0]}
          cy={c[1]}
          rx={rx}
          ry={ry}
          fill="none"
          stroke={color}
          strokeWidth={2}
          vectorEffect="non-scaling-stroke"
        />
      );
    }
    if (d.kind === "angle") {
      const [p1, vertex, p2] = d.points.map(convert);
      return (
        <g key={key}>
          <polyline
            points={`${p1[0]},${p1[1]} ${vertex[0]},${vertex[1]} ${p2[0]},${p2[1]}`}
            fill="none"
            stroke={color}
            strokeWidth={2}
            vectorEffect="non-scaling-stroke"
          />
          <circle cx={vertex[0]} cy={vertex[1]} r={3.5} fill={color} />
          <text
            x={vertex[0] + 8}
            y={vertex[1] - 8}
            fill={color}
            fontSize={status === "ready" && !processed ? 13 : Math.max(10, w / 36)}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000000"
            strokeWidth={3}
          >
            {d.degrees}° (참고)
          </text>
        </g>
      );
    }
    if (d.kind === "arrow") {
      const [tail, tip] = d.points.map(convert);
      const ang = Math.atan2(tip[1] - tail[1], tip[0] - tail[0]);
      const headLen = status === "ready" && !processed ? 12 : Math.max(8, w / 40);
      const h1: Point = [
        tip[0] - headLen * Math.cos(ang - Math.PI / 6),
        tip[1] - headLen * Math.sin(ang - Math.PI / 6),
      ];
      const h2: Point = [
        tip[0] - headLen * Math.cos(ang + Math.PI / 6),
        tip[1] - headLen * Math.sin(ang + Math.PI / 6),
      ];
      return (
        <g key={key}>
          <line
            x1={tail[0]}
            y1={tail[1]}
            x2={tip[0]}
            y2={tip[1]}
            stroke={color}
            strokeWidth={2.2}
            vectorEffect="non-scaling-stroke"
          />
          <polygon
            points={`${tip[0]},${tip[1]} ${h1[0]},${h1[1]} ${h2[0]},${h2[1]}`}
            fill={color}
          />
          {d.text && (
            <text
              x={tail[0] + 6}
              y={tail[1] - 6}
              fill={color}
              fontSize={status === "ready" && !processed ? 12 : Math.max(10, w / 40)}
              fontWeight="700"
              paintOrder="stroke"
              stroke="#000"
              strokeWidth={3}
            >
              {d.text}
            </text>
          )}
        </g>
      );
    }
    if (d.kind === "cobb") {
      const [p1, p2, p3, p4] = d.points.map(convert);
      const midX = (p1[0] + p2[0] + p3[0] + p4[0]) / 4;
      const midY = (p1[1] + p2[1] + p3[1] + p4[1]) / 4;
      return (
        <g key={key}>
          <line
            x1={p1[0]}
            y1={p1[1]}
            x2={p2[0]}
            y2={p2[1]}
            stroke={color}
            strokeWidth={2.2}
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={p3[0]}
            y1={p3[1]}
            x2={p4[0]}
            y2={p4[1]}
            stroke={color}
            strokeWidth={2.2}
            vectorEffect="non-scaling-stroke"
          />
          <text
            x={midX}
            y={midY}
            fill={color}
            fontSize={status === "ready" && !processed ? 13 : Math.max(10, w / 36)}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={3}
          >
            Cobb {d.degrees}° (참고)
          </text>
        </g>
      );
    }
    if (d.kind === "ctr") {
      const [h1, h2, t1, t2] = d.points.map(convert);
      const midX = (h1[0] + h2[0]) / 2;
      const midY = Math.min(h1[1], h2[1]) - 8;
      return (
        <g key={key}>
          <line
            x1={h1[0]}
            y1={h1[1]}
            x2={h2[0]}
            y2={h2[1]}
            stroke="#38bdf8"
            strokeWidth={2.4}
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={t1[0]}
            y1={t1[1]}
            x2={t2[0]}
            y2={t2[1]}
            stroke="#f59e0b"
            strokeWidth={2.4}
            strokeDasharray="5 3"
            vectorEffect="non-scaling-stroke"
          />
          <text
            x={midX}
            y={midY}
            fill={d.ratio > 0.5 ? "#f87171" : "#38bdf8"}
            fontSize={status === "ready" && !processed ? 13 : Math.max(10, w / 36)}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={3}
          >
            CTR {d.ratio.toFixed(2)} ({(d.ratio * 100).toFixed(1)}% 참고)
          </text>
        </g>
      );
    }
    const p = convert(d.point);
    return (
      <g key={key}>
        <circle cx={p[0]} cy={p[1]} r={4} fill={color} stroke="#000" strokeWidth={1.5} />
        <text
          x={p[0] + 8}
          y={p[1] + 4}
          fill={color}
          fontSize={status === "ready" && !processed ? 13 : Math.max(10, w / 36)}
          fontWeight="600"
          paintOrder="stroke"
          stroke="#000000"
          strokeWidth={3}
        >
          {d.text}
        </text>
      </g>
    );
  };
  const renderLiveDrafts = () => {
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    return (
      <>
        {draw &&
          (tool === "ellipse"
            ? renderDrawing(
                {
                  id: "draft-ellipse",
                  kind: "ellipse",
                  bounds: [
                    Math.min(draw.a[0], draw.b[0]),
                    Math.min(draw.a[1], draw.b[1]),
                    Math.max(draw.a[0], draw.b[0]) + 1,
                    Math.max(draw.a[1], draw.b[1]) + 1,
                  ],
                  color: "#a855f7",
                  label: "",
                },
                "draft-ellipse",
              )
            : tool === "arrow"
              ? renderDrawing(
                  {
                    id: "draft-arrow",
                    kind: "arrow",
                    points: [draw.a, draw.b],
                    text: "",
                    color: "#f43f5e",
                  },
                  "draft-arrow",
                )
              : renderAnnotation(
                  {
                    kind: tool === "rectangle" ? "rectangle" : "line",
                    points: [draw.a, draw.b],
                    bounds: [
                      Math.min(draw.a[0], draw.b[0]),
                      Math.min(draw.a[1], draw.b[1]),
                      Math.max(draw.a[0], draw.b[0]) + 1,
                      Math.max(draw.a[1], draw.b[1]) + 1,
                    ],
                  },
                  "draft",
                ))}
        {quadDraft.length > 0 && quadHover && (
          <g key="draft-quad">
            {quadDraft.length === 1 && (
              <line
                x1={convert(quadDraft[0])[0]}
                y1={convert(quadDraft[0])[1]}
                x2={convert(quadHover)[0]}
                y2={convert(quadHover)[1]}
                stroke={tool === "cobb" ? "#fb923c" : "#38bdf8"}
                strokeWidth={2}
                strokeDasharray="4 4"
                vectorEffect="non-scaling-stroke"
              />
            )}
            {quadDraft.length >= 2 && (
              <line
                x1={convert(quadDraft[0])[0]}
                y1={convert(quadDraft[0])[1]}
                x2={convert(quadDraft[1])[0]}
                y2={convert(quadDraft[1])[1]}
                stroke={tool === "cobb" ? "#fb923c" : "#38bdf8"}
                strokeWidth={2.2}
                vectorEffect="non-scaling-stroke"
              />
            )}
            {quadDraft.length === 3 && (
              <line
                x1={convert(quadDraft[2])[0]}
                y1={convert(quadDraft[2])[1]}
                x2={convert(quadHover)[0]}
                y2={convert(quadHover)[1]}
                stroke={tool === "cobb" ? "#fb923c" : "#f59e0b"}
                strokeWidth={2}
                strokeDasharray="4 4"
                vectorEffect="non-scaling-stroke"
              />
            )}
          </g>
        )}
        {penDraft &&
          penDraft.length >= 2 &&
          renderDrawing(
            {
              id: "draft-pen",
              kind: "pen",
              points: penDraft,
              color: "#22d3ee",
              label: "",
            },
            "draft-pen",
          )}
        {angleDraft.length > 0 && angleHover && (
          <g key="draft-angle">
            {angleDraft.length === 1 ? (
              <line
                x1={convert(angleDraft[0])[0]}
                y1={convert(angleDraft[0])[1]}
                x2={convert(angleHover)[0]}
                y2={convert(angleHover)[1]}
                stroke="#34d399"
                strokeWidth={2}
                strokeDasharray="4 4"
                vectorEffect="non-scaling-stroke"
              />
            ) : (
              renderDrawing(
                {
                  id: "draft-angle-preview",
                  kind: "angle",
                  points: [angleDraft[0], angleDraft[1], angleHover],
                  degrees: computeAngleDegrees(
                    angleDraft[0],
                    angleDraft[1],
                    angleHover,
                  ),
                  color: "#34d399",
                  label: "",
                },
                "draft-angle-preview",
              )
            )}
          </g>
        )}
      </>
    );
  };
  const w = pane.source.columns,
    h = pane.source.rows;
  const verified =
      calibration?.key === frameKey && calibration.data.status === "verified",
    spacing = verified ? Number(calibration!.data.column_spacing_mm) : null;
  const ratio = verified
    ? Number(calibration!.data.row_spacing_mm) /
      Number(calibration!.data.column_spacing_mm)
    : 1;
  const fallbackScale = wrapper.current
    ? Math.min(
        wrapper.current.clientWidth / w,
        wrapper.current.clientHeight / (h * ratio),
      )
    : 1;
  const fallbackTransform = `translate(${w / 2 + view.pan[0] / fallbackScale} ${(h * ratio) / 2 + view.pan[1] / fallbackScale}) scale(${view.zoom * (view.flipH ? -1 : 1)} ${view.zoom * (view.flipV ? -1 : 1)}) rotate(${rotationDeg}) scale(1 ${ratio}) translate(${-w / 2} ${-h / 2})`;
  const project = (point: Point): Point => {
    if (status === "ready" && !processed) return canvasPoint(point);
    const angle = (rotationDeg * Math.PI) / 180,
      x = point[0] - w / 2,
      y = (point[1] - h / 2) * ratio;
    return [
      (x * Math.cos(angle) - y * Math.sin(angle)) *
        view.zoom *
        (view.flipH ? -1 : 1) *
        fallbackScale,
      (x * Math.sin(angle) + y * Math.cos(angle)) *
        view.zoom *
        (view.flipV ? -1 : 1) *
        fallbackScale,
    ];
  };
  const orientation =
    frameReady && verified && pane.source.frameCount === 1
      ? orientationLabels(
          pane.source.metadata.orientation,
          project([0, 0]),
          project([1, 0]),
          project([0, 1]),
        )
      : null;
  const scaleMm = frameReady && spacing
    ? [100, 50, 10, 5, 1].find((n) => n <= (w * spacing) / 4)
    : undefined;
  const scaleStart = project([0, 0]),
    scaleEnd = spacing && scaleMm ? project([scaleMm / spacing, 0]) : null;
  const scaleLength = scaleEnd
    ? Math.hypot(scaleEnd[0] - scaleStart[0], scaleEnd[1] - scaleStart[1])
    : 0;
  void paint;
  return (
    <div
      className={`viewport ${active ? "active" : ""}`}
      data-testid={`viewport-${pane.id}`}
      onClick={onActive}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div
        ref={wrapper}
        className="image-area"
        onPointerDown={pointerDown}
        onPointerMove={pointerMove}
        onPointerUp={pointerUp}
        onPointerCancel={() => {
          gesture.current = null;
          setDraw(null);
        }}
        onWheel={(e) => {
          if (active)
            onFrame(
              Math.max(
                0,
                Math.min(
                  pane.source.frameCount - 1,
                  pane.frame + Math.sign(e.deltaY),
                ),
              ),
            );
        }}
      >
        <div
          ref={host}
          className="cornerstone-host"
          style={{
            visibility: gpuFrameReady ? "visible" : "hidden",
          }}
        />
        {waitingForImage && (
          <div className="viewport-message" role="status">
            {status === "loading"
              ? loadingStage
              : "현재 프레임을 표시하는 중입니다."}
          </div>
        )}
        {fallbackError && (
          <div className="viewport-message error" role="alert">
            <div>
              <p>현재 프레임을 읽지 못했습니다. {fallbackError}</p>
              <button
                type="button"
                onClick={() => setFallbackAttempt((attempt) => attempt + 1)}
              >
                현재 프레임 다시 시도
              </button>
            </div>
          </div>
        )}
        {processed && (!processedUrl || processedFailed) && (
          <div className="viewport-message error" role="status">
            {processedFailed
              ? "처리 결과 읽기 실패"
              : "현재 프레임의 처리 결과가 없습니다."}{" "}
            · 원본 보기를 선택하세요.
          </div>
        )}
        {status === "fallback" && visibleFallbackUrl && (
          <svg
            className="canvas-overlay"
            viewBox={`0 0 ${w} ${h * ratio}`}
            preserveAspectRatio="xMidYMid meet"
          >
            <g data-image-plane transform={fallbackTransform}>
              <image
                key={visibleFallbackUrl}
                href={visibleFallbackUrl}
                onLoad={() => {
                  setDecodedImageUrl(visibleFallbackUrl);
                  if (!processed)
                    setLoadedFrames((old) => new Set(old).add(pane.frame));
                }}
                onError={() => {
                  if (processed) {
                    setProcessedFailed(true);
                    onError("B 처리 결과 PNG를 읽지 못했습니다.");
                  } else {
                    setFallback((current) =>
                      current.key === fallbackKey &&
                      current.url === visibleFallbackUrl
                        ? {
                            key: fallbackKey,
                            url: "",
                            error: "서버 2D 영상의 PNG를 읽지 못했습니다.",
                          }
                        : current,
                    );
                  }
                }}
                width={w}
                height={h}
                style={{
                  filter:
                    view.invert && (processed || view.center === null)
                      ? "invert(1)"
                      : undefined,
                }}
              />
              {serverFrameReady && (
                <g>
                  {frame.annotations.map((a) =>
                    renderAnnotation(a, a.annotation_id),
                  )}
                  {(frame.drawings || []).map((d) => renderDrawing(d, d.id))}
                  {renderLiveDrafts()}
                </g>
              )}
            </g>
          </svg>
        )}
        {gpuFrameReady && (
          <svg className="canvas-overlay">
            {frame.annotations.map((a) => renderAnnotation(a, a.annotation_id))}
            {(frame.drawings || []).map((d) => renderDrawing(d, d.id))}
            {renderLiveDrafts()}
          </svg>
        )}
        {frameReady && noteDraft && (
          <form
            className="inline-note-box"
            style={{ left: noteDraft.screen[0], top: noteDraft.screen[1] }}
            onSubmit={(e) => {
              e.preventDefault();
              const text = noteDraft.text.trim();
              if (text) {
                current.current.onDrawing?.({
                  id: id(),
                  kind: "note",
                  point: noteDraft.point,
                  text,
                  color: "#fde047",
                });
              }
              setNoteDraft(null);
            }}
          >
            <input
              autoFocus
              aria-label="주석 메모 입력"
              placeholder="메모 입력 후 Enter"
              value={noteDraft.text}
              onChange={(e) =>
                setNoteDraft({ ...noteDraft, text: e.target.value })
              }
              onKeyDown={(e) => {
                if (e.key === "Escape") setNoteDraft(null);
              }}
            />
            <button type="submit">확인</button>
          </form>
        )}
        {(view.flipH || view.flipV) && (
          <div className="flip-safety-badge" role="status">
            ⚠ FLIPPED ({view.flipH && view.flipV ? "좌우 및 상하 반전" : view.flipH ? "좌우 반전" : "상하 반전"})
          </div>
        )}
        {frameReady && Math.abs(ratio - 1) > 0.02 &&
          (frame.drawings || []).some(
            (d) => d.kind === "angle" || d.kind === "cobb" || d.kind === "ctr",
          ) && (
            <div className="anisotropic-safety-badge" role="status">
              비등방성 픽셀 (행/열 간격 상이): 화면 각도와 CTR은 참고용
            </div>
          )}
        {frameReady && scoutRatio !== null && scoutRatio !== undefined && (
          <div
            className="scout-line"
            style={{ top: `${Math.max(2, Math.min(98, scoutRatio * 100))}%` }}
            aria-label="기준선 Scout Reference Line"
          >
            <span>Ref</span>
          </div>
        )}
        <canvas
          ref={loupeCanvas}
          width={144}
          height={144}
          className="loupe-lens"
          style={
            frameReady && loupePos
              ? {
                  display: "block",
                  left: Math.max(8, loupePos[0] - 72),
                  top: Math.max(8, loupePos[1] - 72),
                }
              : { display: "none" }
          }
        />
        {overlays && (
          <>
            <div className="dicom-overlay top-left">
              <strong>{pane.source.metadata.name || "이름 미상"}</strong>
              <br />
              {pane.source.study.patient_id} · {pane.source.study.issuer}
              <br />
              {pane.source.modality || "영상 종류 미상"} ·{" "}
              {pane.source.series.body_region || "부위 미상"}
            </div>
            <div className="dicom-overlay top-right">
              {pane.source.metadata.acquired || "촬영일 미상"}
              <br />
              SER …{pane.source.series.series_id.slice(-8)}
              <br />
              {processed
                ? `${frame.processingAsSaved ? "저장 당시" : "현재"} 처리 결과 · ${frame.evaluation?.processing?.algorithm_id || "알고리즘 미상"}`
                : "원본 DICOM · SHA-256 확인"}
            </div>
            <div className="dicom-overlay bottom-left">
              Im {pane.frame + 1} / {pane.source.frameCount}
              <br />
              {w} × {h} · 회전 {Math.round(rotationDeg)}°{" "}
              {view.flipH ? "좌우 반전" : ""} {view.flipV ? "상하 반전" : ""}
              <br />
              {gpuFrameReady
                ? "Cornerstone3D · WebGL 2"
                : fallbackError
                  ? "영상 표시 실패"
                  : serverFrameReady
                    ? "WebGL 미사용 · 서버 2D 표시"
                    : "영상 준비 중"}
            </div>
            <div className="dicom-overlay bottom-right">
              ZOOM {Math.round(view.zoom * 100)}%<br />
              WL {view.center ?? "기본"} / WW {view.width ?? "기본"}
              <br />
              {frameReady && probe
                ? `XY (${probe.x}, ${probe.y})${probe.value !== null ? ` | Val ${probe.value}` : ""}`
                : "미확인 물리 단위는 표시하지 않음"}
            </div>
            {orientation && (
              <>
                <span className="orientation left">{orientation.left}</span>
                <span className="orientation right">{orientation.right}</span>
                <span className="orientation top">{orientation.top}</span>
                <span className="orientation bottom">{orientation.bottom}</span>
              </>
            )}
            {scaleMm &&
              scaleLength > 0 &&
              scaleLength < (wrapper.current?.clientWidth || 0) * 0.4 && (
                <div className="physical-scale" style={{ width: scaleLength }}>
                  <span>{scaleMm} mm · B 보정 확인</span>
                </div>
              )}
          </>
        )}
      </div>
      <div className="frame-control">
        <button
          type="button"
          aria-label={`${pane.id} 이전 프레임`}
          disabled={pane.frame === 0}
          onClick={() => onFrame(pane.frame - 1)}
        >‹</button>
        <button
          type="button"
          aria-label={`${pane.id} 다음 프레임`}
          disabled={pane.frame + 1 >= pane.source.frameCount}
          onClick={() => onFrame(pane.frame + 1)}
        >›</button>
        <span>
          프레임 {pane.frame + 1}/{pane.source.frameCount}
          {!processed &&
            ` · 로드됨 ${loadedFrames.size}/${pane.source.frameCount}`}
        </span>
        {!processed && (
          <progress
            aria-label={`${pane.id} 원본 프레임 로딩`}
            max={pane.source.frameCount}
            value={loadedFrames.size}
          />
        )}
        <input
          aria-label={`${pane.id} 프레임 선택`}
          type="range"
          min={0}
          max={pane.source.frameCount - 1}
          value={pane.frame}
          disabled={pane.source.frameCount === 1}
          onChange={(e) => onFrame(Number(e.target.value))}
        />
        {status === "fallback" && !processed && (
          <details>
            <summary>GPU 대체 사유</summary>
            <p>{fallbackReason}</p>
          </details>
        )}
      </div>
    </div>
  );
}
export function ViewportGroup(props: Parameters<typeof Viewport>[0]) {
  if (props.pane.displaymode !== "compare") return <Viewport {...props} />;
  return (
    <div className="source-result-grid">
      <Viewport
        {...props}
        pane={{
          ...props.pane,
          id: props.pane.id + "-original",
          displaymode: "original",
        }}
      />
      <Viewport
        {...props}
        pane={{
          ...props.pane,
          id: props.pane.id + "-processed",
          displaymode: "processed",
        }}
      />
    </div>
  );
}
