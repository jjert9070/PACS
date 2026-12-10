import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import {
  ApiClient,
  query,
  SelectiveRepeatWindowQueue,
  seriesPath,
} from "../../shared/api";

const frameDownloadWindow = new SelectiveRepeatWindowQueue({
  windowSize: 4,
  minWindowSize: 1,
  maxWindowSize: 12,
  maxRetries: 2,
});
const gpuPredecodeWindow = new SelectiveRepeatWindowQueue({
  windowSize: 4,
  minWindowSize: 1,
  maxWindowSize: 8,
  maxRetries: 1,
});
const MAX_FALLBACK_FRAME_CACHE = 300;
const PREFETCH_AHEAD_FRAMES = 6;

// Per-ApiClient caches persist across 2D <-> MPR/3D mode switches in the same session,
// stay isolated across tests/clients, and are cleared on logout/workspace reset.
interface ViewportClientCache {
  fallbackCache: Map<string, string>;
  fallbackInFlight: Map<string, Promise<string>>;
  loadedFramesByHash: Map<string, Set<number>>;
}
const clientCaches = new WeakMap<ApiClient, ViewportClientCache>();
const activeClientCaches = new Set<ViewportClientCache>();

function getClientCache(api: ApiClient): ViewportClientCache {
  let entry = clientCaches.get(api);
  if (!entry) {
    entry = {
      fallbackCache: new Map(),
      fallbackInFlight: new Map(),
      loadedFramesByHash: new Map(),
    };
    clientCaches.set(api, entry);
    activeClientCaches.add(entry);
  }
  return entry;
}

if (typeof window !== "undefined") {
  window.addEventListener("pacs:clear-caches", () => {
    for (const entry of activeClientCaches) {
      for (const blobUrl of entry.fallbackCache.values()) URL.revokeObjectURL(blobUrl);
      entry.fallbackCache.clear();
      entry.fallbackInFlight.clear();
      entry.loadedFramesByHash.clear();
    }
    // QA fix (F1): keep the entries registered; they stay attached to the same ApiClient for the page lifetime.
  });
}

function getOrCreateLoadedFrameSet(api: ApiClient, hash: string): Set<number> {
  const { loadedFramesByHash } = getClientCache(api);
  let set = loadedFramesByHash.get(hash);
  if (!set) {
    set = new Set<number>();
    loadedFramesByHash.set(hash, set);
    if (loadedFramesByHash.size > 6) {
      const oldest = loadedFramesByHash.keys().next().value;
      if (oldest !== undefined && oldest !== hash) loadedFramesByHash.delete(oldest);
    }
  }
  return set;
}
import {
  buildSmoothBezierPath,
  computeAngleDegrees,
  computeCobbDegrees,
  computeCtrRatio,
  computeEllipseMetrics,
  computePerpendicularShortAxis,
  computePolygonMetrics,
  computePolylineLength,
  computeRoiStatsFromScalars,
  computeSegmentLength,
  formatDrawingLabel,
  geometryFor,
  id,
  pointInImage,
  refKey,
} from "../../entities/report";
import { orientationLabels } from "../../entities/dicom";
import {
  COLOR_LUT_PRESETS,
  computeAutoWindowLevel,
  computeBoxZoomView,
  computeCircumcircle,
  computeCursorAnchoredZoom,
  computeRegionGrowRoi,
  computeSegmentationMetrics,
  nextStampLabel,
  paintSegmentationBrush,
} from "../../entities/measurement";
import type {
  Annotation,
  ColorLut,
  DrawingOverlay,
  Geometry,
  Pane,
  Point,
  Tool,
  View,
} from "../../entities";
import {
  CALLOUT_MEANING_PRESETS,
  clearViewerMemory,
  cornerstone,
  DRAW_COLOR_PRESETS,
  hexToRgba,
  isViewTool,
  type MouseProfile,
} from "./viewportHelpers";
export {
  CALLOUT_MEANING_PRESETS,
  clearViewerMemory,
  DRAW_COLOR_PRESETS,
  type MouseProfile,
} from "./viewportHelpers";

export function Viewport({
  pane,
  active,
  tool,
  centerReader,
  restoreCenter,
  onCenterRestored,
  onStackStep,
  api,
  overlays,
  scoutRatio,
  focusMode,
  mouseProfile = "pacs",
  drawColor = "#f43f5e",
  annotationsHidden = false,
  annotationsLocked = false,
  stampMode = "spine",
  magicWandTolerance = 40,
  manualSpacingMm = null,
  segBrushRadius = 8,
  segBrushErase = false,
  segThresholdRange = null,
  segMasks,
  segVersion = 0,
  seriesOptions,
  onActive,
  onFrame,
  onView,
  onGeometry,
  onUpdateAnnotation,
  onDrawing,
  onUpdateDrawing,
  onVisibilityChange,
  onSelect,
  onErase,
  onToolChange,
  onResetView,
  onUndo,
  onToggleFocus,
  onMouseProfileChange,
  onDrawColorChange,
  onToggleAnnotationsHidden,
  onToggleAnnotationsLocked,
  onStampModeChange,
  onMagicWandToleranceChange,
  onManualSpacingChange,
  onSegBrushConfigChange,
  onSegMaskPaint,
  onSegClear,
  onOpenRoiTools,
  onSwitchSeries,
  onFrameDisplayed,
  onError,
}: {
  pane: Pane;
  active: boolean;
  tool: Tool;
  api: ApiClient;
  overlays: boolean;
  scoutRatio?: number | null;
  focusMode?: boolean;
  mouseProfile?: MouseProfile;
  drawColor?: string;
  annotationsHidden?: boolean;
  annotationsLocked?: boolean;
  stampMode?: "spine" | "lesion";
  magicWandTolerance?: number;
  manualSpacingMm?: number | null;
  segBrushRadius?: number;
  segBrushErase?: boolean;
  segThresholdRange?: [number, number] | null;
  segMasks?: Record<number, Uint8Array>;
  segVersion?: number;
  seriesOptions?: { id: string; label: string; active: boolean }[];
  onActive: () => void;
  onFrame: (frame: number) => void;
  onView: (view: View) => void;
  centerReader?: RefObject<(() => Point | null) | null>;
  restoreCenter?: Point;
  onCenterRestored?: () => void;
  onStackStep?: (direction: number) => void;
  onGeometry: (geometry: Geometry, profile: boolean) => void;
  onUpdateAnnotation?: (annotationId: string, geometry: Geometry) => void;
  onDrawing?: (drawing: DrawingOverlay) => void;
  onUpdateDrawing?: (drawing: DrawingOverlay) => void;
  onVisibilityChange?: (hiddenIds: string[]) => void;
  onSelect: (id: string) => void;
  onErase?: (id: string | string[]) => void;
  onToolChange?: (tool: Tool) => void;
  onResetView?: () => void;
  onUndo?: () => void;
  onToggleFocus?: () => void;
  onMouseProfileChange?: (profile: MouseProfile) => void;
  onDrawColorChange?: (color: string) => void;
  onToggleAnnotationsHidden?: () => void;
  onToggleAnnotationsLocked?: () => void;
  onStampModeChange?: (mode: "spine" | "lesion") => void;
  onMagicWandToleranceChange?: (tol: number) => void;
  onManualSpacingChange?: (mm: number | null) => void;
  onSegBrushConfigChange?: (cfg: {
    radius?: number;
    erase?: boolean;
    thresholdRange?: [number, number] | null;
  }) => void;
  onSegMaskPaint?: (frameIndex: number, mask: Uint8Array) => void;
  onSegClear?: () => void;
  onOpenRoiTools?: () => void;
  onSwitchSeries?: (seriesId: string) => void;
  onFrameDisplayed?: (frameIndex: number) => void;
  onError: (text: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null),
    wrapper = useRef<HTMLDivElement>(null),
    loupeCanvas = useRef<HTMLCanvasElement>(null),
    segCanvas = useRef<HTMLCanvasElement>(null);
  const viewport = useRef<any>(null),
    runtime = useRef<any>(null);
  const current = useRef({
    pane,
    tool,
    onGeometry,
    onUpdateAnnotation,
    onDrawing,
    onUpdateDrawing,
    onView,
    onFrame,
    onSelect,
    onErase,
  });
  current.current = {
    pane,
    tool,
    onGeometry,
    onUpdateAnnotation,
    onDrawing,
    onUpdateDrawing,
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
    [pendingMeasure, setPendingMeasure] = useState<{
      kind: "line" | "rectangle";
      points?: Point[];
      bounds?: [number, number, number, number];
      label: string;
      timestamp: number;
    } | null>(null),
    [penDraft, setPenDraft] = useState<Point[] | null>(null),
    [freehandDraft, setFreehandDraft] = useState<Point[] | null>(null),
    [polyDraft, setPolyDraft] = useState<Point[]>([]),
    [polyHover, setPolyHover] = useState<Point | null>(null),
    [angleDraft, setAngleDraft] = useState<Point[]>([]),
    [angleHover, setAngleHover] = useState<Point | null>(null),
    [circle3Draft, setCircle3Draft] = useState<Point[]>([]),
    [circle3Hover, setCircle3Hover] = useState<Point | null>(null),
    [calibrateDraft, setCalibrateDraft] = useState<{
      a: Point;
      b: Point;
      pxLen: number;
      screen: Point;
      mmText: string;
    } | null>(null),
    [quadDraft, setQuadDraft] = useState<Point[]>([]),
    [quadHover, setQuadHover] = useState<Point | null>(null),
    [probe, setProbe] = useState<{
      x: number;
      y: number;
      value: number | null;
    } | null>(null),
    [loupePos, setLoupePos] = useState<Point | null>(null),
    [calloutEditor, setCalloutEditor] = useState<{
      kind: "note" | "arrow";
      editId?: string;
      point?: Point;
      points?: [Point, Point];
      screen: Point;
      text: string;
      meaning: string;
      color: string;
    } | null>(null),
    [handlePreview, setHandlePreview] = useState<DrawingOverlay | null>(null),
    [selectedControl, setSelectedControl] = useState<{
      id: string;
      indices: number[];
    } | null>(null),
    [pointSelectionMode, setPointSelectionMode] = useState(false),
    [contextMenu, setContextMenu] = useState<{
      x: number;
      y: number;
      hitId: string | null;
    } | null>(null),
    [selectShape, setSelectShape] = useState<"box" | "lasso">("box"),
    [boxDraft, setBoxDraft] = useState<{ a: Point; b: Point } | null>(null),
    [lassoDraft, setLassoDraft] = useState<Point[] | null>(null),
    [multiSelected, setMultiSelected] = useState<string[]>([]),
    [hoveredObjectId, setHoveredObjectId] = useState<string | null>(null),
    [annotationPreview, setAnnotationPreview] = useState<Annotation | null>(null),
    [paint, setPaint] = useState(0);
  const lastMiddleClick = useRef(0);
  const [fallbackReason, setFallbackReason] = useState("");
  const [loadingStage, setLoadingStage] = useState("DICOM 디코딩 중…");
  const [loadedFrames, setLoadedFrames] = useState<Set<number>>(
    () => new Set(getClientCache(api).loadedFramesByHash.get(pane.source.hash) ?? []),
  );
  const onFrameDisplayedRef = useRef(onFrameDisplayed);
  onFrameDisplayedRef.current = onFrameDisplayed;
  const markFrameLoaded = (hash: string, frameIndex: number) => {
    const shared = getOrCreateLoadedFrameSet(api, hash);
    if (!shared.has(frameIndex)) {
      shared.add(frameIndex);
      setLoadedFrames(new Set(shared));
    }
  };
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
    moved?: boolean;
    rightClickHitId?: string | null;
    selectMode?: "box" | "lasso";
    lassoPoints?: Point[];
    lastErasePt?: Point;
    dragHandle?: {
      drawing: DrawingOverlay;
      handleIndex: number;
    };
    dragAnnotationHandle?: {
      annotation: Annotation;
      handleIndex: number;
    };
    dragMove?:
      | { hitId: string; kind: "drawing"; drawing: DrawingOverlay }
      | { hitId: string; kind: "annotation"; annotation: Annotation };
  } | null>(null);
  const frame = pane.frames[pane.frame],
    view = frame.view;
  const rotationDeg =
    (((view.turns * 90 + (view.angle ?? 0)) % 360) + 360) % 360;
  const processed = pane.displaymode === "processed";
  const sopClassUid =
    pane.source.metadata.sopClassUid || pane.source.instance.sop_class_uid;
  const enhanced =
    sopClassUid === "1.2.840.10008.5.1.4.1.1.2.1" ||
    sopClassUid === "1.2.840.10008.5.1.4.1.1.4.1";
  const processedUrl =
    processed && frame.evaluation?.result_png_base64
      ? "data:image/png;base64," + frame.evaluation.result_png_base64
      : "";
  const [processedFailed, setProcessedFailed] = useState(false);
  const [decodedImageUrl, setDecodedImageUrl] = useState("");
  const lastValidFallbackUrl = useRef("");
  useEffect(() => setProcessedFailed(false), [processedUrl]);
  const hiddenIds = new Set(frame.hiddenObjectIds ?? []);
  const allFrameObjects = [
    ...frame.annotations.map((a) => ({ id: a.annotation_id, label: a.label })),
    ...(frame.drawings ?? []).map((d) => ({
      id: d.id,
      label: formatDrawingLabel(d),
    })),
  ];
  const visibleObjectCount = allFrameObjects.filter(
    (o) => !hiddenIds.has(o.id),
  ).length;
  const hiddenObjects = annotationsHidden
    ? allFrameObjects
    : allFrameObjects.filter((o) => hiddenIds.has(o.id));
  const changeVisibility = (ids: string[], hide: boolean) => {
    const next = new Set(hiddenIds);
    ids.forEach((id) => (hide ? next.add(id) : next.delete(id)));
    onVisibilityChange?.([...next]);
    setMultiSelected([]);
    setSelectedControl(null);
    onSelect("");
  };
  const restoreSingleHiddenObject = (targetId: string) => {
    if (annotationsHidden) {
      const remainingHidden = allFrameObjects
        .filter((o) => o.id !== targetId)
        .map((o) => o.id);
      onVisibilityChange?.(remainingHidden);
      onToggleAnnotationsHidden?.();
      setMultiSelected([]);
      setSelectedControl(null);
      onSelect("");
      return;
    }
    changeVisibility([targetId], false);
  };
  const restoreAllHiddenObjects = () => {
    if (hiddenIds.size > 0) {
      changeVisibility([...hiddenIds], false);
    }
    if (annotationsHidden) {
      onToggleAnnotationsHidden?.();
    }
  };
  const frameKey = refKey(frame.ref),
    fallbackKey = JSON.stringify([
      frameKey,
      view.center,
      view.width,
      view.invert,
    ]);
  const currentServerFrame = fallback.key === fallbackKey ? fallback : null;
  const hasDecodedSameFrame =
    !processed &&
    decodedImageUrl !== "" &&
    lastValidFallbackUrl.current === frameKey;
  const visibleFallbackUrl = processed
    ? processedFailed
      ? ""
      : processedUrl
    : currentServerFrame?.url || (hasDecodedSameFrame ? decodedImageUrl : "");
  const fallbackError =
    !processed && status === "fallback" ? currentServerFrame?.error : undefined;
  const gpuFrameReady =
    status === "ready" && !processed && displayedFrame === pane.frame;
  const serverFrameReady =
    status === "fallback" &&
    visibleFallbackUrl !== "" &&
    (decodedImageUrl === visibleFallbackUrl || hasDecodedSameFrame);
  const frameReady = gpuFrameReady || serverFrameReady;
  const waitingForImage =
    !frameReady &&
    !fallbackError &&
    (!processed || (processedUrl && !processedFailed));
  const bump = () => setPaint((n) => n + 1);
  useEffect(() => {
    setPendingMeasure(null);
  }, [frame.annotations]);
  useEffect(() => {
    const el = wrapper.current;
    if (!el) return;
    const observer = new ResizeObserver(bump);
    observer.observe(el);
    const blockPageScrollOnWheel = (e: WheelEvent) => {
      e.preventDefault();
    };
    el.addEventListener("wheel", blockPageScrollOnWheel, { passive: false });
    return () => {
      observer.disconnect();
      el.removeEventListener("wheel", blockPageScrollOnWheel);
    };
  }, []);

  useEffect(() => {
    if (processed || enhanced) {
      viewport.current = null;
      setStatus("fallback");
      setFallbackReason(
        processed
          ? "B 서버 처리 결과"
          : "Enhanced DICOM의 프레임별 변환을 서버에서 적용합니다.",
      );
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
      markFrameLoaded(pane.source.hash, frameIndex);
      onFrameDisplayedRef.current?.(frameIndex);
      bump();
    }

    function onPrepareSnapshot() {
      try {
        viewport.current?.render();
      } catch {
        /* ignore disposed viewport */
      }
    }
    window.addEventListener("pacs:prepare-snapshot", onPrepareSnapshot);

    function releaseGpu() {
      gpuPredecodeController.abort();
      window.removeEventListener("pacs:prepare-snapshot", onPrepareSnapshot);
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
    setLoadedFrames(new Set(getClientCache(api).loadedFramesByHash.get(pane.source.hash) ?? []));
    const gpuPredecodeController = new AbortController();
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
            () =>
              showServerImage("GPU 프레임의 표시 완료를 확인하지 못했습니다."),
            3000,
          );
          vp.render();
        };
        setStatus("ready");
        renderGpuFrame.current(initialFrame);
        // Background progressive GPU pre-decode so `로드됨 N/255` fills automatically and Cine/scroll is instant.
        if (
          pane.source.frameCount > 1 &&
          typeof lib.core.imageLoader?.loadAndCacheImage === "function"
        ) {
          const sourceHash = pane.source.hash;
          const totalFrames = pane.source.frameCount;
          const order: number[] = [];
          for (let offset = 1; offset < totalFrames; offset++) {
            order.push((initialFrame + offset) % totalFrames);
          }
          for (const idx of order) {
            void gpuPredecodeWindow
              .enqueue(async () => {
                if (disposed || usingServer || gpuPredecodeController.signal.aborted) return;
                await lib.core.imageLoader.loadAndCacheImage(ids[idx]);
                if (!disposed && !usingServer) markFrameLoaded(sourceHash, idx);
              }, gpuPredecodeController.signal)
              .catch(() => {});
          }
        }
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
  }, [pane.source.hash, pane.generation, pane.id, processed, enhanced]);

  const clearAnnotationDrafts = () => {
    setDraw(null);
    setPenDraft(null);
    setAngleDraft([]);
    setAngleHover(null);
    setQuadDraft([]);
    setQuadHover(null);
    setPolyDraft([]);
    setPolyHover(null);
    setCircle3Draft([]);
    setCircle3Hover(null);
    setCalibrateDraft(null);
    setFreehandDraft(null);
    setHandlePreview(null);
    setAnnotationPreview(null);
    setBoxDraft(null);
    setLassoDraft(null);
    setMultiSelected([]);
    setHoveredObjectId(null);
    setCalloutEditor(null);
    setSelectedControl(null);
  };
  useLayoutEffect(() => {
    gesture.current = null;
    clearAnnotationDrafts();
    setDisplayedFrame(null);
    setProbe(null);
  }, [frameKey]);
  useLayoutEffect(() => {
    if (!annotationsHidden) return;
    if (gesture.current && !isViewTool(gesture.current.tool)) {
      gesture.current = null;
    }
    clearAnnotationDrafts();
    setPointSelectionMode(false);
  }, [annotationsHidden]);
  useEffect(() => {
    if (tool !== "angle") {
      setAngleDraft([]);
      setAngleHover(null);
    }
    if (tool !== "circle3") {
      setCircle3Draft([]);
      setCircle3Hover(null);
    }
    if (tool !== "calibrate") setCalibrateDraft(null);
    if (tool !== "cobb" && tool !== "ctr") {
      setQuadDraft([]);
      setQuadHover(null);
    }
    if (tool !== "loupe") setLoupePos(null);
    if (!["note", "arrow", "select"].includes(tool)) setCalloutEditor(null);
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
          // setCamera handles both edges of a flip in Cornerstone.
          vp.setCamera({
            flipHorizontal: view.flipH,
            flipVertical: view.flipV,
          });
          vp.setViewPresentation({
            rotation: rotationDeg,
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
          if (!cancelled && serial === renderSerial.current) {
            setPaint((n) => n + 1);
          }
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
    let cancelled = false;
    const prefetchController = new AbortController();
    const src = pane.source;
    const { fallbackCache: cache, fallbackInFlight: inFlight } = getClientCache(api);

    const buildPath = (frameIdx: number) =>
      seriesPath(src.study.study_id, src.series.series_id) +
      `/instances/${encodeURIComponent(src.instance.sop_uid)}/frames/${frameIdx}` +
      query({
        issuer: src.study.issuer,
        patient_id: src.study.patient_id,
        center: view.center,
        width: view.width,
        inverted: view.invert,
      });

    const buildKey = (frameIdx: number) =>
      `${src.hash}:${frameIdx}:${view.center ?? ""}:${view.width ?? ""}:${view.invert ? 1 : 0}`;

    const rememberBlob = (key: string, blobUrl: string) => {
      const existing = cache.get(key);
      if (existing && existing !== blobUrl) URL.revokeObjectURL(existing);
      cache.delete(key);
      cache.set(key, blobUrl);
      while (cache.size > MAX_FALLBACK_FRAME_CACHE) {
        const oldestKey = cache.keys().next().value;
        if (oldestKey === undefined || oldestKey === key) break;
        const oldestUrl = cache.get(oldestKey);
        if (oldestUrl) URL.revokeObjectURL(oldestUrl);
        cache.delete(oldestKey);
      }
    };

    const loadFrameIntoCache = (
      frameIdx: number,
      key: string,
      signal?: AbortSignal,
    ): Promise<string> => {
      const hit = cache.get(key);
      if (hit) {
        cache.delete(key);
        cache.set(key, hit);
        return Promise.resolve(hit);
      }
      const pending = inFlight.get(key);
      if (pending) return pending;
      const promise = frameDownloadWindow
        .enqueue(
          () => api.binary(buildPath(frameIdx), undefined, signal),
          signal,
        )
        .then((result) => {
          const blobUrl = URL.createObjectURL(result.blob);
          rememberBlob(key, blobUrl);
          if (!cancelled) markFrameLoaded(src.hash, frameIdx);
          return blobUrl;
        })
        .finally(() => {
          inFlight.delete(key);
        });
      inFlight.set(key, promise);
      return promise;
    };

    const schedulePrefetch = () => {
      if (cancelled || src.frameCount <= 1) return;
      // Continuously drip-prefetch up to MAX_FALLBACK_FRAME_CACHE frames ahead in background
      // so `로드됨 N/255` climbs smoothly without requiring manual frame scrubbing.
      const totalAhead = Math.min(MAX_FALLBACK_FRAME_CACHE - 1, src.frameCount - 1);
      let cursor = 1;
      const launchBatch = () => {
        if (cancelled || prefetchController.signal.aborted) return;
        let launched = 0;
        const batchPromises: Promise<unknown>[] = [];
        while (cursor <= totalAhead && launched < PREFETCH_AHEAD_FRAMES) {
          const nextIdx = (pane.frame + cursor) % src.frameCount;
          cursor++;
          const nextKey = buildKey(nextIdx);
          if (cache.has(nextKey) || inFlight.has(nextKey)) continue;
          launched++;
          batchPromises.push(
            loadFrameIntoCache(nextIdx, nextKey, prefetchController.signal).catch(() => {}),
          );
        }
        if (batchPromises.length > 0 && cursor <= totalAhead) {
          void Promise.all(batchPromises).then(() => launchBatch());
        }
      };
      launchBatch();
    };

    const currentKey = buildKey(pane.frame);
    const cachedUrl = cache.get(currentKey);
    if (cachedUrl) {
      cache.delete(currentKey);
      cache.set(currentKey, cachedUrl);
      setFallback({ key: fallbackKey, url: cachedUrl });
      schedulePrefetch();
      return () => {
        cancelled = true;
        prefetchController.abort();
      };
    }

    setFallback({ key: "", url: "" });
    const timer = setTimeout(() => {
      void loadFrameIntoCache(pane.frame, currentKey)
        .then((blobUrl) => {
          if (!cancelled) {
            setFallback({ key: fallbackKey, url: blobUrl });
            schedulePrefetch();
          }
        })
        .catch((error: unknown) => {
          if (!cancelled && (error as Error)?.name !== "AbortError") {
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
    }, 30);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      prefetchController.abort();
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

  const original = (
    event: {
      clientX: number;
      clientY: number;
    },
    mode: "strict" | "clamp" | "unbounded" = "strict",
  ): Point | null => {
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
    if (mode === "unbounded") return xy;
    if (mode === "clamp") {
      return [
        Math.max(0, Math.min(frame.ref.width - 1, xy[0])),
        Math.max(0, Math.min(frame.ref.height - 1, xy[1])),
      ];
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
  const wheelAction = useRef<(event: WheelEvent) => void>(() => {});
  wheelAction.current = (e) => {
    if (!active || !e.deltaY || (e.target as Element | null)?.closest("button,input,select,textarea")) return;
    e.preventDefault();
    const direction = Math.sign(e.deltaY);
    if (!e.ctrlKey && onStackStep) {
      onStackStep(direction);
    } else if (!e.ctrlKey && pane.source.frameCount > 1) {
      onFrame(Math.max(0, Math.min(pane.source.frameCount - 1, pane.frame + direction)));
    } else {
      const box = wrapper.current?.getBoundingClientRect();
      const cursorX = box ? e.clientX - box.left - box.width / 2 : 0;
      const cursorY = box ? e.clientY - box.top - box.height / 2 : 0;
      const { zoom, pan } = computeCursorAnchoredZoom(view.zoom, view.pan, Math.exp(-e.deltaY / 400), cursorX, cursorY);
      onView({ ...view, zoom, pan });
    }
  };
  useEffect(() => {
    const host = wrapper.current;
    if (!host) return;
    const wheel = (event: WheelEvent) => wheelAction.current(event);
    host.addEventListener("wheel", wheel, { passive: false });
    return () => host.removeEventListener("wheel", wheel);
  }, []);
  useLayoutEffect(() => {
    if (!centerReader) return;
    const read = () => {
      const box = wrapper.current?.getBoundingClientRect();
      return box ? original({ clientX: box.left + box.width / 2, clientY: box.top + box.height / 2 }, "clamp") : null;
    };
    centerReader.current = read;
    return () => {
      if (centerReader.current === read) centerReader.current = null;
    };
  });
  useEffect(() => {
    if (!active || !restoreCenter || !frameReady || !wrapper.current) return;
    const box = wrapper.current.getBoundingClientRect();
    let position: Point;
    if (status === "ready" && viewport.current && !processed) {
      position = canvasPoint(restoreCenter);
      if (position[0] === -10000) return;
    } else {
      const matrix = wrapper.current.querySelector<SVGGraphicsElement>("[data-image-plane]")?.getScreenCTM();
      if (!matrix) return;
      const screen = new DOMPoint(restoreCenter[0] + 0.5, restoreCenter[1] + 0.5).matrixTransform(matrix);
      position = [screen.x - box.left, screen.y - box.top];
    }
    onCenterRestored?.();
    onView({
      ...view,
      pan: [view.pan[0] + box.width / 2 - position[0], view.pan[1] + box.height / 2 - position[1]],
    });
  }, [active, restoreCenter, frameReady, status, processed]);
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
  const getVerifiedSpacing = (): [number | null, number | null] => {
    if (
      calibration?.key === frameKey &&
      calibration.data.status === "verified"
    ) {
      const col = Number(calibration.data.column_spacing_mm);
      const row = Number(calibration.data.row_spacing_mm);
      if (Number.isFinite(col) && col > 0 && Number.isFinite(row) && row > 0) {
        return [col, row];
      }
    }
    if (
      manualSpacingMm &&
      Number.isFinite(manualSpacingMm) &&
      manualSpacingMm > 0
    ) {
      return [manualSpacingMm, manualSpacingMm];
    }
    return [null, null];
  };
  const getImageScalars = (): {
    scalars: ArrayLike<number>;
    width: number;
    height: number;
  } | null => {
    try {
      const vp = viewport.current;
      if (!vp || status !== "ready" || processed) return null;
      const imgData = vp.getImageData()?.imageData;
      const scalars = imgData?.getPointData()?.getScalars()?.getData();
      const dims = imgData?.getDimensions?.();
      if (!scalars || !dims || dims.length < 2) return null;
      return { scalars, width: dims[0], height: dims[1] };
    } catch {
      return null;
    }
  };
  const sampleRoiStats = (
    bounds: [number, number, number, number],
    insideTest: (x: number, y: number) => boolean,
  ) => {
    const img = getImageScalars();
    if (!img) return null;
    return computeRoiStatsFromScalars(
      img.scalars,
      img.width,
      img.height,
      bounds,
      insideTest,
    );
  };
  const drawingControlPoints = (d: DrawingOverlay): Point[] => {
    if (d.kind === "ellipse") {
      const [x0, y0, x1, y1] = d.bounds,
        cx = (x0 + x1) / 2,
        cy = (y0 + y1) / 2;
      return [
        [cx, cy],
        [x0, cy],
        [cx, y0],
        [x1, cy],
        [cx, y1],
      ];
    }
    if (d.kind === "arrow") return [d.points[0], d.points[1]];
    if (d.kind === "note" || d.kind === "probe" || d.kind === "stamp")
      return [d.point];
    if (d.kind === "ref_line") return [d.points[0], d.points[1]];
    if (d.kind === "circle3") return [d.points[0], d.points[1], d.points[2]];
    if (d.kind === "bidirectional")
      return [d.longAxis[0], d.longAxis[1], d.shortAxis[0], d.shortAxis[1]];
    if (d.kind === "angle") return [d.points[0], d.points[1], d.points[2]];
    if (d.kind === "cobb" || d.kind === "ctr")
      return [d.points[0], d.points[1], d.points[2], d.points[3]];
    if (d.kind === "polyline" || d.kind === "polygon") return d.points;
    return [];
  };
  const transformDrawing = (
    drawing: Extract<DrawingOverlay, { kind: "arrow" | "pen" }>,
    degrees: number,
    scale: number,
  ) => {
    const [x0, y0, x1, y1] = drawing.points.reduce(
      ([minX, minY, maxX, maxY], [x, y]) =>
        [Math.min(minX, x), Math.min(minY, y), Math.max(maxX, x), Math.max(maxY, y)],
      [Infinity, Infinity, -Infinity, -Infinity],
    );
    const cx = (x0 + x1) / 2;
    const cy = (y0 + y1) / 2;
    const angle = (degrees * Math.PI) / 180;
    const cos = Math.cos(angle) * scale;
    const sin = Math.sin(angle) * scale;
    const transform = ([x, y]: Point): Point => [
      Math.round(cx + (x - cx) * cos - (y - cy) * sin),
      Math.round(cy + (x - cx) * sin + (y - cy) * cos),
    ];
    const updated: DrawingOverlay = drawing.kind === "arrow"
      ? { ...drawing, points: [transform(drawing.points[0]), transform(drawing.points[1])] }
      : { ...drawing, points: drawing.points.map(transform) };
    if (
      !updated.points.every((p) => pointInImage(p, frame.ref.width, frame.ref.height)) ||
      !updated.points.some(([x, y], i) => i > 0 && (x !== updated.points[0][0] || y !== updated.points[0][1]))
    ) {
      onError("도형이 영상 범위를 벗어나거나 너무 작아 변환할 수 없습니다.");
      return;
    }
    if (updated.points.some(([x, y], i) => x !== drawing.points[i][0] || y !== drawing.points[i][1]))
      onUpdateDrawing?.(updated);
  };
  const annotationControlPoints = (a: Annotation): Point[] => {
    if (a.kind === "line") return [a.points[0], a.points[1]];
    const b = a.bounds;
    return [
      [b[0], b[1]],
      [b[2] - 1, b[1]],
      [b[2] - 1, b[3] - 1],
      [b[0], b[3] - 1],
    ];
  };
  const applyAnnotationHandleMove = (
    a: Annotation,
    handleIndex: number,
    nextPt: Point,
  ): Annotation => {
    if (a.kind === "line") {
      const pts: [Point, Point] = [a.points[0], a.points[1]];
      pts[handleIndex] = nextPt;
      if (pts[0][0] === pts[1][0] && pts[0][1] === pts[1][1]) return a;
      return { ...a, points: pts };
    }
    const b = a.bounds;
    const corners: Point[] = [
      [b[0], b[1]],
      [b[2] - 1, b[1]],
      [b[2] - 1, b[3] - 1],
      [b[0], b[3] - 1],
    ];
    const anchor = corners[(handleIndex + 2) % 4];
    const x0 = Math.min(anchor[0], nextPt[0]);
    const y0 = Math.min(anchor[1], nextPt[1]);
    const x1 = Math.max(anchor[0], nextPt[0]) + 1;
    const y1 = Math.max(anchor[1], nextPt[1]) + 1;
    if (x1 - x0 < 2 || y1 - y0 < 2) return a;
    return { ...a, bounds: [x0, y0, x1, y1] };
  };
  const annotationToGeometry = (a: Annotation): Geometry => {
    if (a.kind === "line") {
      return geometryFor("line", a.points[0], a.points[1], frame.ref);
    }
    return geometryFor(
      "rectangle",
      [a.bounds[0], a.bounds[1]],
      [a.bounds[2] - 1, a.bounds[3] - 1],
      frame.ref,
    );
  };
  const clampDeltaForPoints = (
    pts: Point[],
    rawDx: number,
    rawDy: number,
  ): [number, number] => {
    if (pts.length === 0) return [0, 0];
    let minDx = -Infinity,
      maxDx = Infinity,
      minDy = -Infinity,
      maxDy = Infinity;
    for (const [px, py] of pts) {
      minDx = Math.max(minDx, -px);
      maxDx = Math.min(maxDx, frame.ref.width - 1 - px);
      minDy = Math.max(minDy, -py);
      maxDy = Math.min(maxDy, frame.ref.height - 1 - py);
    }
    return [
      Math.round(Math.max(minDx, Math.min(maxDx, rawDx))),
      Math.round(Math.max(minDy, Math.min(maxDy, rawDy))),
    ];
  };
  const translateAnnotation = (
    a: Annotation,
    rawDx: number,
    rawDy: number,
  ): Annotation => {
    if (a.kind === "line") {
      const [dx, dy] = clampDeltaForPoints(a.points, rawDx, rawDy);
      return {
        ...a,
        points: [
          [a.points[0][0] + dx, a.points[0][1] + dy],
          [a.points[1][0] + dx, a.points[1][1] + dy],
        ],
      };
    }
    const [x0, y0, x1, y1] = a.bounds;
    const [dx, dy] = clampDeltaForPoints(
      [
        [x0, y0],
        [x1 - 1, y1 - 1],
      ],
      rawDx,
      rawDy,
    );
    return { ...a, bounds: [x0 + dx, y0 + dy, x1 + dx, y1 + dy] };
  };
  const translateDrawing = (
    d: DrawingOverlay,
    rawDx: number,
    rawDy: number,
    recomputeStats = false,
  ): DrawingOverlay => {
    const shiftPts = (pts: Point[]): Point[] => {
      const [dx, dy] = clampDeltaForPoints(pts, rawDx, rawDy);
      return pts.map(([px, py]) => [px + dx, py + dy]);
    };
    if (d.kind === "ellipse") {
      const [x0, y0, x1, y1] = d.bounds;
      const [dx, dy] = clampDeltaForPoints(
        [
          [x0, y0],
          [x1 - 1, y1 - 1],
        ],
        rawDx,
        rawDy,
      );
      const bounds: [number, number, number, number] = [
        x0 + dx,
        y0 + dy,
        x1 + dx,
        y1 + dy,
      ];
      if (!recomputeStats) return { ...d, bounds };
      const cx = (bounds[0] + bounds[2]) / 2,
        cy = (bounds[1] + bounds[3]) / 2,
        rx = Math.max(0.5, (bounds[2] - bounds[0]) / 2),
        ry = Math.max(0.5, (bounds[3] - bounds[1]) / 2);
      const stats = sampleRoiStats(
        bounds,
        (x, y) => ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1,
      );
      return { ...d, bounds, stats };
    }
    if (d.kind === "note" || d.kind === "stamp") {
      const [pt] = shiftPts([d.point]);
      return { ...d, point: pt };
    }
    if (d.kind === "probe") {
      const [pt] = shiftPts([d.point]);
      const val = samplePixelValue(pt);
      const label =
        val !== null
          ? `${val} ${d.unit} (${pt[0]}, ${pt[1]})`
          : `(${pt[0]}, ${pt[1]})`;
      return { ...d, point: pt, value: val, label };
    }
    if (d.kind === "arrow" || d.kind === "ref_line") {
      const pts = shiftPts(d.points) as [Point, Point];
      return { ...d, points: pts };
    }
    if (d.kind === "circle3") {
      const [dx, dy] = clampDeltaForPoints(d.points, rawDx, rawDy);
      return {
        ...d,
        points: [
          [d.points[0][0] + dx, d.points[0][1] + dy],
          [d.points[1][0] + dx, d.points[1][1] + dy],
          [d.points[2][0] + dx, d.points[2][1] + dy],
        ],
        center: [d.center[0] + dx, d.center[1] + dy],
      };
    }
    if (d.kind === "bidirectional") {
      const [dx, dy] = clampDeltaForPoints(
        [...d.longAxis, ...d.shortAxis],
        rawDx,
        rawDy,
      );
      return {
        ...d,
        longAxis: [
          [d.longAxis[0][0] + dx, d.longAxis[0][1] + dy],
          [d.longAxis[1][0] + dx, d.longAxis[1][1] + dy],
        ],
        shortAxis: [
          [d.shortAxis[0][0] + dx, d.shortAxis[0][1] + dy],
          [d.shortAxis[1][0] + dx, d.shortAxis[1][1] + dy],
        ],
      };
    }
    if (d.kind === "angle") {
      const pts = shiftPts(d.points) as [Point, Point, Point];
      return { ...d, points: pts };
    }
    if (d.kind === "cobb" || d.kind === "ctr") {
      const pts = shiftPts(d.points) as [Point, Point, Point, Point];
      return { ...d, points: pts };
    }
    if (
      d.kind === "polygon" ||
      d.kind === "freehand_roi" ||
      d.kind === "magic_wand"
    ) {
      const pts = shiftPts(d.points);
      const nextSeed =
        d.kind === "magic_wand" ? shiftPts([d.seed])[0] : undefined;
      if (!recomputeStats) {
        return d.kind === "magic_wand"
          ? { ...d, points: pts, seed: nextSeed! }
          : { ...d, points: pts };
      }
      const xs = pts.map((p) => p[0]);
      const ys = pts.map((p) => p[1]);
      const bounds: [number, number, number, number] = [
        Math.min(...xs),
        Math.min(...ys),
        Math.max(...xs),
        Math.max(...ys),
      ];
      const stats = sampleRoiStats(bounds, (x, y) => pointInPolygon([x, y], pts));
      return d.kind === "magic_wand"
        ? { ...d, points: pts, seed: nextSeed!, stats }
        : { ...d, points: pts, stats };
    }
    return { ...d, points: shiftPts(d.points) };
  };
  const updateContourPoints = (
    d: DrawingOverlay,
    pts: Point[],
  ): DrawingOverlay => {
    const [colMm, rowMm] = getVerifiedSpacing();
    if (d.kind === "polyline") {
      const { lengthPx, lengthMm } = computePolylineLength(pts, colMm, rowMm);
      const lenText = lengthMm !== null ? `${lengthMm} mm` : `${lengthPx} px`;
      return {
        ...d,
        points: pts,
        lengthPx,
        lengthMm,
        label: `꺾은선 길이 ${lenText}`,
      };
    }
    if (d.kind === "polygon") {
      const metrics = computePolygonMetrics(pts, colMm, rowMm);
      const xs = pts.map((p) => p[0]);
      const ys = pts.map((p) => p[1]);
      const bounds: [number, number, number, number] = [
        Math.min(...xs),
        Math.min(...ys),
        Math.max(...xs),
        Math.max(...ys),
      ];
      const stats = sampleRoiStats(bounds, (x, y) =>
        pointInPolygon([x, y], pts),
      );
      const areaText =
        metrics.areaMm2 !== null
          ? `${metrics.areaMm2} mm²`
          : `${metrics.areaPx} px²`;
      return {
        ...d,
        points: pts,
        ...metrics,
        stats,
        label: `다각 ROI ${areaText}`,
      };
    }
    return d;
  };
  const deleteControlPoint = (drawing: DrawingOverlay, indices: number[]) => {
    if (drawing.kind !== "polygon" && drawing.kind !== "polyline") return;
    const minimum = drawing.kind === "polygon" ? 3 : 2;
    if (
      drawing.points.length - new Set(indices).size < minimum ||
      indices.some(
        (i) => !Number.isInteger(i) || i < 0 || i >= drawing.points.length,
      )
    )
      return;
    const points = drawing.points.filter((_, i) => !indices.includes(i));
    current.current.onUpdateDrawing?.(updateContourPoints(drawing, points));
    setSelectedControl(null);
  };
  const applyHandleMove = (
    d: DrawingOverlay,
    handleIndex: number,
    nextPt: Point,
  ): DrawingOverlay => {
    const [colMm, rowMm] = getVerifiedSpacing();
    if (d.kind === "ellipse") {
      let [x0, y0, x1, y1] = d.bounds;
      if (handleIndex === 0) {
        const dx = Math.max(
          -x0,
          Math.min(frame.ref.width - x1, nextPt[0] - (x0 + x1) / 2),
        );
        const dy = Math.max(
          -y0,
          Math.min(frame.ref.height - y1, nextPt[1] - (y0 + y1) / 2),
        );
        x0 += dx;
        x1 += dx;
        y0 += dy;
        y1 += dy;
      } else if (handleIndex === 1) x0 = Math.min(nextPt[0], x1 - 2);
      else if (handleIndex === 2) y0 = Math.min(nextPt[1], y1 - 2);
      else if (handleIndex === 3) x1 = Math.max(nextPt[0], x0 + 2);
      else if (handleIndex === 4) y1 = Math.max(nextPt[1], y0 + 2);
      const bounds: [number, number, number, number] = [x0, y0, x1, y1];
      const metrics = computeEllipseMetrics(bounds, colMm, rowMm);
      const cx = (x0 + x1) / 2,
        cy = (y0 + y1) / 2,
        rx = (x1 - x0) / 2,
        ry = (y1 - y0) / 2;
      const stats = sampleRoiStats(
        bounds,
        (x, y) => ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1,
      );
      return {
        ...d,
        bounds,
        ...metrics,
        stats,
        label: `타원 ROI ${metrics.areaMm2 !== null ? `${metrics.areaMm2} mm²` : `${metrics.areaPx} px²`}`,
      };
    }
    if (d.kind === "arrow") {
      const pts: [Point, Point] = [d.points[0], d.points[1]];
      pts[handleIndex] = nextPt;
      return { ...d, points: pts };
    }
    if (d.kind === "note" || d.kind === "stamp") {
      return { ...d, point: nextPt };
    }
    if (d.kind === "ref_line") {
      const pts: [Point, Point] = [d.points[0], d.points[1]];
      if (d.orientation === "horizontal") {
        pts[handleIndex] = [nextPt[0], pts[1 - handleIndex][1]];
      } else {
        pts[handleIndex] = [pts[1 - handleIndex][0], nextPt[1]];
      }
      const seg = computeSegmentLength(pts[0], pts[1], colMm, rowMm);
      const label =
        seg.mm !== null
          ? `${d.orientation === "horizontal" ? "수평" : "수직"} 기준선 ${seg.mm} mm`
          : `${d.orientation === "horizontal" ? "수평" : "수직"} 기준선 ${seg.px} px`;
      return { ...d, points: pts, deltaPx: seg.px, deltaMm: seg.mm, label };
    }
    if (d.kind === "circle3") {
      const pts: [Point, Point, Point] = [
        d.points[0],
        d.points[1],
        d.points[2],
      ];
      pts[handleIndex] = nextPt;
      const fit = computeCircumcircle(pts[0], pts[1], pts[2], colMm, rowMm);
      if (!fit) return d;
      const label =
        fit.radiusMm !== null
          ? `3점 원 R=${fit.radiusMm} mm (D=${Math.round(fit.radiusMm * 20) / 10} mm)`
          : `3점 원 R=${fit.radiusPx} px`;
      return {
        ...d,
        points: pts,
        center: fit.center,
        radiusPx: fit.radiusPx,
        radiusMm: fit.radiusMm,
        label,
      };
    }
    if (d.kind === "probe") {
      const val = samplePixelValue(nextPt);
      const label =
        val !== null
          ? `${val} ${d.unit} (${nextPt[0]}, ${nextPt[1]})`
          : `(${nextPt[0]}, ${nextPt[1]})`;
      return { ...d, point: nextPt, value: val, label };
    }
    if (d.kind === "bidirectional") {
      const longAxis: [Point, Point] = [d.longAxis[0], d.longAxis[1]];
      const shortAxis: [Point, Point] = [d.shortAxis[0], d.shortAxis[1]];
      if (handleIndex < 2) longAxis[handleIndex] = nextPt;
      else shortAxis[handleIndex - 2] = nextPt;
      const longLen = computeSegmentLength(
        longAxis[0],
        longAxis[1],
        colMm,
        rowMm,
      );
      const shortLen = computeSegmentLength(
        shortAxis[0],
        shortAxis[1],
        colMm,
        rowMm,
      );
      const label =
        longLen.mm !== null && shortLen.mm !== null
          ? `RECIST ${longLen.mm} × ${shortLen.mm} mm`
          : `RECIST ${longLen.px} × ${shortLen.px} px`;
      return {
        ...d,
        longAxis,
        shortAxis,
        longPx: longLen.px,
        shortPx: shortLen.px,
        longMm: longLen.mm,
        shortMm: shortLen.mm,
        label,
      };
    }
    if (d.kind === "angle") {
      const pts: [Point, Point, Point] = [
        d.points[0],
        d.points[1],
        d.points[2],
      ];
      pts[handleIndex] = nextPt;
      const degrees = computeAngleDegrees(pts[0], pts[1], pts[2]);
      return { ...d, points: pts, degrees, label: `각도 ${degrees}°` };
    }
    if (d.kind === "cobb") {
      const pts: [Point, Point, Point, Point] = [
        d.points[0],
        d.points[1],
        d.points[2],
        d.points[3],
      ];
      pts[handleIndex] = nextPt;
      const degrees = computeCobbDegrees(pts[0], pts[1], pts[2], pts[3]);
      return { ...d, points: pts, degrees, label: `Cobb ${degrees}°` };
    }
    if (d.kind === "ctr") {
      const pts: [Point, Point, Point, Point] = [
        d.points[0],
        d.points[1],
        d.points[2],
        d.points[3],
      ];
      pts[handleIndex] = nextPt;
      const { heartPx, thoraxPx, ratio } = computeCtrRatio(
        pts[0],
        pts[1],
        pts[2],
        pts[3],
      );
      return {
        ...d,
        points: pts,
        heartPx,
        thoraxPx,
        ratio,
        label: `CTR ${ratio.toFixed(2)} (${(ratio * 100).toFixed(1)}%)`,
      };
    }
    if (d.kind === "polyline" || d.kind === "polygon") {
      const points = [...d.points];
      points[handleIndex] = nextPt;
      return updateContourPoints(d, points);
    }
    return d;
  };
  const clampPopoverScreen = (rawX: number, rawY: number): Point => {
    const vw = typeof window !== "undefined" ? window.innerWidth : 1024;
    const vh = typeof window !== "undefined" ? window.innerHeight : 768;
    const popW = 290;
    const popH = 190;
    return [
      Math.max(10, Math.min(rawX, Math.max(10, vw - popW - 10))),
      Math.max(10, Math.min(rawY, Math.max(10, vh - popH - 10))),
    ];
  };
  const openCalloutEditorFor = (d: DrawingOverlay, screenOverride?: Point) => {
    if (d.kind !== "note" && d.kind !== "arrow") return;
    let screen: Point;
    if (screenOverride) {
      screen = clampPopoverScreen(screenOverride[0], screenOverride[1]);
    } else {
      const box = wrapper.current?.getBoundingClientRect();
      const anchor = d.kind === "note" ? d.point : d.points[0];
      const pt =
        status === "ready" && !processed ? canvasPoint(anchor) : [40, 40];
      screen = clampPopoverScreen(
        (box?.left ?? 0) + pt[0] + 10,
        (box?.top ?? 0) + pt[1] + 10,
      );
    }
    setCalloutEditor({
      kind: d.kind,
      editId: d.id,
      point: d.kind === "note" ? d.point : undefined,
      points: d.kind === "arrow" ? d.points : undefined,
      screen,
      text: d.text,
      meaning: d.meaning || "",
      color: d.color,
    });
  };
  const finishPolyDraft = (rawPts: Point[], modeKind: "polygon" | "polyline") => {
    const pts = rawPts.filter(
      (p, idx) =>
        idx === 0 ||
        Math.hypot(p[0] - rawPts[idx - 1][0], p[1] - rawPts[idx - 1][1]) >= 1,
    );
    const [colMm, rowMm] = getVerifiedSpacing();
    if (modeKind === "polygon" && pts.length >= 3) {
      const metrics = computePolygonMetrics(pts, colMm, rowMm);
      const xs = pts.map((p) => p[0]);
      const ys = pts.map((p) => p[1]);
      const bounds: [number, number, number, number] = [
        Math.min(...xs),
        Math.min(...ys),
        Math.max(...xs),
        Math.max(...ys),
      ];
      const stats = sampleRoiStats(bounds, (x, y) =>
        pointInPolygon([x, y], pts),
      );
      const areaText =
        metrics.areaMm2 !== null
          ? `${metrics.areaMm2} mm²`
          : `${metrics.areaPx} px²`;
      const newId = id();
      current.current.onDrawing?.({
        id: newId,
        kind: "polygon",
        points: pts,
        ...metrics,
        stats,
        color: drawColor,
        label: `다각형 ROI ${areaText}`,
      });
      onSelect(newId);
    } else if (modeKind === "polyline" && pts.length >= 2) {
      const { lengthPx, lengthMm } = computePolylineLength(pts, colMm, rowMm);
      const lenText = lengthMm !== null ? `${lengthMm} mm` : `${lengthPx} px`;
      const newId = id();
      current.current.onDrawing?.({
        id: newId,
        kind: "polyline",
        points: pts,
        lengthPx,
        lengthMm,
        color: drawColor,
        label: `꺾은선 길이 ${lenText}`,
      });
      onSelect(newId);
    }
    setPolyDraft([]);
    setPolyHover(null);
  };
  useEffect(() => {
    if (!contextMenu) return;
    const closeOutside = (e: PointerEvent) => {
      if (!(e.target instanceof Element) || !e.target.closest(".viewport-context-menu")) {
        setContextMenu(null);
      }
    };
    window.addEventListener("pointerdown", closeOutside);
    return () => window.removeEventListener("pointerdown", closeOutside);
  }, [contextMenu]);
  useEffect(() => {
    setPolyDraft([]);
    setPolyHover(null);
    setFreehandDraft(null);
    setHandlePreview(null);
  }, [tool, pane.frame]);
  useEffect(() => {
    setPointSelectionMode(false);
  }, [frameKey, pane.selected, tool, active]);
  useEffect(() => {
    setSelectedControl(null);
  }, [
    frameKey,
    pane.selected,
    tool,
    active,
    annotationsHidden,
    annotationsLocked,
  ]);
  useEffect(() => {
    setSelectedControl((selected) => {
      if (!selected) return selected;
      const drawing = frame.drawings?.find((d) => d.id === selected.id);
      const count = drawing ? drawingControlPoints(drawing).length : 0;
      const indices = selected.indices.filter((i) => i >= 0 && i < count);
      return indices.length === selected.indices.length
        ? selected
        : indices.length
          ? { ...selected, indices }
          : null;
    });
  }, [frame.drawings]);
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!active) return;
      const editing =
        e.target instanceof Element &&
        e.target.closest(
          'textarea,select,[contenteditable="true"],input:not([type="range"]):not([type="checkbox"]):not([type="radio"]):not([type="color"])',
        );
      if (
        (e.key === "Delete" || e.key === "Backspace") &&
        (selectedControl || pointSelectionMode) &&
        !editing
      ) {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (
          annotationsLocked ||
          annotationsHidden ||
          !frameReady ||
          tool !== "select"
        )
          return;
        const drawing = frame.drawings?.find(
          (d) => d.id === selectedControl?.id,
        );
        if (drawing && selectedControl)
          deleteControlPoint(drawing, selectedControl.indices);
        return;
      }
      if (e.key === "Escape") {
        gesture.current = null;
        clearAnnotationDrafts();
        setContextMenu(null);
        if (active && tool === "select") current.current.onSelect("");
        return;
      }
      if (annotationsHidden) return;
      if (
        e.key === "Enter" &&
        (tool === "polygon" || tool === "polyline") &&
        polyDraft.length >= (tool === "polygon" ? 3 : 2) &&
        !editing
      ) {
        e.preventDefault();
        finishPolyDraft(polyDraft, tool);
      } else if (
        e.key === "Backspace" &&
        (tool === "polygon" || tool === "polyline") &&
        polyDraft.length > 0 &&
        !editing
      ) {
        e.preventDefault();
        setPolyDraft((old) => old.slice(0, -1));
      } else if (
        (e.key === "Delete" || e.key === "Backspace") &&
        multiSelected.length > 0 &&
        !editing
      ) {
        e.preventDefault();
        e.stopImmediatePropagation();
        current.current.onErase?.(multiSelected);
        setMultiSelected([]);
        current.current.onSelect("");
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [
    active,
    multiSelected,
    tool,
    polyDraft,
    selectedControl,
    pointSelectionMode,
    frame,
    annotationsLocked,
    annotationsHidden,
    frameReady,
  ]);
  const pointInPolygon = (pt: Point, poly: Point[]): boolean => {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const xi = poly[i][0],
        yi = poly[i][1],
        xj = poly[j][0],
        yj = poly[j][1];
      const intersect =
        yi > pt[1] !== yj > pt[1] &&
        pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi || 1e-9) + xi;
      if (intersect) inside = !inside;
    }
    return inside;
  };
  const objectSamplePoints = (
    item:
      | { kind: "ann"; data: Annotation }
      | { kind: "draw"; data: DrawingOverlay },
  ): Point[] => {
    if (item.kind === "ann") {
      const a = item.data;
      if (a.kind === "rectangle") {
        const [x0, y0, x1, y1] = a.bounds;
        return [
          [x0, y0],
          [x1, y0],
          [x1, y1],
          [x0, y1],
          [(x0 + x1) / 2, (y0 + y1) / 2],
        ];
      }
      const [p0, p1] = a.points;
      return [p0, p1, [(p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2]];
    }
    const d = item.data;
    if (d.kind === "ellipse") {
      const [x0, y0, x1, y1] = d.bounds;
      return [
        [x0, y0],
        [x1, y0],
        [x1, y1],
        [x0, y1],
        [(x0 + x1) / 2, (y0 + y1) / 2],
      ];
    }
    if (d.kind === "note" || d.kind === "probe" || d.kind === "stamp")
      return [d.point];
    if (d.kind === "circle3") return [d.center, ...d.points];
    if (d.kind === "bidirectional")
      return [d.longAxis[0], d.longAxis[1], d.shortAxis[0], d.shortAxis[1]];
    return d.points;
  };
  const findObjectsInBox = (
    a: Point,
    b: Point,
    crossing: boolean,
  ): string[] => {
    const minX = Math.min(a[0], b[0]),
      maxX = Math.max(a[0], b[0]),
      minY = Math.min(a[1], b[1]),
      maxY = Math.max(a[1], b[1]);
    const inside = (p: Point) =>
      p[0] >= minX && p[0] <= maxX && p[1] >= minY && p[1] <= maxY;
    const ids: string[] = [];
    for (const ann of frame.annotations.filter(
      (a) => !hiddenIds.has(a.annotation_id),
    )) {
      const pts = objectSamplePoints({ kind: "ann", data: ann });
      if (crossing ? pts.some(inside) : pts.every(inside))
        ids.push(ann.annotation_id);
    }
    for (const d of (frame.drawings || []).filter(
      (d) => !hiddenIds.has(d.id),
    )) {
      const pts = objectSamplePoints({ kind: "draw", data: d });
      if (crossing ? pts.some(inside) : pts.every(inside)) ids.push(d.id);
    }
    return ids;
  };
  const findObjectsInLasso = (poly: Point[]): string[] => {
    if (poly.length < 3) return [];
    const ids: string[] = [];
    for (const ann of frame.annotations.filter(
      (a) => !hiddenIds.has(a.annotation_id),
    )) {
      const pts = objectSamplePoints({ kind: "ann", data: ann });
      if (pts.some((p) => pointInPolygon(p, poly))) ids.push(ann.annotation_id);
    }
    for (const d of (frame.drawings || []).filter(
      (d) => !hiddenIds.has(d.id),
    )) {
      const pts = objectSamplePoints({ kind: "draw", data: d });
      if (pts.some((p) => pointInPolygon(p, poly))) ids.push(d.id);
    }
    return ids;
  };
  const distToSegment = (p: Point, a: Point, b: Point): number => {
    const dx = b[0] - a[0],
      dy = b[1] - a[1];
    const lenSq = dx * dx + dy * dy;
    if (lenSq === 0) return Math.hypot(p[0] - a[0], p[1] - a[1]);
    const t = Math.max(
      0,
      Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / lenSq),
    );
    return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
  };
  const findHitId = (pt: Point): string | null => {
    if (annotationsHidden) return null;
    const convert = gpuFrameReady ? canvasPoint : (p: Point) => p;
    const ptScreen = convert(pt);
    const screenThresh = gpuFrameReady ? 14 : toScreenPx(14);
    const segHit = (a: Point, b: Point) =>
      distToSegment(ptScreen, convert(a), convert(b)) < screenThresh;
    const hit = frame.annotations
      .filter((a) => !hiddenIds.has(a.annotation_id))
      .reverse()
      .find((a) =>
        a.kind === "rectangle"
          ? (pt[0] >= a.bounds[0] &&
              pt[0] < a.bounds[2] &&
              pt[1] >= a.bounds[1] &&
              pt[1] < a.bounds[3]) ||
            segHit([a.bounds[0], a.bounds[1]], [a.bounds[2] - 1, a.bounds[1]]) ||
            segHit([a.bounds[2] - 1, a.bounds[1]], [a.bounds[2] - 1, a.bounds[3] - 1]) ||
            segHit([a.bounds[2] - 1, a.bounds[3] - 1], [a.bounds[0], a.bounds[3] - 1]) ||
            segHit([a.bounds[0], a.bounds[3] - 1], [a.bounds[0], a.bounds[1]])
          : segHit(a.points[0], a.points[1]),
      );
    if (hit) return hit.annotation_id;
    const drawingHit = (frame.drawings || [])
      .filter((d) => !hiddenIds.has(d.id))
      .reverse()
      .find((d) => {
        if (d.kind === "ellipse") {
          const [x0, y0, x1, y1] = d.bounds;
          const cx = (x0 + x1) / 2;
          const cy = (y0 + y1) / 2;
          const rx = Math.max(3, (x1 - x0) / 2);
          const ry = Math.max(3, (y1 - y0) / 2);
          const norm = ((pt[0] - cx) / rx) ** 2 + ((pt[1] - cy) / ry) ** 2;
          return (
            norm <= 1.25 ||
            (pt[0] >= x0 - 4 && pt[0] <= x1 + 4 && pt[1] >= y0 - 4 && pt[1] <= y1 + 4)
          );
        }
        if (d.kind === "note" || d.kind === "probe" || d.kind === "stamp") {
          const anchor = convert(d.point);
          if (Math.hypot(anchor[0] - ptScreen[0], anchor[1] - ptScreen[1]) < screenThresh + 6)
            return true;
          const labelOffset = gpuFrameReady ? 1 : toScreenPx(1);
          return (
            ptScreen[0] >= anchor[0] - 8 * labelOffset &&
            ptScreen[0] <= anchor[0] + 115 * labelOffset &&
            Math.abs(ptScreen[1] - anchor[1]) <= 16 * labelOffset
          );
        }
        if (d.kind === "arrow" || d.kind === "ref_line") {
          return segHit(d.points[0], d.points[1]);
        }
        if (d.kind === "circle3") {
          const cScreen = convert(d.center);
          const edgeScreen = convert([d.center[0] + d.radiusPx, d.center[1]]);
          const rScreen = Math.max(1, Math.hypot(edgeScreen[0] - cScreen[0], edgeScreen[1] - cScreen[1]));
          const distFromCenter = Math.hypot(
            ptScreen[0] - cScreen[0],
            ptScreen[1] - cScreen[1],
          );
          return (
            Math.abs(distFromCenter - rScreen) < screenThresh ||
            distFromCenter < screenThresh ||
            d.points.some((p) => {
              const ps = convert(p);
              return Math.hypot(ps[0] - ptScreen[0], ps[1] - ptScreen[1]) < screenThresh;
            })
          );
        }
        if (d.kind === "bidirectional") {
          return (
            segHit(d.longAxis[0], d.longAxis[1]) ||
            segHit(d.shortAxis[0], d.shortAxis[1])
          );
        }
        if (
          d.kind === "polygon" ||
          d.kind === "freehand_roi" ||
          d.kind === "magic_wand"
        ) {
          if (d.points.length >= 3 && pointInPolygon(pt, d.points)) return true;
          for (let i = 0; i < d.points.length; i++) {
            if (segHit(d.points[i], d.points[(i + 1) % d.points.length]))
              return true;
          }
          return false;
        }
        if (d.kind === "angle") {
          return (
            segHit(d.points[0], d.points[1]) || segHit(d.points[1], d.points[2])
          );
        }
        if (d.kind === "cobb" || d.kind === "ctr") {
          return (
            segHit(d.points[0], d.points[1]) || segHit(d.points[2], d.points[3])
          );
        }
        for (let i = 1; i < d.points.length; i++) {
          if (segHit(d.points[i - 1], d.points[i])) return true;
        }
        return d.points.some((p) => {
          const ps = convert(p);
          return Math.hypot(ps[0] - ptScreen[0], ps[1] - ptScreen[1]) < screenThresh;
        });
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
    if (
      (event.target as HTMLElement)?.closest(
        ".inline-note-box,.viewport-context-menu",
      )
    )
      return;
    setContextMenu(null);
    onActive();
    if (event.button === 1) {
      const now = Date.now();
      if (now - lastMiddleClick.current < 350) {
        lastMiddleClick.current = 0;
        onResetView?.();
        event.preventDefault();
        return;
      }
      lastMiddleClick.current = now;
    }
    if (!active || !frameReady) return;
    const rightDragTool: Tool = mouseProfile === "pacs" ? "window" : "zoom";
    const middleDragTool: Tool =
      mouseProfile === "sectra_radiant" ? "window" : "pan";
    const effective =
      event.button === 2
        ? rightDragTool
        : event.button === 1
          ? middleDragTool
          : event.button === 0 && event.shiftKey
            ? "pan"
            : tool;
    const isViewNavTool =
      effective === "window" ||
      effective === "zoom" ||
      effective === "pan" ||
      effective === "rotate";
    if (annotationsHidden && !isViewTool(effective)) {
      event.preventDefault();
      return;
    }
    const strictPoint = original(event, "strict");
    const isSinglePointInsideOnlyTool =
      event.button === 0 &&
      [
        "eraser",
        "probe",
        "magic_wand",
        "stamp",
        "note",
        "polygon",
        "polyline",
        "angle",
        "cobb",
        "ctr",
        "circle3",
      ].includes(effective);
    const rawPoint =
      strictPoint ??
      (isSinglePointInsideOnlyTool
        ? null
        : original(event, effective === "select" ? "unbounded" : "clamp"));
    if (!rawPoint) {
      if (isViewNavTool || event.button === 2) {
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
          start: [0, 0],
          client: [event.clientX, event.clientY],
          view: structuredClone(view),
          revision: pane.viewRevision,
          ref: frameKey,
          button: event.button,
          tool: effective,
          startAngle,
          moved: false,
          rightClickHitId: null,
        };
        event.currentTarget.setPointerCapture(event.pointerId);
        event.preventDefault();
      } else if (effective === "select" && event.button === 0) {
        setMultiSelected([]);
        onSelect("");
      }
      return;
    }
    const point = rawPoint;
    if (effective === "eraser") {
      if (annotationsLocked) {
        onError("주석이 잠금 상태입니다. 잠금을 해제한 뒤 삭제하세요.");
        event.preventDefault();
        return;
      }
      const hitId = findHitId(point);
      if (hitId) current.current.onErase?.(hitId);
      gesture.current = {
        start: point,
        lastErasePt: point,
        client: [event.clientX, event.clientY],
        view: structuredClone(view),
        revision: pane.viewRevision,
        ref: frameKey,
        button: event.button,
        tool: "eraser",
        moved: false,
      };
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }
    if (effective === "stamp") {
      const nextText = nextStampLabel(frame.drawings || [], stampMode);
      const newId = id();
      current.current.onDrawing?.({
        id: newId,
        kind: "stamp",
        point,
        text: nextText,
        sequenceKind: stampMode,
        color: drawColor,
        label: `${stampMode === "spine" ? "척추" : "병변"} ${nextText}`,
      });
      onSelect(newId);
      event.preventDefault();
      return;
    }
    if (effective === "circle3") {
      if (circle3Draft.length < 2) {
        setCircle3Draft([...circle3Draft, point]);
        setCircle3Hover(point);
      } else {
        const [p1, p2] = circle3Draft;
        const [colMm, rowMm] = getVerifiedSpacing();
        const fit = computeCircumcircle(p1, p2, point, colMm, rowMm);
        if (fit) {
          const newId = id();
          const label =
            fit.radiusMm !== null
              ? `3점 원 R=${fit.radiusMm} mm (D=${Math.round(fit.radiusMm * 20) / 10} mm)`
              : `3점 원 R=${fit.radiusPx} px`;
          current.current.onDrawing?.({
            id: newId,
            kind: "circle3",
            points: [p1, p2, point],
            center: fit.center,
            radiusPx: fit.radiusPx,
            radiusMm: fit.radiusMm,
            color: drawColor,
            label,
          });
          onSelect(newId);
        } else {
          onError("세 점이 일직선상에 있어 원을 계산할 수 없습니다.");
        }
        setCircle3Draft([]);
        setCircle3Hover(null);
      }
      event.preventDefault();
      return;
    }
    if (effective === "magic_wand") {
      const img = getImageScalars();
      if (!img) {
        onError(
          "매직완드는 WebGL 원본 영상이 준비된 상태에서 사용할 수 있습니다.",
        );
        event.preventDefault();
        return;
      }
      const [colMm, rowMm] = getVerifiedSpacing();
      const res = computeRegionGrowRoi(
        img.scalars,
        img.width,
        img.height,
        point,
        magicWandTolerance,
        colMm,
        rowMm,
      );
      if (!res) {
        onError("시드 지점에서 유효한 유사 영역을 찾지 못했습니다.");
      } else {
        const newId = id();
        const areaText =
          res.areaMm2 !== null ? `${res.areaMm2} mm²` : `${res.areaPx} px²`;
        current.current.onDrawing?.({
          id: newId,
          kind: "magic_wand",
          seed: point,
          tolerance: magicWandTolerance,
          points: res.points,
          areaPx: res.areaPx,
          areaMm2: res.areaMm2,
          stats: res.stats,
          color: drawColor,
          label: `매직완드 ROI ${areaText} (±${magicWandTolerance})`,
        });
        onSelect(newId);
      }
      event.preventDefault();
      return;
    }
    if (effective === "seg_brush") {
      const img = getImageScalars();
      const existing = segMasks?.[pane.frame];
      const nextMask = existing
        ? new Uint8Array(existing)
        : new Uint8Array(frame.ref.width * frame.ref.height);
      const changed = paintSegmentationBrush(
        nextMask,
        frame.ref.width,
        frame.ref.height,
        point,
        segBrushRadius,
        segBrushErase,
        img?.scalars ?? null,
        segThresholdRange,
      );
      if (changed > 0) onSegMaskPaint?.(pane.frame, nextMask);
      gesture.current = {
        start: point,
        client: [event.clientX, event.clientY],
        view: structuredClone(view),
        revision: pane.viewRevision,
        ref: frameKey,
        button: event.button,
        tool: "seg_brush",
        moved: true,
      };
      event.currentTarget.setPointerCapture(event.pointerId);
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
        ref: frameKey,
        button: event.button,
        tool: "loupe",
      };
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }
    if (effective === "note") {
      setCalloutEditor({
        kind: "note",
        point,
        screen: clampPopoverScreen(event.clientX + 8, event.clientY + 8),
        text: "",
        meaning: "",
        color: drawColor,
      });
      event.preventDefault();
      return;
    }
    if (effective === "probe") {
      const val = samplePixelValue(point);
      const unit =
        (pane.source.modality || "").toUpperCase() === "CT" ? "HU" : "Val";
      const label =
        val !== null
          ? `${val} ${unit} (${point[0]}, ${point[1]})`
          : `(${point[0]}, ${point[1]})`;
      const newId = id();
      current.current.onDrawing?.({
        id: newId,
        kind: "probe",
        point,
        value: val,
        unit,
        color: drawColor,
        label,
      });
      onSelect(newId);
      event.preventDefault();
      return;
    }
    if (effective === "polygon" || effective === "polyline") {
      const isCloseToFirst = (() => {
        if (effective !== "polygon" || polyDraft.length < 3) return false;
        if (status === "ready" && !processed) {
          const a = canvasPoint(point);
          const b = canvasPoint(polyDraft[0]);
          return Math.hypot(a[0] - b[0], a[1] - b[1]) < 10;
        }
        const imgThresh = Math.max(
          1.5,
          Math.min(10, Math.min(frame.ref.width, frame.ref.height) * 0.025),
        );
        return (
          Math.hypot(point[0] - polyDraft[0][0], point[1] - polyDraft[0][1]) <
          imgThresh
        );
      })();
      if (isCloseToFirst) {
        finishPolyDraft(polyDraft, "polygon");
      } else {
        setPolyDraft((old) => [...old, point]);
        setPolyHover(point);
      }
      event.preventDefault();
      return;
    }
    if (
      effective === "select" &&
      event.button === 0 &&
      !event.altKey &&
      multiSelected.length < 2 &&
      !annotationsHidden &&
      !annotationsLocked
    ) {
      const convert = gpuFrameReady ? canvasPoint : (p: Point) => p;
      const click = convert(point);
      const findNearestHandle = (ctrlPts: Point[]) => {
        let idx = -1;
        let nearest = toScreenPx(11);
        ctrlPts.forEach((cp, index) => {
          const location = convert(cp);
          const distance = Math.hypot(
            location[0] - click[0],
            location[1] - click[1],
          );
          if (distance < nearest) {
            nearest = distance;
            idx = index;
          }
        });
        return idx;
      };
      if (pane.selected && !hiddenIds.has(pane.selected)) {
        const curSelectedDrawing = (frame.drawings || []).find(
          (d) => d.id === pane.selected,
        );
        if (curSelectedDrawing) {
          const hitHandleIdx = findNearestHandle(
            drawingControlPoints(curSelectedDrawing),
          );
          if (hitHandleIdx >= 0) {
            setSelectedControl({
              id: curSelectedDrawing.id,
              indices: [hitHandleIdx],
            });
            setMultiSelected([]);
            if (event.ctrlKey) {
              deleteControlPoint(curSelectedDrawing, [hitHandleIdx]);
              event.preventDefault();
              return;
            }
            gesture.current = {
              start: point,
              client: [event.clientX, event.clientY],
              view: structuredClone(view),
              revision: pane.viewRevision,
              ref: frameKey,
              button: event.button,
              tool: "select",
              moved: false,
              dragHandle: {
                drawing: curSelectedDrawing,
                handleIndex: hitHandleIdx,
              },
            };
            setHandlePreview(curSelectedDrawing);
            event.currentTarget.setPointerCapture(event.pointerId);
            event.preventDefault();
            return;
          }
          if (
            event.ctrlKey &&
            (curSelectedDrawing.kind === "polygon" ||
              curSelectedDrawing.kind === "polyline")
          ) {
            const points = curSelectedDrawing.points;
            const count =
              curSelectedDrawing.kind === "polygon"
                ? points.length
                : points.length - 1;
            let segment = -1;
            let ratio = 0;
            let distance = toScreenPx(11);
            for (let i = 0; i < count; i++) {
              const a = convert(points[i]),
                b = convert(points[(i + 1) % points.length]);
              const dx = b[0] - a[0],
                dy = b[1] - a[1];
              const lengthSquared = dx * dx + dy * dy;
              if (!lengthSquared) continue;
              const t = Math.max(
                0,
                Math.min(
                  1,
                  ((click[0] - a[0]) * dx + (click[1] - a[1]) * dy) /
                    lengthSquared,
                ),
              );
              const gap = Math.hypot(
                click[0] - a[0] - t * dx,
                click[1] - a[1] - t * dy,
              );
              if (gap < distance && t > 0 && t < 1) {
                distance = gap;
                ratio = t;
                segment = i;
              }
            }
            if (segment >= 0) {
              const a = points[segment],
                b = points[(segment + 1) % points.length];
              const next = [...points];
              next.splice(segment + 1, 0, [
                a[0] + ratio * (b[0] - a[0]),
                a[1] + ratio * (b[1] - a[1]),
              ]);
              current.current.onUpdateDrawing?.(
                updateContourPoints(curSelectedDrawing, next),
              );
              setSelectedControl(null);
              event.preventDefault();
              return;
            }
          }
        }
        const curSelectedAnnotation = frame.annotations.find(
          (a) => a.annotation_id === pane.selected,
        );
        if (curSelectedAnnotation && !event.ctrlKey) {
          const hitAnnHandleIdx = findNearestHandle(
            annotationControlPoints(curSelectedAnnotation),
          );
          if (hitAnnHandleIdx >= 0) {
            setSelectedControl({
              id: curSelectedAnnotation.annotation_id,
              indices: [hitAnnHandleIdx],
            });
            setMultiSelected([]);
            gesture.current = {
              start: point,
              client: [event.clientX, event.clientY],
              view: structuredClone(view),
              revision: pane.viewRevision,
              ref: frameKey,
              button: event.button,
              tool: "select",
              moved: false,
              dragAnnotationHandle: {
                annotation: curSelectedAnnotation,
                handleIndex: hitAnnHandleIdx,
              },
            };
            setAnnotationPreview(curSelectedAnnotation);
            event.currentTarget.setPointerCapture(event.pointerId);
            event.preventDefault();
            return;
          }
        }
      }
      if (!pointSelectionMode && !event.ctrlKey && !event.altKey) {
        const hitOnDown = findHitId(point);
        if (hitOnDown) {
          const hitDrawing = (frame.drawings || []).find(
            (d) => d.id === hitOnDown,
          );
          if (hitDrawing) {
            const handleIdx = findNearestHandle(drawingControlPoints(hitDrawing));
            if (handleIdx >= 0) {
              onSelect(hitDrawing.id);
              setSelectedControl({ id: hitDrawing.id, indices: [handleIdx] });
              setMultiSelected([]);
              gesture.current = {
                start: point,
                client: [event.clientX, event.clientY],
                view: structuredClone(view),
                revision: pane.viewRevision,
                ref: frameKey,
                button: event.button,
                tool: "select",
                moved: false,
                dragHandle: { drawing: hitDrawing, handleIndex: handleIdx },
              };
              setHandlePreview(hitDrawing);
              event.currentTarget.setPointerCapture(event.pointerId);
              event.preventDefault();
              return;
            }
            gesture.current = {
              start: point,
              client: [event.clientX, event.clientY],
              view: structuredClone(view),
              revision: pane.viewRevision,
              ref: frameKey,
              button: event.button,
              tool: "select",
              moved: false,
              dragMove: {
                hitId: hitDrawing.id,
                kind: "drawing",
                drawing: hitDrawing,
              },
            };
            event.currentTarget.setPointerCapture(event.pointerId);
            event.preventDefault();
            return;
          }
          const hitAnnotation = frame.annotations.find(
            (a) => a.annotation_id === hitOnDown,
          );
          if (hitAnnotation) {
            const handleIdx = findNearestHandle(
              annotationControlPoints(hitAnnotation),
            );
            if (handleIdx >= 0) {
              onSelect(hitAnnotation.annotation_id);
              setSelectedControl({
                id: hitAnnotation.annotation_id,
                indices: [handleIdx],
              });
              setMultiSelected([]);
              gesture.current = {
                start: point,
                client: [event.clientX, event.clientY],
                view: structuredClone(view),
                revision: pane.viewRevision,
                ref: frameKey,
                button: event.button,
                tool: "select",
                moved: false,
                dragAnnotationHandle: {
                  annotation: hitAnnotation,
                  handleIndex: handleIdx,
                },
              };
              setAnnotationPreview(hitAnnotation);
              event.currentTarget.setPointerCapture(event.pointerId);
              event.preventDefault();
              return;
            }
            gesture.current = {
              start: point,
              client: [event.clientX, event.clientY],
              view: structuredClone(view),
              revision: pane.viewRevision,
              ref: frameKey,
              button: event.button,
              tool: "select",
              moved: false,
              dragMove: {
                hitId: hitAnnotation.annotation_id,
                kind: "annotation",
                annotation: hitAnnotation,
              },
            };
            event.currentTarget.setPointerCapture(event.pointerId);
            event.preventDefault();
            return;
          }
        }
      }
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
    setSelectedControl(null);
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
    const activeSelectMode =
      effective === "select"
        ? event.altKey
          ? "lasso"
          : selectShape
        : undefined;
    gesture.current = {
      start: point,
      client: [event.clientX, event.clientY],
      view: structuredClone(view),
      revision: pane.viewRevision,
      ref: frameKey,
      button: event.button,
      tool: effective,
      startAngle,
      penPoints:
        effective === "pen" || effective === "freehand_roi"
          ? [point]
          : undefined,
      moved: false,
      rightClickHitId: event.button === 2 ? findHitId(point) : null,
      selectMode: activeSelectMode,
      lassoPoints: activeSelectMode === "lasso" ? [point] : undefined,
    };
    if (effective === "pen") setPenDraft([point]);
    if (effective === "freehand_roi") setFreehandDraft([point]);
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
      if (
        active &&
        frameReady &&
        !gesture.current &&
        (tool === "select" || tool === "eraser")
      ) {
        setHoveredObjectId(findHitId(hoverPt));
      } else if (hoveredObjectId) {
        setHoveredObjectId(null);
      }
    } else {
      setProbe(null);
      if (hoveredObjectId) setHoveredObjectId(null);
    }
    if (tool === "angle" && angleDraft.length > 0) {
      if (hoverPt) setAngleHover(hoverPt);
      return;
    }
    if ((tool === "cobb" || tool === "ctr") && quadDraft.length > 0) {
      if (hoverPt) setQuadHover(hoverPt);
      return;
    }
    if (tool === "circle3" && circle3Draft.length > 0) {
      if (hoverPt) setCircle3Hover(hoverPt);
      return;
    }
    if ((tool === "polygon" || tool === "polyline") && polyDraft.length > 0) {
      if (hoverPt) setPolyHover(hoverPt);
      return;
    }
    const g = gesture.current;
    if (!g) return;
    if (g.tool === "seg_brush") {
      const pt = original(event);
      if (pt) {
        const img = getImageScalars();
        const existing = segMasks?.[pane.frame];
        const nextMask = existing
          ? new Uint8Array(existing)
          : new Uint8Array(frame.ref.width * frame.ref.height);
        const changed = paintSegmentationBrush(
          nextMask,
          frame.ref.width,
          frame.ref.height,
          pt,
          segBrushRadius,
          segBrushErase,
          img?.scalars ?? null,
          segThresholdRange,
        );
        if (changed > 0) onSegMaskPaint?.(pane.frame, nextMask);
      }
      return;
    }
    if (g.tool === "eraser") {
      const pt = original(event, "clamp");
      if (pt && !annotationsLocked) {
        const from = g.lastErasePt ?? g.start;
        const steps = 4;
        const erasedInStep = new Set<string>();
        for (let s = 1; s <= steps; s++) {
          const sample: Point = [
            Math.round(from[0] + ((pt[0] - from[0]) * s) / steps),
            Math.round(from[1] + ((pt[1] - from[1]) * s) / steps),
          ];
          const hitId = findHitId(sample);
          if (hitId && !erasedInStep.has(hitId)) {
            erasedInStep.add(hitId);
            current.current.onErase?.(hitId);
          }
        }
        g.lastErasePt = pt;
      }
      return;
    }
    if (g.dragHandle) {
      if (
        !g.moved &&
        Math.hypot(event.clientX - g.client[0], event.clientY - g.client[1]) < 3
      )
        return;
      g.moved = true;
      const pt = original(event, "clamp");
      if (pt) {
        setHandlePreview(
          applyHandleMove(g.dragHandle.drawing, g.dragHandle.handleIndex, pt),
        );
      }
      return;
    }
    if (g.dragAnnotationHandle) {
      if (
        !g.moved &&
        Math.hypot(event.clientX - g.client[0], event.clientY - g.client[1]) < 3
      )
        return;
      g.moved = true;
      const pt = original(event, "clamp");
      if (pt) {
        setAnnotationPreview(
          applyAnnotationHandleMove(
            g.dragAnnotationHandle.annotation,
            g.dragAnnotationHandle.handleIndex,
            pt,
          ),
        );
      }
      return;
    }
    if (g.dragMove) {
      if (
        !g.moved &&
        Math.hypot(event.clientX - g.client[0], event.clientY - g.client[1]) < 4
      )
        return;
      if (!g.moved) {
        g.moved = true;
        setMultiSelected([]);
        setSelectedControl(null);
        onSelect(g.dragMove.hitId);
      }
      const pt = original(event, "unbounded");
      if (pt) {
        const dx = pt[0] - g.start[0];
        const dy = pt[1] - g.start[1];
        if (g.dragMove.kind === "drawing") {
          setHandlePreview(translateDrawing(g.dragMove.drawing, dx, dy, false));
        } else {
          setAnnotationPreview(translateAnnotation(g.dragMove.annotation, dx, dy));
        }
      }
      return;
    }
    if (g.tool === "loupe") {
      updateLoupe(event.clientX, event.clientY);
      return;
    }
    const x = event.clientX - g.client[0],
      y = event.clientY - g.client[1];
    if (!g.moved && Math.hypot(x, y) >= 5) g.moved = true;
    if (g.button === 2 && !g.moved) return;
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
    else if (g.tool === "pen" || g.tool === "freehand_roi") {
      const point = original(event, "clamp");
      if (point && g.penPoints) {
        const last = g.penPoints[g.penPoints.length - 1];
        if (Math.hypot(point[0] - last[0], point[1] - last[1]) >= 2) {
          g.penPoints.push(point);
          if (g.tool === "pen") setPenDraft([...g.penPoints]);
          else setFreehandDraft([...g.penPoints]);
        }
      }
    } else if (g.tool === "select") {
      if (g.moved) {
        const point = original(event, "unbounded");
        if (point) {
          if (g.selectMode === "lasso" && g.lassoPoints) {
            const last = g.lassoPoints[g.lassoPoints.length - 1];
            if (Math.hypot(point[0] - last[0], point[1] - last[1]) >= 2) {
              g.lassoPoints.push(point);
              setLassoDraft([...g.lassoPoints]);
            }
          } else {
            setBoxDraft({ a: g.start, b: point });
          }
        }
      }
    } else {
      const point = original(event, "clamp");
      if (point) setDraw({ a: g.start, b: point });
    }
  }
  function pointerUp(event: React.PointerEvent) {
    const g = gesture.current;
    gesture.current = null;
    setDraw(null);
    setPenDraft(null);
    setFreehandDraft(null);
    setBoxDraft(null);
    setLassoDraft(null);
    setLoupePos(null);
    if (!g) return;
    if (g.dragHandle) {
      setHandlePreview(null);
      if (
        !g.moved ||
        annotationsLocked ||
        g.revision !== pane.viewRevision ||
        g.ref !== frameKey
      )
        return;
      const pt = original(event, "clamp");
      const updated = pt
        ? applyHandleMove(g.dragHandle.drawing, g.dragHandle.handleIndex, pt)
        : handlePreview;
      if (updated) current.current.onUpdateDrawing?.(updated);
      return;
    }
    if (g.dragAnnotationHandle) {
      const previewSnap = annotationPreview;
      setAnnotationPreview(null);
      if (
        !g.moved ||
        annotationsLocked ||
        g.revision !== pane.viewRevision ||
        g.ref !== frameKey
      )
        return;
      const pt = original(event, "clamp");
      const updated = pt
        ? applyAnnotationHandleMove(
            g.dragAnnotationHandle.annotation,
            g.dragAnnotationHandle.handleIndex,
            pt,
          )
        : previewSnap;
      if (updated) {
        current.current.onUpdateAnnotation?.(
          updated.annotation_id,
          annotationToGeometry(updated),
        );
      }
      return;
    }
    if (g.dragMove) {
      const drawingSnap = handlePreview;
      const annSnap = annotationPreview;
      setHandlePreview(null);
      setAnnotationPreview(null);
      if (!g.moved) {
        setMultiSelected([]);
        setSelectedControl(null);
        onSelect(g.dragMove.hitId);
        return;
      }
      if (
        annotationsLocked ||
        g.revision !== pane.viewRevision ||
        g.ref !== frameKey
      )
        return;
      const pt = original(event, "unbounded");
      if (g.dragMove.kind === "drawing") {
        const updated = pt
          ? translateDrawing(
              g.dragMove.drawing,
              pt[0] - g.start[0],
              pt[1] - g.start[1],
              true,
            )
          : drawingSnap;
        if (updated) current.current.onUpdateDrawing?.(updated);
      } else {
        const updated = pt
          ? translateAnnotation(
              g.dragMove.annotation,
              pt[0] - g.start[0],
              pt[1] - g.start[1],
            )
          : annSnap;
        if (updated) {
          current.current.onUpdateAnnotation?.(
            updated.annotation_id,
            annotationToGeometry(updated),
          );
        }
      }
      return;
    }
    if (g.tool === "eraser") return;
    if (g.button === 2 && !g.moved) {
      if (
        polyDraft.length > 0 ||
        angleDraft.length > 0 ||
        quadDraft.length > 0 ||
        circle3Draft.length > 0 ||
        calibrateDraft !== null
      ) {
        setPolyDraft([]);
        setPolyHover(null);
        setAngleDraft([]);
        setAngleHover(null);
        setQuadDraft([]);
        setQuadHover(null);
        setCircle3Draft([]);
        setCircle3Hover(null);
        setCalibrateDraft(null);
        return;
      }
      const vw = typeof window !== "undefined" ? window.innerWidth : 1024;
      const vh = typeof window !== "undefined" ? window.innerHeight : 768;
      const menuW = 252;
      const maxH = Math.max(180, vh - 16);
      const preferredH = Math.min(540, maxH);
      const clampedX = Math.max(
        8,
        Math.min(event.clientX, Math.max(8, vw - menuW - 8)),
      );
      const clampedY = Math.max(
        8,
        Math.min(event.clientY, Math.max(8, vh - preferredH - 8)),
      );
      if (g.rightClickHitId) onSelect(g.rightClickHitId);
      setContextMenu({
        x: clampedX,
        y: clampedY,
        hitId: g.rightClickHitId ?? null,
      });
      return;
    }
    if (
      ["pan", "zoom", "window", "rotate", "loupe", "seg_brush"].includes(g.tool)
    )
      return;
    const now = current.current.pane;
    if (
      g.revision !== now.viewRevision ||
      g.ref !== refKey(now.frames[now.frame].ref)
    )
      return;
    const point = original(event, g.tool === "select" ? "unbounded" : "clamp");
    if (!point) return;
    if (["line", "rectangle", "profile"].includes(g.tool)) {
      try {
        if (g.tool === "line" || g.tool === "rectangle") {
          const dx = point[0] - g.start[0];
          const dy = point[1] - g.start[1];
          const [colMm, rowMm] = getVerifiedSpacing();
          let optLabel = "";
          if (g.tool === "line") {
            const livePx = Math.hypot(dx, dy);
            const liveMm =
              colMm !== null && rowMm !== null
                ? Math.hypot(dx * colMm, dy * rowMm)
                : null;
            optLabel =
              liveMm !== null
                ? `${liveMm.toFixed(1)} mm`
                : `${livePx.toFixed(1)} px`;
          } else {
            const liveW = Math.abs(dx);
            const liveH = Math.abs(dy);
            optLabel =
              colMm !== null && rowMm !== null
                ? `${(liveW * colMm * liveH * rowMm).toFixed(1)} mm²`
                : `${Math.round(liveW * liveH)} px²`;
          }
          setPendingMeasure({
            kind: g.tool,
            points: [g.start, point],
            bounds: [
              Math.min(g.start[0], point[0]),
              Math.min(g.start[1], point[1]),
              Math.max(g.start[0], point[0]) + 1,
              Math.max(g.start[1], point[1]) + 1,
            ],
            label: optLabel,
            timestamp: Date.now(),
          });
        }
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
    } else if (g.tool === "box_zoom") {
      const box = wrapper.current?.getBoundingClientRect();
      if (box) {
        const nextView = computeBoxZoomView(
          g.start,
          point,
          frame.ref.width,
          frame.ref.height,
          box.width,
          box.height,
        );
        if (nextView)
          onView({ ...view, zoom: nextView.zoom, pan: nextView.pan });
      }
    } else if (g.tool === "auto_wl") {
      const img = getImageScalars();
      if (!img) {
        onError("영역 자동 W/L은 WebGL 원본 영상에서 사용할 수 있습니다.");
      } else {
        const x0 = Math.min(g.start[0], point[0]);
        const y0 = Math.min(g.start[1], point[1]);
        const x1 = Math.max(g.start[0], point[0]) + 1;
        const y1 = Math.max(g.start[1], point[1]) + 1;
        const wl = computeAutoWindowLevel(img.scalars, img.width, img.height, [
          x0,
          y0,
          x1,
          y1,
        ]);
        if (wl) onView({ ...view, center: wl.center, width: wl.width });
      }
    } else if (g.tool === "shutter") {
      const x0 = Math.min(g.start[0], point[0]);
      const y0 = Math.min(g.start[1], point[1]);
      const x1 = Math.max(g.start[0], point[0]) + 1;
      const y1 = Math.max(g.start[1], point[1]) + 1;
      if (x1 - x0 >= 10 && y1 - y0 >= 10) {
        onView({ ...view, shutter: [x0, y0, x1, y1] });
      }
    } else if (g.tool === "ref_line") {
      const dx = Math.abs(point[0] - g.start[0]);
      const dy = Math.abs(point[1] - g.start[1]);
      if (Math.max(dx, dy) >= 4) {
        const orientation: "horizontal" | "vertical" =
          dx >= dy ? "horizontal" : "vertical";
        const snappedEnd: Point =
          orientation === "horizontal"
            ? [point[0], g.start[1]]
            : [g.start[0], point[1]];
        const [colMm, rowMm] = getVerifiedSpacing();
        const seg = computeSegmentLength(g.start, snappedEnd, colMm, rowMm);
        const label =
          seg.mm !== null
            ? `${orientation === "horizontal" ? "수평" : "수직"} 기준선 ${seg.mm} mm`
            : `${orientation === "horizontal" ? "수평" : "수직"} 기준선 ${seg.px} px`;
        const newId = id();
        current.current.onDrawing?.({
          id: newId,
          kind: "ref_line",
          orientation,
          points: [g.start, snappedEnd],
          deltaPx: seg.px,
          deltaMm: seg.mm,
          color: drawColor,
          label,
        });
        onSelect(newId);
      }
    } else if (g.tool === "calibrate") {
      const pxLen = Math.hypot(point[0] - g.start[0], point[1] - g.start[1]);
      if (pxLen >= 5) {
        const box = wrapper.current?.getBoundingClientRect();
        const sx = box ? event.clientX - box.left : 24;
        const sy = box ? event.clientY - box.top : 24;
        setCalibrateDraft({
          a: g.start,
          b: point,
          pxLen: Math.round(pxLen * 10) / 10,
          screen: clampPopoverScreen(sx + 8, sy + 8),
          mmText: "100",
        });
      }
    } else if (g.tool === "pen" && g.penPoints && g.penPoints.length >= 2) {
      current.current.onDrawing?.({
        id: id(),
        kind: "pen",
        points: g.penPoints,
        color: drawColor,
        label: "펜 그리기",
      });
    } else if (
      g.tool === "freehand_roi" &&
      g.penPoints &&
      g.penPoints.length >= 3
    ) {
      const pts = g.penPoints;
      const [colMm, rowMm] = getVerifiedSpacing();
      const metrics = computePolygonMetrics(pts, colMm, rowMm);
      const xs = pts.map((p) => p[0]);
      const ys = pts.map((p) => p[1]);
      const bounds: [number, number, number, number] = [
        Math.min(...xs),
        Math.min(...ys),
        Math.max(...xs),
        Math.max(...ys),
      ];
      const stats = sampleRoiStats(bounds, (x, y) =>
        pointInPolygon([x, y], pts),
      );
      const areaText =
        metrics.areaMm2 !== null
          ? `${metrics.areaMm2} mm²`
          : `${metrics.areaPx} px²`;
      const newId = id();
      current.current.onDrawing?.({
        id: newId,
        kind: "freehand_roi",
        points: pts,
        ...metrics,
        stats,
        color: drawColor,
        label: `자유 ROI ${areaText}`,
      });
      onSelect(newId);
    } else if (g.tool === "bidirectional") {
      if (Math.hypot(point[0] - g.start[0], point[1] - g.start[1]) >= 4) {
        const [colMm, rowMm] = getVerifiedSpacing();
        const longAxis: [Point, Point] = [g.start, point];
        const shortAxis = computePerpendicularShortAxis(g.start, point, 0.25);
        const longLen = computeSegmentLength(
          longAxis[0],
          longAxis[1],
          colMm,
          rowMm,
        );
        const shortLen = computeSegmentLength(
          shortAxis[0],
          shortAxis[1],
          colMm,
          rowMm,
        );
        const label =
          longLen.mm !== null && shortLen.mm !== null
            ? `RECIST ${longLen.mm} × ${shortLen.mm} mm`
            : `RECIST ${longLen.px} × ${shortLen.px} px`;
        const newId = id();
        current.current.onDrawing?.({
          id: newId,
          kind: "bidirectional",
          longAxis,
          shortAxis,
          longPx: longLen.px,
          shortPx: shortLen.px,
          longMm: longLen.mm,
          shortMm: shortLen.mm,
          color: drawColor,
          label,
        });
        onSelect(newId);
      }
    } else if (g.tool === "arrow") {
      if (Math.hypot(point[0] - g.start[0], point[1] - g.start[1]) >= 4) {
        setCalloutEditor({
          kind: "arrow",
          points: [g.start, point],
          screen: clampPopoverScreen(event.clientX + 8, event.clientY + 8),
          text: "",
          meaning: "",
          color: drawColor,
        });
      }
    } else if (g.tool === "ellipse") {
      const x0 = Math.min(g.start[0], point[0]);
      const y0 = Math.min(g.start[1], point[1]);
      const x1 = Math.max(g.start[0], point[0]) + 1;
      const y1 = Math.max(g.start[1], point[1]) + 1;
      if (x1 - x0 >= 2 && y1 - y0 >= 2) {
        const bounds: [number, number, number, number] = [x0, y0, x1, y1];
        const [colMm, rowMm] = getVerifiedSpacing();
        const metrics = computeEllipseMetrics(bounds, colMm, rowMm);
        const cx = (x0 + x1) / 2;
        const cy = (y0 + y1) / 2;
        const rx = Math.max(0.5, (x1 - x0) / 2);
        const ry = Math.max(0.5, (y1 - y0) / 2);
        const stats = sampleRoiStats(
          bounds,
          (x, y) =>
            ((x - cx) * (x - cx)) / (rx * rx) +
              ((y - cy) * (y - cy)) / (ry * ry) <=
            1,
        );
        const areaText =
          metrics.areaMm2 !== null
            ? `${metrics.areaMm2} mm²`
            : `${metrics.areaPx} px²`;
        const newId = id();
        current.current.onDrawing?.({
          id: newId,
          kind: "ellipse",
          bounds,
          ...metrics,
          stats,
          color: drawColor,
          label: `타원 ROI ${areaText}`,
        });
        onSelect(newId);
      }
    } else if (g.tool === "select") {
      if (
        g.selectMode === "lasso" &&
        g.moved &&
        (g.lassoPoints?.length ?? 0) < 3
      )
        return;
      if (pointSelectionMode && pane.selected) {
        const drawing = frame.drawings?.find((d) => d.id === pane.selected);
        if (drawing) {
          const pts = drawingControlPoints(drawing);
          const indices = pts
            .map((p, i) => ({ p, i }))
            .filter(({ p }) =>
              g.selectMode === "lasso" &&
              g.lassoPoints &&
              g.lassoPoints.length >= 3
                ? pointInPolygon(p, g.lassoPoints)
                : p[0] >= Math.min(g.start[0], point[0]) &&
                  p[0] <= Math.max(g.start[0], point[0]) &&
                  p[1] >= Math.min(g.start[1], point[1]) &&
                  p[1] <= Math.max(g.start[1], point[1]),
            )
            .map(({ i }) => i);
          setSelectedControl(
            indices.length ? { id: drawing.id, indices } : null,
          );
        }
        return;
      }
      if (g.moved) {
        const hits = annotationsHidden
          ? []
          : g.selectMode === "lasso" && g.lassoPoints
            ? findObjectsInLasso(g.lassoPoints)
            : findObjectsInBox(g.start, point, point[0] < g.start[0]);
        if (hits.length > 1) {
          setMultiSelected(hits);
          onSelect(hits[0]);
        } else if (hits.length === 1) {
          setMultiSelected([]);
          onSelect(hits[0]);
        } else {
          setMultiSelected([]);
          onSelect("");
        }
      } else {
        setMultiSelected([]);
        const hitId = findHitId(g.start);
        onSelect(hitId || "");
      }
    }
  }
  const toScreenPx = (px: number) => {
    if (status === "ready" && !processed) return px;
    const currentScale = Math.max(0.0001, fallbackScale * Math.abs(view.zoom));
    return px / currentScale;
  };
  const previewIds =
    !pointSelectionMode && boxDraft
      ? findObjectsInBox(boxDraft.a, boxDraft.b, boxDraft.b[0] < boxDraft.a[0])
      : !pointSelectionMode && lassoDraft
        ? findObjectsInLasso(lassoDraft)
        : null;
  const selectionPreview = previewIds && new Set(previewIds);
  const selectionState = (id: string) => {
    if (selectionPreview)
      return selectionPreview.has(id) ? "preview" : undefined;
    if (id === pane.selected || multiSelected.includes(id)) return "selected";
    return tool === "select" && id === hoveredObjectId ? "hover" : undefined;
  };
  const renderVertices = (
    points: Point[],
    state: "draft" | "hover" | "selected",
    startMarker = false,
    selectedIndices: number[] = [],
  ) => {
    const convert = gpuFrameReady ? canvasPoint : (p: Point) => p;
    return (
      <g data-vertex-state={state} aria-hidden="true" pointerEvents="none">
        {points.map((point, index) => {
          const [x, y] = convert(point);
          const first = startMarker && index === 0;
          return (
            <circle
              key={index}
              cx={x}
              cy={y}
              data-control-selected={
                selectedIndices.includes(index) ? "true" : undefined
              }
              r={toScreenPx(first ? 6 : state === "selected" ? 5 : 3.5)}
              fill={
                selectedIndices.includes(index)
                  ? "#fbbf24"
                  : first
                    ? "var(--cyan)"
                    : "white"
              }
              stroke="#0b1220"
              strokeWidth={toScreenPx(2)}
            />
          );
        })}
      </g>
    );
  };
  const renderAnnotation = (
    rawAnnotation:
      | Annotation
      | {
          kind: "line" | "rectangle";
          points?: [Point, Point] | Point[];
          bounds?: number[];
        },
    key: string,
  ) => {
    const isLivePreview =
      "annotation_id" in rawAnnotation &&
      annotationPreview !== null &&
      annotationPreview.annotation_id === rawAnnotation.annotation_id;
    const annotation = isLivePreview ? annotationPreview! : rawAnnotation;
    const selected =
      "annotation_id" in annotation && selectionState(annotation.annotation_id);
    const color = selected === "selected" ? "var(--cyan)" : "#f59e0b";
    const vertices =
      key === "draft"
        ? "draft"
        : tool === "select" &&
            multiSelected.length < 2 &&
            (selected === "hover" || selected === "selected")
          ? selected
          : null;
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    const [colMm, rowMm] = getVerifiedSpacing();
    const savedLabel =
      !isLivePreview &&
      "measurement" in annotation &&
      annotation.measurement
        ? annotation.measurement.physical_value !== null &&
          annotation.measurement.physical_unit
          ? `${annotation.measurement.physical_value.toFixed(1)} ${annotation.measurement.physical_unit}`
          : manualSpacingMm && manualSpacingMm > 0
            ? annotation.kind === "line"
              ? `${(annotation.measurement.pixel_value * manualSpacingMm).toFixed(1)} mm (수동)`
              : `${(annotation.measurement.pixel_value * manualSpacingMm * manualSpacingMm).toFixed(1)} mm² (수동)`
            : `${annotation.measurement.pixel_value.toFixed(1)} ${annotation.measurement.pixel_unit}`
        : null;
    const strokeW = toScreenPx(2);
    const textStrokeW = toScreenPx(3);
    const fontSize = toScreenPx(12);
    if (annotation.kind === "line") {
      const points = annotation.points!;
      const pts = points.map(convert);
      const rawA = annotation.points![0];
      const rawB = annotation.points![1];
      const dx = rawB[0] - rawA[0];
      const dy = rawB[1] - rawA[1];
      const livePx = Math.hypot(dx, dy);
      const liveMm =
        colMm !== null && rowMm !== null
          ? Math.hypot(dx * colMm, dy * rowMm)
          : null;
      const lineLabel =
        savedLabel ??
        (liveMm !== null
          ? `${liveMm.toFixed(1)} mm`
          : `${livePx.toFixed(1)} px`);
      const [a, b] = pts;
      const screenLength = Math.hypot(b[0] - a[0], b[1] - a[1]);
      const ux = screenLength ? (b[0] - a[0]) / screenLength : 1;
      const uy = screenLength ? (b[1] - a[1]) / screenLength : 0;
      const midX = (a[0] + b[0]) / 2,
        midY = (a[1] + b[1]) / 2;
      const labelWidth = lineLabel.length * fontSize * 0.65 + toScreenPx(12);
      const labelHeight = fontSize + toScreenPx(6);
      const gap =
        (Math.abs(ux) * labelWidth + Math.abs(uy) * labelHeight) / 2 +
        toScreenPx(4);
      const inline = screenLength > 2 * gap + toScreenPx(8);
      const labelY = inline ? midY : midY - toScreenPx(14);
      const tick = toScreenPx(5);
      return (
        <g key={key} data-ruler="true">
          {inline ? (
            <>
              <line
                x1={a[0]}
                y1={a[1]}
                x2={midX - ux * gap}
                y2={midY - uy * gap}
                stroke={color}
                strokeWidth={strokeW}
              />
              <line
                x1={midX + ux * gap}
                y1={midY + uy * gap}
                x2={b[0]}
                y2={b[1]}
                stroke={color}
                strokeWidth={strokeW}
              />
            </>
          ) : (
            <line
              x1={a[0]}
              y1={a[1]}
              x2={b[0]}
              y2={b[1]}
              stroke={color}
              strokeWidth={strokeW}
            />
          )}
          {pts.map((p, i) => (
            <line
              key={i}
              data-ruler-cap="true"
              x1={p[0] - uy * tick}
              y1={p[1] + ux * tick}
              x2={p[0] + uy * tick}
              y2={p[1] - ux * tick}
              stroke={color}
              strokeWidth={strokeW}
            />
          ))}
          {livePx > 0.5 && (
            <g pointerEvents="none" data-ruler-label="true">
              <rect
                x={midX - labelWidth / 2}
                y={labelY - labelHeight / 2}
                width={labelWidth}
                height={labelHeight}
                rx={toScreenPx(3)}
                fill="var(--bg, #020617)"
                fillOpacity={0.9}
              />
              <text
                x={midX}
                y={labelY}
                textAnchor="middle"
                dominantBaseline="central"
                fill={color}
                fontSize={fontSize}
                fontWeight={700}
              >
                {lineLabel}
              </text>
            </g>
          )}
          {vertices && renderVertices(points, vertices)}
        </g>
      );
    }
    const b = annotation.bounds!;
    const corners: Point[] = [
      [b[0], b[1]],
      [b[2] - 1, b[1]],
      [b[2] - 1, b[3] - 1],
      [b[0], b[3] - 1],
    ];
    const screenCorners = corners.map(convert);
    const liveW = Math.max(0, b[2] - b[0]);
    const liveH = Math.max(0, b[3] - b[1]);
    const rectLabel =
      savedLabel ??
      (colMm !== null && rowMm !== null
        ? `${(liveW * colMm * liveH * rowMm).toFixed(1)} mm²`
        : `${Math.round(liveW * liveH)} px²`);
    const labelX = Math.min(...screenCorners.map((p) => p[0]));
    const labelY = Math.min(...screenCorners.map((p) => p[1])) - toScreenPx(6);
    return (
      <g key={key}>
        <polygon
          className="overlay-area"
          points={screenCorners.map((p) => p.join(",")).join(" ")}
          stroke={color}
          fill="none"
          strokeWidth={strokeW}
          vectorEffect="non-scaling-stroke"
        />
        {vertices && renderVertices(corners, vertices)}
        {liveW > 0 && liveH > 0 && (
          <text
            x={labelX}
            y={labelY}
            fill={color}
            stroke="#020617"
            strokeWidth={textStrokeW}
            paintOrder="stroke"
            fontSize={fontSize}
            fontWeight={700}
            pointerEvents="none"
          >
            {rectLabel}
          </text>
        )}
      </g>
    );
  };
  const renderDrawing = (rawD: DrawingOverlay, key: string) => {
    const d =
      handlePreview && handlePreview.id === rawD.id ? handlePreview : rawD;
    const selected = selectionState(d.id) === "selected";
    const color = d.color || "#38bdf8";
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    const labelFontSize = toScreenPx(12);
    const strokeW = toScreenPx(2.2);
    const textStrokeW = toScreenPx(3);
    const renderHandles = () => {
      const state = key.startsWith("draft-") ? "draft" : selectionState(d.id);
      if (state !== "draft" && (tool !== "select" || multiSelected.length > 1))
        return null;
      if (state !== "draft" && state !== "selected" && state !== "hover")
        return null;
      const pts = drawingControlPoints(d);
      return pts.length
        ? renderVertices(
            pts,
            state,
            false,
            selectedControl?.id === d.id ? selectedControl.indices : [],
          )
        : null;
    };
    if (d.kind === "pen") {
      const pts = d.points.map(convert);
      return (
        <path
          key={key}
          d={buildSmoothBezierPath(pts)}
          fill="none"
          stroke={color}
          strokeWidth={selected ? 2.6 : 2.2}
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
      const ellipseAngle =
        (Math.atan2(pRight[1] - c[1], pRight[0] - c[0]) * 180) / Math.PI;
      const areaLabel =
        d.areaMm2 !== undefined && d.areaMm2 !== null
          ? `${d.areaMm2} mm²`
          : d.areaPx !== undefined
            ? `${d.areaPx} px²`
            : "";
      const statLine = d.stats ? `Mean ${d.stats.mean} SD ${d.stats.std}` : "";
      return (
        <g key={key}>
          <ellipse
            className="overlay-area"
            cx={c[0]}
            cy={c[1]}
            rx={rx}
            ry={ry}
            transform={`rotate(${ellipseAngle} ${c[0]} ${c[1]})`}
            fill={hexToRgba(color, 0.12)}
            stroke={color}
            strokeWidth={selected ? 2.6 : 2}
            vectorEffect="non-scaling-stroke"
          />
          {key === "draft-ellipse" &&
            renderVertices(
              [
                [x0, (y0 + y1) / 2],
                [(x0 + x1) / 2, y0],
                [x1, (y0 + y1) / 2],
                [(x0 + x1) / 2, y1],
              ],
              "draft",
            )}
          {areaLabel && (
            <text
              x={c[0] + rx + toScreenPx(6)}
              y={c[1] - toScreenPx(2)}
              fill={color}
              fontSize={labelFontSize}
              fontWeight="700"
              paintOrder="stroke"
              stroke="#000000"
              strokeWidth={textStrokeW}
            >
              {areaLabel}
            </text>
          )}
          {statLine && (
            <text
              x={c[0] + rx + toScreenPx(6)}
              y={c[1] + labelFontSize + toScreenPx(1)}
              fill={color}
              fontSize={toScreenPx(11)}
              fontWeight="600"
              paintOrder="stroke"
              stroke="#000000"
              strokeWidth={textStrokeW}
            >
              {statLine}
            </text>
          )}
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "probe") {
      const p = convert(d.point);
      const valText =
        d.value !== null
          ? `${d.value} ${d.unit}`
          : `(${d.point[0]}, ${d.point[1]})`;
      const arm = toScreenPx(7);
      return (
        <g key={key}>
          <line
            x1={p[0] - arm}
            y1={p[1]}
            x2={p[0] + arm}
            y2={p[1]}
            stroke={color}
            strokeWidth={1.8}
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={p[0]}
            y1={p[1] - arm}
            x2={p[0]}
            y2={p[1] + arm}
            stroke={color}
            strokeWidth={1.8}
            vectorEffect="non-scaling-stroke"
          />
          <circle
            cx={p[0]}
            cy={p[1]}
            r={toScreenPx(3)}
            fill={color}
            stroke="#000"
            strokeWidth={toScreenPx(1.2)}
          />
          <text
            x={p[0] + toScreenPx(9)}
            y={p[1] - toScreenPx(4)}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000000"
            strokeWidth={textStrokeW}
          >
            {valText}
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "bidirectional") {
      const [l1, l2] = d.longAxis.map(convert);
      const [s1, s2] = d.shortAxis.map(convert);
      const labelX = Math.max(l1[0], l2[0], s1[0], s2[0]) + toScreenPx(6);
      const labelY = (l1[1] + l2[1]) / 2;
      const dimText =
        d.longMm !== null && d.shortMm !== null
          ? `L ${d.longMm} × W ${d.shortMm} mm`
          : `L ${d.longPx} × W ${d.shortPx} px`;
      return (
        <g key={key}>
          <line
            x1={l1[0]}
            y1={l1[1]}
            x2={l2[0]}
            y2={l2[1]}
            stroke={color}
            strokeWidth={2.2}
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={s1[0]}
            y1={s1[1]}
            x2={s2[0]}
            y2={s2[1]}
            stroke={color}
            strokeWidth={2}
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
          />
          <text
            x={labelX}
            y={labelY}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000000"
            strokeWidth={textStrokeW}
          >
            {dimText}
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "polygon" || d.kind === "freehand_roi") {
      const pts = d.points.map(convert);
      const cx = pts.reduce((acc, p) => acc + p[0], 0) / (pts.length || 1);
      const cy = pts.reduce((acc, p) => acc + p[1], 0) / (pts.length || 1);
      const areaText =
        d.areaMm2 !== null ? `${d.areaMm2} mm²` : `${d.areaPx} px²`;
      const statLine = d.stats ? `Mean ${d.stats.mean} SD ${d.stats.std}` : "";
      return (
        <g key={key}>
          <polygon
            className="overlay-area"
            points={pts.map((p) => p.join(",")).join(" ")}
            fill={hexToRgba(color, 0.12)}
            stroke={color}
            strokeWidth={2}
            vectorEffect="non-scaling-stroke"
          />
          <text
            x={cx + toScreenPx(6)}
            y={cy - toScreenPx(2)}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000000"
            strokeWidth={textStrokeW}
          >
            {areaText}
          </text>
          {statLine && (
            <text
              x={cx + toScreenPx(6)}
              y={cy + labelFontSize + toScreenPx(1)}
              fill={color}
              fontSize={toScreenPx(11)}
              fontWeight="600"
              paintOrder="stroke"
              stroke="#000000"
              strokeWidth={textStrokeW}
            >
              {statLine}
            </text>
          )}
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "polyline") {
      const pts = d.points.map(convert);
      const last = pts[pts.length - 1] || [0, 0];
      const lenText =
        d.lengthMm !== null ? `${d.lengthMm} mm` : `${d.lengthPx} px`;
      return (
        <g key={key}>
          <polyline
            points={pts.map((p) => p.join(",")).join(" ")}
            fill="none"
            stroke={color}
            strokeWidth={selected ? 2.6 : 2.2}
            strokeLinecap="round"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
          {pts.map((p, i) => (
            <circle
              key={`${key}-v-${i}`}
              cx={p[0]}
              cy={p[1]}
              r={toScreenPx(2.8)}
              fill={color}
            />
          ))}
          <text
            x={last[0] + toScreenPx(8)}
            y={last[1] - toScreenPx(6)}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000000"
            strokeWidth={textStrokeW}
          >
            {lenText}
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "stamp") {
      const p = convert(d.point);
      return (
        <g key={key}>
          <circle
            cx={p[0]}
            cy={p[1]}
            r={toScreenPx(11)}
            fill="rgba(11, 18, 32, 0.88)"
            stroke={color}
            strokeWidth={toScreenPx(2)}
          />
          <text
            x={p[0]}
            y={p[1] + toScreenPx(4)}
            textAnchor="middle"
            fill={color}
            fontSize={toScreenPx(11)}
            fontWeight="800"
          >
            {d.text}
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "ref_line") {
      const [p1, p2] = d.points.map(convert);
      const midX = (p1[0] + p2[0]) / 2;
      const midY = (p1[1] + p2[1]) / 2;
      const text = d.deltaMm !== null ? `${d.deltaMm} mm` : `${d.deltaPx} px`;
      return (
        <g key={key}>
          <line
            x1={p1[0]}
            y1={p1[1]}
            x2={p2[0]}
            y2={p2[1]}
            stroke={color}
            strokeWidth={2}
            strokeDasharray="6 3"
            vectorEffect="non-scaling-stroke"
          />
          <text
            x={midX + toScreenPx(6)}
            y={midY - toScreenPx(6)}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={textStrokeW}
          >
            {d.orientation === "horizontal" ? "H " : "V "}
            {text}
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "circle3") {
      const c = convert(d.center);
      const edge = convert([d.center[0] + d.radiusPx, d.center[1]]);
      const rCanvas = Math.max(1, Math.hypot(edge[0] - c[0], edge[1] - c[1]));
      const text =
        d.radiusMm !== null
          ? `R ${d.radiusMm} mm (D ${Math.round(d.radiusMm * 20) / 10})`
          : `R ${d.radiusPx} px`;
      const crossR = toScreenPx(5);
      return (
        <g key={key}>
          <circle
            cx={c[0]}
            cy={c[1]}
            r={rCanvas}
            fill="rgba(56, 189, 248, 0.06)"
            stroke={color}
            strokeWidth={2}
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={c[0] - crossR}
            y1={c[1]}
            x2={c[0] + crossR}
            y2={c[1]}
            stroke={color}
            strokeWidth={1.6}
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={c[0]}
            y1={c[1] - crossR}
            x2={c[0]}
            y2={c[1] + crossR}
            stroke={color}
            strokeWidth={1.6}
            vectorEffect="non-scaling-stroke"
          />
          <text
            x={c[0] + rCanvas + toScreenPx(6)}
            y={c[1]}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={textStrokeW}
          >
            {text}
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "magic_wand") {
      const pts = d.points.map(convert);
      const seedPt = convert(d.seed);
      const areaText =
        d.areaMm2 !== null ? `${d.areaMm2} mm²` : `${d.areaPx} px²`;
      const statLine = d.stats ? `Mean ${d.stats.mean} SD ${d.stats.std}` : "";
      return (
        <g key={key}>
          <polygon
            className="overlay-area"
            points={pts.map((p) => p.join(",")).join(" ")}
            fill={hexToRgba(color, 0.22)}
            stroke={color}
            strokeWidth={selected ? 2.6 : 2}
            strokeDasharray="4 2"
            vectorEffect="non-scaling-stroke"
          />
          <circle
            cx={seedPt[0]}
            cy={seedPt[1]}
            r={toScreenPx(selected ? 4.5 : 3)}
            fill={color}
            stroke={selected ? "#ffffff" : "none"}
            strokeWidth={selected ? toScreenPx(1.5) : 0}
          />
          <text
            x={seedPt[0] + toScreenPx(8)}
            y={seedPt[1] - toScreenPx(4)}
            fill={color}
            fontSize={labelFontSize}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={textStrokeW}
          >
            {areaText}
          </text>
          {statLine && (
            <text
              x={seedPt[0] + toScreenPx(8)}
              y={seedPt[1] + labelFontSize}
              fill={color}
              fontSize={toScreenPx(11)}
              fontWeight="600"
              paintOrder="stroke"
              stroke="#000"
              strokeWidth={textStrokeW}
            >
              {statLine}
            </text>
          )}
        </g>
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
          <circle
            cx={vertex[0]}
            cy={vertex[1]}
            r={toScreenPx(3.5)}
            fill={color}
          />
          <text
            x={vertex[0] + toScreenPx(8)}
            y={vertex[1] - toScreenPx(8)}
            fill={color}
            fontSize={toScreenPx(13)}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000000"
            strokeWidth={textStrokeW}
          >
            {d.degrees}° (참고)
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "arrow") {
      const [tail, tip] = d.points.map(convert);
      const ang = Math.atan2(tip[1] - tail[1], tip[0] - tail[0]);
      const headLen = toScreenPx(12);
      const h1: Point = [
        tip[0] - headLen * Math.cos(ang - Math.PI / 6),
        tip[1] - headLen * Math.sin(ang - Math.PI / 6),
      ];
      const h2: Point = [
        tip[0] - headLen * Math.cos(ang + Math.PI / 6),
        tip[1] - headLen * Math.sin(ang + Math.PI / 6),
      ];
      const displayLabel = [d.meaning ? `[${d.meaning}]` : "", d.text]
        .filter(Boolean)
        .join(" ");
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
          {displayLabel && (
            <text
              x={tail[0] + toScreenPx(6)}
              y={tail[1] - toScreenPx(6)}
              fill={color}
              fontSize={labelFontSize}
              fontWeight="700"
              paintOrder="stroke"
              stroke="#000"
              strokeWidth={textStrokeW}
            >
              {displayLabel}
            </text>
          )}
          {renderHandles()}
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
            fontSize={toScreenPx(13)}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={textStrokeW}
          >
            Cobb {d.degrees}° (참고)
          </text>
          {renderHandles()}
        </g>
      );
    }
    if (d.kind === "ctr") {
      const [h1, h2, t1, t2] = d.points.map(convert);
      const midX = (h1[0] + h2[0]) / 2;
      const midY = Math.min(h1[1], h2[1]) - toScreenPx(8);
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
            fontSize={toScreenPx(13)}
            fontWeight="700"
            paintOrder="stroke"
            stroke="#000"
            strokeWidth={textStrokeW}
          >
            CTR {d.ratio.toFixed(2)} ({(d.ratio * 100).toFixed(1)}% 참고)
          </text>
          {renderHandles()}
        </g>
      );
    }
    const p = convert(d.point);
    const noteDisplay = [d.meaning ? `[${d.meaning}]` : "", d.text]
      .filter(Boolean)
      .join(" ");
    return (
      <g key={key}>
        <circle
          cx={p[0]}
          cy={p[1]}
          r={toScreenPx(4)}
          fill={color}
          stroke="#000"
          strokeWidth={toScreenPx(1.5)}
        />
        <text
          x={p[0] + toScreenPx(8)}
          y={p[1] + toScreenPx(4)}
          fill={color}
          fontSize={toScreenPx(13)}
          fontWeight="600"
          paintOrder="stroke"
          stroke="#000000"
          strokeWidth={textStrokeW}
        >
          {noteDisplay}
        </text>
        {renderHandles()}
      </g>
    );
  };
  const renderOverlayObjects = () =>
    !annotationsHidden && (
      <>
        {frame.annotations
          .filter((a) => !hiddenIds.has(a.annotation_id))
          .map((annotation) => (
            <g
              key={annotation.annotation_id}
              data-overlay-id={annotation.annotation_id}
              data-selection={selectionState(annotation.annotation_id)}
            >
              {renderAnnotation(annotation, annotation.annotation_id)}
            </g>
          ))}
        {(frame.drawings || [])
          .filter((d) => !hiddenIds.has(d.id))
          .map((drawing) => (
            <g
              key={drawing.id}
              data-overlay-id={drawing.id}
              data-selection={selectionState(drawing.id)}
            >
              {renderDrawing(drawing, drawing.id)}
            </g>
          ))}
      </>
    );
  const renderLiveDrafts = () => {
    if (annotationsHidden) return null;
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    return (
      <>
        {boxDraft &&
          (() => {
            const crossing = boxDraft.b[0] < boxDraft.a[0];
            const corners: Point[] = [
              [boxDraft.a[0], boxDraft.a[1]],
              [boxDraft.b[0], boxDraft.a[1]],
              [boxDraft.b[0], boxDraft.b[1]],
              [boxDraft.a[0], boxDraft.b[1]],
            ];
            return (
              <polygon
                key="draft-select-box"
                points={corners
                  .map(convert)
                  .map((p) => p.join(","))
                  .join(" ")}
                fill={
                  crossing
                    ? "rgba(16, 185, 129, 0.16)"
                    : "rgba(56, 189, 248, 0.16)"
                }
                stroke={crossing ? "#10b981" : "#38bdf8"}
                strokeWidth={1.6}
                strokeDasharray={crossing ? "5 4" : undefined}
                vectorEffect="non-scaling-stroke"
              />
            );
          })()}
        {lassoDraft && lassoDraft.length >= 2 && (
          <polygon
            key="draft-select-lasso"
            points={lassoDraft
              .map(convert)
              .map((p) => p.join(","))
              .join(" ")}
            fill="rgba(168, 85, 247, 0.16)"
            stroke="#c084fc"
            strokeWidth={1.6}
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
          />
        )}
        {calloutEditor &&
          !calloutEditor.editId &&
          calloutEditor.kind === "arrow" &&
          calloutEditor.points &&
          renderDrawing(
            {
              id: "draft-arrow-pending",
              kind: "arrow",
              points: calloutEditor.points,
              text: calloutEditor.text,
              meaning: calloutEditor.meaning || undefined,
              color: calloutEditor.color,
            },
            "draft-arrow-pending",
          )}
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
                  color: drawColor,
                  label: "",
                },
                "draft-ellipse",
              )
            : tool === "bidirectional"
              ? (() => {
                  const [colMm, rowMm] = getVerifiedSpacing();
                  const shortAxis = computePerpendicularShortAxis(
                    draw.a,
                    draw.b,
                    0.25,
                  );
                  const l = computeSegmentLength(draw.a, draw.b, colMm, rowMm);
                  const s = computeSegmentLength(
                    shortAxis[0],
                    shortAxis[1],
                    colMm,
                    rowMm,
                  );
                  return renderDrawing(
                    {
                      id: "draft-bidirectional",
                      kind: "bidirectional",
                      longAxis: [draw.a, draw.b],
                      shortAxis,
                      longPx: l.px,
                      shortPx: s.px,
                      longMm: l.mm,
                      shortMm: s.mm,
                      color: drawColor,
                      label: "",
                    },
                    "draft-bidirectional",
                  );
                })()
              : tool === "arrow"
                ? renderDrawing(
                    {
                      id: "draft-arrow",
                      kind: "arrow",
                      points: [draw.a, draw.b],
                      text: "",
                      color: drawColor,
                    },
                    "draft-arrow",
                  )
                : tool === "box_zoom" ||
                    tool === "auto_wl" ||
                    tool === "shutter"
                  ? (() => {
                      const corners: Point[] = [
                        [draw.a[0], draw.a[1]],
                        [draw.b[0], draw.a[1]],
                        [draw.b[0], draw.b[1]],
                        [draw.a[0], draw.b[1]],
                      ];
                      const strokeCol =
                        tool === "box_zoom"
                          ? "#38bdf8"
                          : tool === "auto_wl"
                            ? "#fde047"
                            : "#f43f5e";
                      return (
                        <g key="draft-utility-box">
                          <polygon
                            points={corners
                              .map(convert)
                              .map((p) => p.join(","))
                              .join(" ")}
                            fill="rgba(56, 189, 248, 0.12)"
                            stroke={strokeCol}
                            strokeWidth={1.8}
                            strokeDasharray="5 3"
                            vectorEffect="non-scaling-stroke"
                          />
                          {renderVertices(corners, "draft")}
                        </g>
                      );
                    })()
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
        {pendingMeasure &&
          Date.now() - pendingMeasure.timestamp < 3500 &&
          renderAnnotation(
            {
              kind: pendingMeasure.kind,
              points: pendingMeasure.points,
              bounds: pendingMeasure.bounds,
            },
            "draft-pending-measure",
          )}
        {circle3Draft.length > 0 && circle3Hover && (
          <g key="draft-circle3">
            {circle3Draft.map((pt, idx) => {
              const c = convert(pt);
              return (
                <circle
                  key={`c3-p-${idx}`}
                  cx={c[0]}
                  cy={c[1]}
                  r={toScreenPx(4)}
                  fill={drawColor}
                />
              );
            })}
            {circle3Draft.length === 2 &&
              (() => {
                const fit = computeCircumcircle(
                  circle3Draft[0],
                  circle3Draft[1],
                  circle3Hover,
                );
                if (!fit) return null;
                const c = convert(fit.center);
                const e = convert([
                  fit.center[0] + fit.radiusPx,
                  fit.center[1],
                ]);
                const rC = Math.max(1, Math.hypot(e[0] - c[0], e[1] - c[1]));
                const hoverC = convert(circle3Hover);
                const [colMm, rowMm] = getVerifiedSpacing();
                const rMm =
                  colMm !== null && rowMm !== null
                    ? Math.round(fit.radiusPx * ((colMm + rowMm) / 2) * 10) / 10
                    : null;
                const liveRadiusText =
                  rMm !== null
                    ? `R ${rMm.toFixed(1)} mm (D ${(rMm * 2).toFixed(1)} mm)`
                    : `R ${fit.radiusPx.toFixed(1)} px`;
                return (
                  <>
                    <circle
                      cx={c[0]}
                      cy={c[1]}
                      r={rC}
                      fill="none"
                      stroke={drawColor}
                      strokeWidth={1.8}
                      strokeDasharray="4 3"
                      vectorEffect="non-scaling-stroke"
                    />
                    <line
                      x1={c[0]}
                      y1={c[1]}
                      x2={hoverC[0]}
                      y2={hoverC[1]}
                      stroke={drawColor}
                      strokeWidth={1.2}
                      strokeDasharray="3 3"
                      opacity={0.85}
                      vectorEffect="non-scaling-stroke"
                    />
                    <text
                      x={c[0]}
                      y={c[1] - rC - toScreenPx(8)}
                      textAnchor="middle"
                      fill={drawColor}
                      stroke="#020617"
                      strokeWidth={toScreenPx(3)}
                      paintOrder="stroke"
                      fontSize={toScreenPx(12)}
                      fontWeight={700}
                      pointerEvents="none"
                    >
                      {liveRadiusText}
                    </text>
                  </>
                );
              })()}
          </g>
        )}
        {freehandDraft && freehandDraft.length >= 2 && (
          <polygon
            key="draft-freehand-roi"
            points={freehandDraft
              .map(convert)
              .map((p) => p.join(","))
              .join(" ")}
            fill="rgba(56, 189, 248, 0.14)"
            stroke={drawColor}
            strokeWidth={2}
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
          />
        )}
        {polyDraft.length > 0 && polyHover && (
          <g key="draft-poly">
            {tool === "polygon" ? (
              <polygon
                points={[...polyDraft, polyHover]
                  .map(convert)
                  .map((p) => p.join(","))
                  .join(" ")}
                fill="rgba(56, 189, 248, 0.12)"
                stroke={drawColor}
                strokeWidth={2}
                strokeDasharray="4 3"
                vectorEffect="non-scaling-stroke"
              />
            ) : (
              <path
                d={buildSmoothBezierPath(
                  [...polyDraft, polyHover].map(convert),
                )}
                fill="none"
                stroke={drawColor}
                strokeWidth={2}
                strokeDasharray="4 3"
                vectorEffect="non-scaling-stroke"
              />
            )}
            {renderVertices(polyDraft, "draft", tool === "polygon")}
          </g>
        )}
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
  const fallbackScale =
    wrapper.current &&
    wrapper.current.clientWidth > 0 &&
    wrapper.current.clientHeight > 0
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
  const scaleMm =
    frameReady && spacing
      ? [100, 50, 10, 5, 1].find((n) => n <= (w * spacing) / 4)
      : undefined;
  const scaleStart = project([0, 0]),
    scaleEnd = spacing && scaleMm ? project([scaleMm / spacing, 0]) : null;
  const scaleLength = scaleEnd
    ? Math.hypot(scaleEnd[0] - scaleStart[0], scaleEnd[1] - scaleStart[1])
    : 0;
  const selectedAnnotation =
    pane.selected && !hiddenIds.has(pane.selected)
      ? (frame.annotations.find((a) => a.annotation_id === pane.selected) ??
        null)
      : null;
  const selectedDrawing =
    pane.selected && !hiddenIds.has(pane.selected) && !selectedAnnotation
      ? ((frame.drawings || []).find((d) => d.id === pane.selected) ?? null)
      : null;
  const activeLut: ColorLut = view.lut ?? "grayscale";
  const lutFilterId = `pacs-lut-${pane.id.replace(/[^a-zA-Z0-9_-]/g, "_")}-${activeLut}`;
  const lutFilterCss =
    activeLut !== "grayscale" ? `url(#${lutFilterId})` : undefined;
  const currentSegMask = segMasks?.[pane.frame];
  const [effColMm, effRowMm] = getVerifiedSpacing();
  const sliceThicknessMm = (() => {
    const raw = Number(pane.source.metadata.thickness);
    return Number.isFinite(raw) && raw > 0 ? raw : effColMm;
  })();
  const segSummary = segMasks
    ? computeSegmentationMetrics(segMasks, effColMm, effRowMm, sliceThicknessMm)
    : null;
  useEffect(() => {
    const canvas = segCanvas.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx || typeof ctx.clearRect !== "function") return;
    const box = wrapper.current?.getBoundingClientRect();
    const cw = Math.max(1, Math.floor(box?.width || 0));
    const ch = Math.max(1, Math.floor(box?.height || 0));
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    ctx.clearRect(0, 0, cw, ch);
    if (!frameReady || annotationsHidden || !currentSegMask) return;
    const convert =
      status === "ready" && !processed ? canvasPoint : (p: Point) => p;
    ctx.fillStyle = "rgba(56, 189, 248, 0.36)";
    const p00 = convert([0, 0]);
    const p10 = convert([1, 0]);
    const p01 = convert([0, 1]);
    const cellW = Math.max(
      1.5,
      Math.hypot(p10[0] - p00[0], p10[1] - p00[1]) + 0.6,
    );
    const cellH = Math.max(
      1.5,
      Math.hypot(p01[0] - p00[0], p01[1] - p00[1]) + 0.6,
    );
    for (let y = 0; y < h; y++) {
      const rowOff = y * w;
      for (let x = 0; x < w; x++) {
        if (!currentSegMask[rowOff + x]) continue;
        const c = convert([x, y]);
        ctx.fillRect(c[0] - cellW / 2, c[1] - cellH / 2, cellW, cellH);
      }
    }
  }, [
    frameReady,
    annotationsHidden,
    currentSegMask,
    segVersion,
    view,
    status,
    processed,
    paint,
  ]);
  const renderShutterOverlay = (isFallback: boolean) => {
    if (!view.shutter) return null;
    const [x0, y0, x1, y1] = view.shutter;
    if (isFallback) {
      return (
        <path
          key="shutter-mask"
          fillRule="evenodd"
          fill="rgba(0,0,0,0.92)"
          d={`M0,0 H${w} V${h} H0 Z M${x0},${y0} H${x1} V${y1} H${x0} Z`}
        />
      );
    }
    const box = wrapper.current?.getBoundingClientRect();
    const cw = box?.width || 2000;
    const ch = box?.height || 2000;
    const c0 = canvasPoint([x0, y0]);
    const c1 = canvasPoint([x1, y0]);
    const c2 = canvasPoint([x1, y1]);
    const c3 = canvasPoint([x0, y1]);
    return (
      <path
        key="shutter-mask"
        fillRule="evenodd"
        fill="rgba(0,0,0,0.92)"
        d={`M0,0 H${cw} V${ch} H0 Z M${c0[0]},${c0[1]} L${c1[0]},${c1[1]} L${c2[0]},${c2[1]} L${c3[0]},${c3[1]} Z`}
      />
    );
  };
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
        data-tool={annotationsHidden && !isViewTool(tool) ? "select" : tool}
        data-hover-hit={hoveredObjectId ? "true" : undefined}
        onPointerDown={pointerDown}
        onPointerMove={pointerMove}
        onPointerUp={pointerUp}
        onPointerLeave={() => setHoveredObjectId(null)}
        onDoubleClick={(e) => {
          if (
            (e.target as HTMLElement)?.closest(
              ".inline-note-box,.viewport-context-menu,.selected-object-hud",
            )
          )
            return;
          if (!annotationsHidden && tool === "polygon" && polyDraft.length >= 3) {
            finishPolyDraft(polyDraft, "polygon");
            e.preventDefault();
            return;
          }
          if (!annotationsHidden && tool === "polyline" && polyDraft.length >= 2) {
            finishPolyDraft(polyDraft, "polyline");
            e.preventDefault();
            return;
          }
          const pt = original(e as unknown as React.PointerEvent);
          if (pt) {
            const hitId = findHitId(pt);
            if (hitId) {
              const hitDrawing = (frame.drawings || []).find(
                (d) => d.id === hitId,
              );
              if (
                hitDrawing &&
                (hitDrawing.kind === "note" || hitDrawing.kind === "arrow")
              ) {
                const box = wrapper.current?.getBoundingClientRect();
                const sx = box ? e.clientX - box.left : 40;
                const sy = box ? e.clientY - box.top : 40;
                onSelect(hitDrawing.id);
                openCalloutEditorFor(hitDrawing, [sx + 8, sy + 8]);
                e.preventDefault();
                return;
              }
              return;
            }
          }
          if (!["select", "window", "pan", "zoom", "rotate"].includes(tool))
            return;
          onToggleFocus?.();
        }}
        onPointerCancel={() => {
          gesture.current = null;
          setDraw(null);
          setPenDraft(null);
          setFreehandDraft(null);
          setBoxDraft(null);
          setLassoDraft(null);
          setHandlePreview(null);
          setAnnotationPreview(null);
          setHoveredObjectId(null);
          setLoupePos(null);
        }}
      >
        <span className="viewer-mouse-hint">
          {pane.source.frameCount > 1 || onStackStep ? "휠: 슬라이스 이동 / Ctrl+휠: 확대" : "휠: 확대 및 축소"}
        </span>
        <svg
          width="0"
          height="0"
          style={{ position: "absolute", pointerEvents: "none" }}
          aria-hidden="true"
        >
          <defs>
            {COLOR_LUT_PRESETS.filter((p) => p.id !== "grayscale").map((p) => (
              <filter
                key={p.id}
                id={`pacs-lut-${pane.id.replace(/[^a-zA-Z0-9_-]/g, "_")}-${p.id}`}
                colorInterpolationFilters="sRGB"
              >
                <feComponentTransfer>
                  <feFuncR type="table" tableValues={p.r} />
                  <feFuncG type="table" tableValues={p.g} />
                  <feFuncB type="table" tableValues={p.b} />
                </feComponentTransfer>
              </filter>
            ))}
          </defs>
        </svg>
        <div
          ref={host}
          className="cornerstone-host"
          style={{
            visibility: gpuFrameReady ? "visible" : "hidden",
            filter: lutFilterCss,
          }}
        />
        <canvas
          ref={segCanvas}
          className="seg-mask-canvas"
          aria-hidden="true"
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
                  lastValidFallbackUrl.current = frameKey;
                  if (!processed) {
                    markFrameLoaded(pane.source.hash, pane.frame);
                    onFrameDisplayedRef.current?.(pane.frame);
                  }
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
                    [
                      view.invert && (processed || view.center === null)
                        ? "invert(1)"
                        : "",
                      lutFilterCss || "",
                    ]
                      .filter(Boolean)
                      .join(" ") || undefined,
                }}
              />
              {serverFrameReady && (
                <g>
                  {renderShutterOverlay(true)}
                  {renderOverlayObjects()}
                  {renderLiveDrafts()}
                </g>
              )}
            </g>
          </svg>
        )}
        {gpuFrameReady && (
          <svg className="canvas-overlay">
            {renderShutterOverlay(false)}
            {renderOverlayObjects()}
            {renderLiveDrafts()}
          </svg>
        )}
        {frameReady &&
          !annotationsHidden &&
          calloutEditor &&
          createPortal(
            <form
              className="inline-note-box callout-editor"
              style={{
                position: "fixed",
                zIndex: 1200,
                left: Math.max(
                  8,
                  Math.min(
                    calloutEditor.screen[0],
                    (typeof window !== "undefined" ? window.innerWidth : 1280) -
                      Math.min(
                        280,
                        (typeof window !== "undefined"
                          ? window.innerWidth
                          : 1280) - 16,
                      ) -
                      8,
                  ),
                ),
                top: Math.max(
                  8,
                  Math.min(
                    calloutEditor.screen[1],
                    (typeof window !== "undefined" ? window.innerHeight : 800) -
                      240,
                  ),
                ),
              }}
              onPointerDown={(e) => e.stopPropagation()}
              onSubmit={(e) => {
                e.preventDefault();
                const text = calloutEditor.text.trim();
                const meaning = calloutEditor.meaning.trim() || undefined;
                if (calloutEditor.editId) {
                  const existing = (frame.drawings || []).find(
                    (d) => d.id === calloutEditor.editId,
                  );
                  if (
                    existing &&
                    (existing.kind === "note" || existing.kind === "arrow")
                  ) {
                    if (existing.kind === "note" && !text && !meaning) {
                      setCalloutEditor(null);
                      return;
                    }
                    current.current.onUpdateDrawing?.({
                      ...existing,
                      text,
                      meaning,
                      color: calloutEditor.color,
                    });
                  }
                } else if (
                  calloutEditor.kind === "note" &&
                  calloutEditor.point
                ) {
                  if (text || meaning) {
                    const newId = id();
                    current.current.onDrawing?.({
                      id: newId,
                      kind: "note",
                      point: calloutEditor.point,
                      text,
                      meaning,
                      color: calloutEditor.color,
                    });
                    onSelect(newId);
                  }
                } else if (
                  calloutEditor.kind === "arrow" &&
                  calloutEditor.points
                ) {
                  const newId = id();
                  current.current.onDrawing?.({
                    id: newId,
                    kind: "arrow",
                    points: calloutEditor.points,
                    text,
                    meaning,
                    color: calloutEditor.color,
                  });
                  onSelect(newId);
                }
                onDrawColorChange?.(calloutEditor.color);
                setCalloutEditor(null);
              }}
            >
              <div className="ce-header">
                <span>
                  {calloutEditor.editId
                    ? calloutEditor.kind === "arrow"
                      ? "지시선 수정"
                      : "메모 수정"
                    : calloutEditor.kind === "arrow"
                      ? "화살표 지시선 설정"
                      : "직접 메모 설정"}
                </span>
                <div
                  className="ce-colors"
                  role="group"
                  aria-label="주석 색상 선택"
                >
                  {DRAW_COLOR_PRESETS.map((preset) => (
                    <button
                      key={preset.color}
                      type="button"
                      aria-label={preset.label}
                      title={preset.label}
                      className={`color-swatch ${calloutEditor.color === preset.color ? "selected" : ""}`}
                      onClick={() =>
                        setCalloutEditor({
                          ...calloutEditor,
                          color: preset.color,
                        })
                      }
                    >
                      <span
                        className="color-dot"
                        style={{ backgroundColor: preset.color }}
                      />
                    </button>
                  ))}
                  <label className="ce-color-picker" title="사용자 지정 색상">
                    <input
                      type="color"
                      aria-label="사용자 지정 색상"
                      value={calloutEditor.color}
                      onChange={(e) =>
                        setCalloutEditor({
                          ...calloutEditor,
                          color: e.target.value,
                        })
                      }
                    />
                  </label>
                </div>
              </div>
              <div
                className="ce-meanings"
                role="group"
                aria-label="임상 의미 태그"
              >
                {CALLOUT_MEANING_PRESETS.map((preset) => {
                  const isSelected = calloutEditor.meaning === preset.meaning;
                  return (
                    <button
                      key={preset.meaning}
                      type="button"
                      className={`ce-chip ${isSelected ? "selected" : ""}`}
                      onClick={() =>
                        setCalloutEditor({
                          ...calloutEditor,
                          meaning: isSelected ? "" : preset.meaning,
                          color: isSelected
                            ? calloutEditor.color
                            : preset.color,
                        })
                      }
                    >
                      {preset.meaning}
                    </button>
                  );
                })}
              </div>
              <div className="ce-input-row">
                <input
                  autoFocus
                  aria-label={
                    calloutEditor.kind === "arrow"
                      ? "지시선 의미 입력"
                      : "주석 메모 입력"
                  }
                  placeholder={
                    calloutEditor.kind === "arrow"
                      ? "지시선 설명 입력 (빈 칸 가능)"
                      : "메모 입력 후 Enter"
                  }
                  value={calloutEditor.text}
                  onChange={(e) =>
                    setCalloutEditor({ ...calloutEditor, text: e.target.value })
                  }
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setCalloutEditor(null);
                  }}
                />
                <button type="submit">확인</button>
                <button
                  type="button"
                  className="ce-cancel"
                  onClick={() => setCalloutEditor(null)}
                >
                  취소
                </button>
              </div>
            </form>,
            document.body,
          )}
        {frameReady && !annotationsHidden && calibrateDraft && (
          <form
            className="inline-note-box callout-editor"
            style={{
              left: calibrateDraft.screen[0],
              top: calibrateDraft.screen[1],
            }}
            onPointerDown={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              const mm = Number(calibrateDraft.mmText);
              if (Number.isFinite(mm) && mm > 0 && calibrateDraft.pxLen > 0) {
                onManualSpacingChange?.(
                  Math.round((mm / calibrateDraft.pxLen) * 10000) / 10000,
                );
              }
              setCalibrateDraft(null);
            }}
          >
            <div className="ce-header">
              <span>수동 스케일 캘리브레이션 ({calibrateDraft.pxLen} px)</span>
            </div>
            <div className="ce-input-row">
              <input
                autoFocus
                type="number"
                step="0.1"
                min="0.1"
                aria-label="실제 기준 길이 mm"
                value={calibrateDraft.mmText}
                onChange={(e) =>
                  setCalibrateDraft({
                    ...calibrateDraft,
                    mmText: e.target.value,
                  })
                }
              />
              <span style={{ fontSize: 11, color: "#94a3b8" }}>mm</span>
              <button type="submit">적용</button>
              <button
                type="button"
                className="ce-cancel"
                onClick={() => setCalibrateDraft(null)}
              >
                취소
              </button>
            </div>
          </form>
        )}
        {active &&
          frameReady &&
          (tool === "stamp" ||
            tool === "magic_wand" ||
            tool === "seg_brush") && (
            <div
              className="tool-inline-bar"
              role="toolbar"
              aria-label="활성 도구 빠른 옵션"
              onPointerDown={(e) => e.stopPropagation()}
            >
              {tool === "stamp" && (
                <>
                  <span className="tib-title">
                    다음: {nextStampLabel(frame.drawings || [], stampMode)}
                  </span>
                  <button
                    type="button"
                    className={stampMode === "spine" ? "active" : ""}
                    onClick={() => onStampModeChange?.("spine")}
                  >
                    척추 (C1~S1)
                  </button>
                  <button
                    type="button"
                    className={stampMode === "lesion" ? "active" : ""}
                    onClick={() => onStampModeChange?.("lesion")}
                  >
                    병변 (#1~#N)
                  </button>
                </>
              )}
              {tool === "magic_wand" && (
                <>
                  <span className="tib-title">매직완드 허용치</span>
                  <input
                    type="range"
                    aria-label="매직완드 HU 허용 오차"
                    min={5}
                    max={200}
                    step={5}
                    value={magicWandTolerance}
                    onChange={(e) =>
                      onMagicWandToleranceChange?.(Number(e.target.value))
                    }
                  />
                  <span className="tib-val">±{magicWandTolerance}</span>
                </>
              )}
              {tool === "seg_brush" && (
                <>
                  <span className="tib-title">브러시</span>
                  <input
                    type="range"
                    aria-label="세그멘테이션 브러시 반경"
                    min={2}
                    max={30}
                    value={segBrushRadius}
                    onChange={(e) =>
                      onSegBrushConfigChange?.({
                        radius: Number(e.target.value),
                      })
                    }
                  />
                  <span className="tib-val">{segBrushRadius}px</span>
                  <button
                    type="button"
                    className={!segBrushErase ? "active" : ""}
                    onClick={() => onSegBrushConfigChange?.({ erase: false })}
                  >
                    칠하기
                  </button>
                  <button
                    type="button"
                    className={segBrushErase ? "active" : ""}
                    onClick={() => onSegBrushConfigChange?.({ erase: true })}
                  >
                    지우기
                  </button>
                  <button
                    type="button"
                    className={!segThresholdRange ? "active" : ""}
                    onClick={() =>
                      onSegBrushConfigChange?.({ thresholdRange: null })
                    }
                  >
                    전체
                  </button>
                  <button
                    type="button"
                    className={segThresholdRange?.[0] === 200 ? "active" : ""}
                    onClick={() =>
                      onSegBrushConfigChange?.({ thresholdRange: [200, 3000] })
                    }
                  >
                    뼈(200+)
                  </button>
                  <button
                    type="button"
                    className={segThresholdRange?.[0] === -100 ? "active" : ""}
                    onClick={() =>
                      onSegBrushConfigChange?.({ thresholdRange: [-100, 200] })
                    }
                  >
                    연부(-100~200)
                  </button>
                  {segSummary && segSummary.totalPixels > 0 && (
                    <span className="tib-val">
                      {segSummary.volumeMl !== null
                        ? `부피 ${segSummary.volumeMl} mL (${segSummary.sliceCount}장)`
                        : `${segSummary.totalPixels} px (${segSummary.sliceCount}장)`}
                    </span>
                  )}
                  {onSegClear && (
                    <button
                      type="button"
                      className="danger"
                      onClick={() => onSegClear()}
                    >
                      초기화
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        {(view.flipH || view.flipV) && (
          <div className="flip-safety-badge" role="status">
            ⚠ FLIPPED (
            {view.flipH && view.flipV
              ? "좌우 및 상하 반전"
              : view.flipH
                ? "좌우 반전"
                : "상하 반전"}
            )
          </div>
        )}
        {frameReady &&
          Math.abs(ratio - 1) > 0.02 &&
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
        {active &&
          frameReady &&
          (tool === "polyline" || tool === "polygon") &&
          polyDraft.length > 0 && (
            <div
              className="selected-object-hud"
              role="status"
              aria-label="곡선 또는 다각 그리기 진행 도구"
              onPointerDown={(e) => e.stopPropagation()}
            >
              <span className="soh-badge">
                {tool === "polyline" ? "곡선 길이" : "다각 ROI"} (
                {polyDraft.length}점)
              </span>
              {tool === "polyline" &&
                polyDraft.length >= 2 &&
                (() => {
                  const [colMm, rowMm] = getVerifiedSpacing();
                  const { lengthPx, lengthMm } = computePolylineLength(
                    polyDraft,
                    colMm,
                    rowMm,
                  );
                  return (
                    <strong>
                      {lengthMm !== null ? `${lengthMm} mm` : `${lengthPx} px`}
                    </strong>
                  );
                })()}
              <button
                type="button"
                className="soh-close"
                style={{
                  background: "#0284c7",
                  color: "#fff",
                  borderColor: "#38bdf8",
                }}
                disabled={polyDraft.length < (tool === "polygon" ? 3 : 2)}
                onClick={() => finishPolyDraft(polyDraft, tool)}
              >
                완료 (Enter)
              </button>
              <button
                type="button"
                className="soh-close"
                onClick={() => setPolyDraft((old) => old.slice(0, -1))}
              >
                한 점 취소
              </button>
              <button
                type="button"
                className="soh-close"
                onClick={() => {
                  setPolyDraft([]);
                  setPolyHover(null);
                }}
              >
                취소
              </button>
            </div>
          )}
        {contextMenu &&
          createPortal(
            <div
              className="viewport-context-menu"
              role="menu"
              aria-label="뷰어 우클릭 빠른 도구 메뉴"
              style={{
                position: "fixed",
                left: contextMenu.x,
                top: contextMenu.y,
                maxHeight: Math.max(
                  180,
                  (typeof window !== "undefined" ? window.innerHeight : 768) -
                    contextMenu.y -
                    8,
                ),
              }}
              onPointerDown={(e) => e.stopPropagation()}
              onWheel={(e) => e.stopPropagation()}
            >
              {(multiSelected.length > 0 ||
                contextMenu.hitId ||
                pane.selected) && (
                <div className="vcm-section vcm-object-section">
                  <span className="vcm-title">
                    {multiSelected.length > 1
                      ? `다중 선택 (${multiSelected.length}개)`
                      : "선택 객체"}
                  </span>
                  <div className="vcm-grid">
                    <button
                      type="button"
                      role="menuitem"
                      className="danger"
                      onClick={() => {
                        if (multiSelected.length > 1) {
                          onErase?.(multiSelected);
                          setMultiSelected([]);
                          onSelect("");
                        } else {
                          const target = contextMenu.hitId || pane.selected;
                          if (target) onErase?.(target);
                        }
                        setContextMenu(null);
                      }}
                    >
                      {multiSelected.length > 1
                        ? `${multiSelected.length}개 모두 삭제 (Del)`
                        : "객체 삭제 (Del)"}
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMultiSelected([]);
                        onSelect("");
                        setContextMenu(null);
                      }}
                    >
                      선택 해제 (Esc)
                    </button>
                  </div>
                </div>
              )}
              <div className="vcm-section">
                <span className="vcm-title">빠른 도구 전환</span>
                <div className="vcm-grid">
                  {(
                    [
                      ["select", "선택 (Q/V)"],
                      ["window", "W/L (W)"],
                      ["zoom", "확대 (Z)"],
                      ["pan", "이동 (P)"],
                      ["rotate", "회전 (O)"],
                      ["line", "길이 (L)"],
                      ["bidirectional", "RECIST (B)"],
                      ["probe", "HU 프로브 (U)"],
                      ["rectangle", "사각 ROI (R)"],
                      ["polygon", "다각 ROI (Y)"],
                      ["freehand_roi", "자유 ROI (D)"],
                      ["polyline", "곡선 길이 (N)"],
                      ["angle", "각도기 (A)"],
                      ["arrow", "화살표 (G)"],
                      ["note", "메모 (T)"],
                    ] as [Tool, string][]
                  ).map(([toolKey, label]) => (
                    <button
                      key={toolKey}
                      type="button"
                      role="menuitem"
                      className={tool === toolKey ? "selected" : ""}
                      onClick={() => {
                        onToolChange?.(toolKey);
                        setContextMenu(null);
                      }}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="vcm-section">
                <span className="vcm-title">화면 및 편집</span>
                <div className="vcm-grid">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      onResetView?.();
                      setContextMenu(null);
                    }}
                  >
                    보기 초기화 (0)
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      const box = wrapper.current?.getBoundingClientRect();
                      const fitScale =
                        box && w > 0 && h > 0
                          ? Math.min(box.width / w, box.height / h)
                          : 1;
                      const trueZoom = fitScale > 0 ? 1 / fitScale : 1;
                      onView({
                        ...view,
                        zoom: Math.max(
                          0.1,
                          Math.min(12, Math.round(trueZoom * 100) / 100),
                        ),
                      });
                      setContextMenu(null);
                    }}
                  >
                    1:1 실제 픽셀
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      onView({ ...view, invert: !view.invert });
                      setContextMenu(null);
                    }}
                  >
                    흑백 반전 (I)
                  </button>
                  {onToggleAnnotationsHidden && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        onToggleAnnotationsHidden();
                        setContextMenu(null);
                      }}
                    >
                      {annotationsHidden ? "주석 보이기" : "주석 숨기기"}
                    </button>
                  )}
                  {onToggleAnnotationsLocked && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        onToggleAnnotationsLocked();
                        setContextMenu(null);
                      }}
                    >
                      {annotationsLocked ? "주석 잠금 해제" : "주석 잠금"}
                    </button>
                  )}
                  {onUndo && (
                    <button
                      type="button"
                      role="menuitem"
                      disabled={annotationsHidden}
                      onClick={() => {
                        onUndo();
                        setContextMenu(null);
                      }}
                    >
                      실행 취소 (Ctrl+Z)
                    </button>
                  )}
                  {onToggleFocus && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        onToggleFocus();
                        setContextMenu(null);
                      }}
                    >
                      {focusMode ? "패널 열기" : "집중 보기 (더블클릭)"}
                    </button>
                  )}
                </div>
              </div>
              <div className="vcm-section">
                <span className="vcm-title">컬러 LUT (의사색상 맵)</span>
                <div className="vcm-profile-row">
                  {COLOR_LUT_PRESETS.map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      role="menuitemradio"
                      aria-checked={activeLut === preset.id}
                      className={activeLut === preset.id ? "selected" : ""}
                      onClick={() => {
                        onView({ ...view, lut: preset.id });
                        setContextMenu(null);
                      }}
                    >
                      {preset.label.split(" ")[0]}
                    </button>
                  ))}
                </div>
              </div>
              {onDrawColorChange && (
                <div className="vcm-section">
                  <span className="vcm-title">주석 및 화살표 색상</span>
                  <div className="vcm-color-row">
                    {DRAW_COLOR_PRESETS.map((preset) => (
                      <button
                        key={preset.color}
                        type="button"
                        role="menuitemradio"
                        aria-checked={drawColor === preset.color}
                        aria-label={preset.label}
                        title={preset.label}
                        className={`color-swatch ${drawColor === preset.color ? "selected" : ""}`}
                        onClick={() => {
                          onDrawColorChange(preset.color);
                          setContextMenu(null);
                        }}
                      >
                        <span
                          className="color-dot"
                          style={{ backgroundColor: preset.color }}
                        />
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="vcm-section">
                <span className="vcm-title">
                  영역 선택 방식 (선택 모드 드래그)
                </span>
                <div className="vcm-grid">
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={selectShape === "box"}
                    className={selectShape === "box" ? "selected" : ""}
                    onClick={() => {
                      setSelectShape("box");
                      onToolChange?.("select");
                      setContextMenu(null);
                    }}
                  >
                    사각형 박스 (좌우/우좌)
                  </button>
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={selectShape === "lasso"}
                    className={selectShape === "lasso" ? "selected" : ""}
                    onClick={() => {
                      setSelectShape("lasso");
                      onToolChange?.("select");
                      setContextMenu(null);
                    }}
                  >
                    자유형 올가미 (Alt+드래그)
                  </button>
                </div>
              </div>
              {onMouseProfileChange && (
                <div className="vcm-section">
                  <span className="vcm-title">마우스 조작 방식</span>
                  <div className="vcm-profile-row">
                    {(
                      [
                        ["pacs", "표준 PACS", "우드래그 W/L, 중드래그 이동"],
                        [
                          "ohif_slicer",
                          "OHIF/Slicer",
                          "우드래그 확대, 중드래그 이동",
                        ],
                        [
                          "sectra_radiant",
                          "Sectra/RadiAnt",
                          "중드래그 W/L, 우드래그 확대",
                        ],
                      ] as [MouseProfile, string, string][]
                    ).map(([key, label, tip]) => (
                      <button
                        key={key}
                        type="button"
                        role="menuitemradio"
                        aria-checked={mouseProfile === key}
                        title={tip}
                        className={mouseProfile === key ? "selected" : ""}
                        onClick={() => {
                          onMouseProfileChange(key);
                          setContextMenu(null);
                        }}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {seriesOptions && seriesOptions.length > 1 && onSwitchSeries && (
                <div className="vcm-section">
                  <span className="vcm-title">시리즈 빠른 전환 (RadiAnt)</span>
                  <div className="vcm-series-list">
                    {seriesOptions.slice(0, 6).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        role="menuitem"
                        className={opt.active ? "selected" : ""}
                        onClick={() => {
                          onSwitchSeries(opt.id);
                          setContextMenu(null);
                        }}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>,
            document.body,
          )}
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
      {(annotationsHidden ||
        annotationsLocked ||
        view.shutter ||
        manualSpacingMm ||
        frame.annotations.length > 0 ||
        (frame.drawings?.length ?? 0) > 0 ||
        !["select", "window", "pan", "zoom", "rotate"].includes(tool)) && (
        <div
          className="viewport-status-pills"
          onPointerDown={(e) => e.stopPropagation()}
        >
          {!["select", "window", "pan", "zoom", "rotate"].includes(tool) && (
            <button
              type="button"
              onClick={() => {
                setDraw(null);
                setPenDraft(null);
                setFreehandDraft(null);
                setPolyDraft([]);
                setPolyHover(null);
                setAngleDraft([]);
                setAngleHover(null);
                setQuadDraft([]);
                setQuadHover(null);
                setCircle3Draft([]);
                setCircle3Hover(null);
                setCalibrateDraft(null);
                setCalloutEditor(null);
                onToolChange?.("select");
              }}
            >
              ✕ 명령 취소 (선택 모드 / Esc)
            </button>
          )}
          {(annotationsHidden || allFrameObjects.length > 0) &&
            onToggleAnnotationsHidden && (
            <button
              type="button"
              title={annotationsHidden ? "주석을 다시 표시하면 편집할 수 있습니다." : undefined}
              onClick={() => onToggleAnnotationsHidden()}
            >
              {annotationsHidden
                ? "주석 숨김 중 (편집하려면 다시 표시)"
                : visibleObjectCount > 0
                  ? `주석 잠시 숨기기 (${visibleObjectCount}개)`
                  : `주석 모두 숨김 (${allFrameObjects.length}개)`}
            </button>
          )}
          {annotationsLocked && (
            <button type="button" onClick={() => onToggleAnnotationsLocked?.()}>
              주석 잠금 (해제)
            </button>
          )}
          {view.shutter && (
            <button
              type="button"
              onClick={() => onView({ ...view, shutter: null })}
            >
              셔터 해제
            </button>
          )}
          {manualSpacingMm && (
            <button type="button" onClick={() => onManualSpacingChange?.(null)}>
              수동 보정 {manualSpacingMm}mm/px (해제)
            </button>
          )}
        </div>
      )}
      {hiddenObjects.length > 0 && (
        <details className="hidden-object-list">
          <summary>숨긴 도형 {hiddenObjects.length}개</summary>
          {hiddenObjects.map((o) => (
            <button
              key={o.id}
              type="button"
              onClick={() => restoreSingleHiddenObject(o.id)}
            >
              다시 표시: {o.label || o.id}
            </button>
          ))}
          <button type="button" onClick={restoreAllHiddenObjects}>
            숨긴 도형 모두 표시
          </button>
        </details>
      )}
      {active &&
        frameReady &&
        !annotationsHidden &&
        !contextMenu &&
        !(
          (tool === "polyline" || tool === "polygon") &&
          polyDraft.length > 0
        ) &&
        (multiSelected.length > 1 || selectedAnnotation || selectedDrawing) && (
          <div
            className="selected-object-hud"
            role="status"
            aria-label="선택한 객체 빠른 정보"
            onPointerDown={(e) => e.stopPropagation()}
          >
            {multiSelected.length > 1 ? (
              <>
                <span className="soh-badge">다중 선택</span>
                <strong>{multiSelected.length}개 객체 선택됨</strong>
              </>
            ) : selectedAnnotation ? (
              <>
                <span className="soh-badge">
                  {selectedAnnotation.kind === "line"
                    ? "선/길이"
                    : "사각형 ROI"}
                </span>
                <strong>
                  {selectedAnnotation.measurement.physical_value !== null &&
                  selectedAnnotation.measurement.physical_unit
                    ? `${selectedAnnotation.measurement.physical_value.toFixed(1)} ${selectedAnnotation.measurement.physical_unit}`
                    : manualSpacingMm && manualSpacingMm > 0
                      ? selectedAnnotation.kind === "line"
                        ? `${(selectedAnnotation.measurement.pixel_value * manualSpacingMm).toFixed(1)} mm (수동)`
                        : `${(selectedAnnotation.measurement.pixel_value * manualSpacingMm * manualSpacingMm).toFixed(1)} mm² (수동)`
                      : `${selectedAnnotation.measurement.pixel_value.toFixed(1)} ${selectedAnnotation.measurement.pixel_unit}`}
                </strong>
                <span className="soh-meta">
                  {selectedAnnotation.measurement.physical_value !== null
                    ? `${selectedAnnotation.measurement.pixel_value.toFixed(1)} ${selectedAnnotation.measurement.pixel_unit} (B 검증)`
                    : manualSpacingMm && manualSpacingMm > 0
                      ? `${selectedAnnotation.measurement.pixel_value.toFixed(1)} ${selectedAnnotation.measurement.pixel_unit} · 수동 ${manualSpacingMm}mm/px`
                      : selectedAnnotation.measurement.calibration_reason ||
                        "픽셀 기준"}
                </span>
              </>
            ) : selectedDrawing ? (
              <>
                <span className="soh-badge">
                  {selectedDrawing.kind === "angle"
                    ? "각도"
                    : selectedDrawing.kind === "cobb"
                      ? "Cobb 각도"
                      : selectedDrawing.kind === "ctr"
                        ? "심흉비 CTR"
                        : selectedDrawing.kind === "probe"
                          ? "HU 프로브"
                          : selectedDrawing.kind === "bidirectional"
                            ? "양방향 RECIST"
                            : selectedDrawing.kind === "polygon"
                              ? "다각형 ROI"
                              : selectedDrawing.kind === "freehand_roi"
                                ? "자유 ROI"
                                : selectedDrawing.kind === "polyline"
                                  ? "곡선 길이"
                                  : selectedDrawing.kind === "stamp"
                                    ? "순차 스탬프"
                                    : selectedDrawing.kind === "ref_line"
                                      ? "기준선"
                                      : selectedDrawing.kind === "circle3"
                                        ? "3점 원"
                                        : selectedDrawing.kind === "magic_wand"
                                          ? "매직완드 ROI"
                                          : selectedDrawing.kind === "ellipse"
                                            ? "타원 ROI"
                                            : selectedDrawing.kind === "arrow"
                                              ? "화살표"
                                              : selectedDrawing.kind === "note"
                                                ? "메모"
                                                : "펜"}
                </span>
                <strong>{formatDrawingLabel(selectedDrawing)}</strong>
                {(selectedDrawing.kind === "ellipse" ||
                  selectedDrawing.kind === "polygon" ||
                  selectedDrawing.kind === "freehand_roi" ||
                  selectedDrawing.kind === "magic_wand") &&
                  selectedDrawing.stats && (
                    <span className="soh-meta">
                      Mean {selectedDrawing.stats.mean} / SD{" "}
                      {selectedDrawing.stats.std} (Min{" "}
                      {selectedDrawing.stats.min}, Max{" "}
                      {selectedDrawing.stats.max}, N=
                      {selectedDrawing.stats.count})
                    </span>
                  )}
                {(selectedDrawing.kind === "arrow" ||
                  selectedDrawing.kind === "note") && (
                  <span className="soh-meta">더블클릭으로 바로 수정</span>
                )}
              </>
            ) : null}
            <div className="soh-actions">
              {onVisibilityChange && (
                <button
                  type="button"
                  onClick={() =>
                    changeVisibility(
                      multiSelected.length > 1
                        ? multiSelected
                        : pane.selected
                          ? [pane.selected]
                          : [],
                      true,
                    )
                  }
                >
                  선택 도형 숨기기
                </button>
              )}
              {selectedDrawing &&
                drawingControlPoints(selectedDrawing).length > 0 &&
                multiSelected.length < 2 && (
                  <button
                    type="button"
                    aria-pressed={pointSelectionMode}
                    onClick={() => {
                      setPointSelectionMode((v) => !v);
                      setSelectedControl(null);
                    }}
                  >
                    점 선택 {pointSelectionMode ? "ON" : "OFF"}
                  </button>
                )}
              {selectedControl && (
                <span>{selectedControl.indices.length}개 점 선택됨</span>
              )}
              {tool === "select" &&
                selectedDrawing &&
                (selectedDrawing.kind === "arrow" || selectedDrawing.kind === "pen") &&
                onUpdateDrawing &&
                !annotationsLocked &&
                !pointSelectionMode &&
                multiSelected.length <= 1 &&
                ([
                  ["도형 왼쪽 15°", -15, 1],
                  ["도형 오른쪽 15°", 15, 1],
                  ["도형 확대", 0, 1.1],
                  ["도형 축소", 0, 1 / 1.1],
                ] as const).map(([label, angle, scale]) => (
                  <button key={label} type="button" onClick={() => transformDrawing(selectedDrawing, angle, scale)}>
                    {label}
                  </button>
                ))}

              {selectedDrawing &&
                onUpdateDrawing &&
                multiSelected.length <= 1 && (
                  <div
                    className="soh-colors"
                    role="group"
                    aria-label="선택 객체 색상 변경"
                  >
                    {DRAW_COLOR_PRESETS.map((preset) => (
                      <button
                        key={preset.color}
                        type="button"
                        aria-label={`색상 변경: ${preset.label}`}
                        title={preset.label}
                        className={`color-swatch ${selectedDrawing.color === preset.color ? "selected" : ""}`}
                        onClick={() => {
                          onUpdateDrawing({
                            ...selectedDrawing,
                            color: preset.color,
                          });
                          onDrawColorChange?.(preset.color);
                        }}
                      >
                        <span
                          className="color-dot"
                          style={{ backgroundColor: preset.color }}
                        />
                      </button>
                    ))}
                  </div>
                )}
              {selectedDrawing &&
                (selectedDrawing.kind === "arrow" ||
                  selectedDrawing.kind === "note") &&
                multiSelected.length <= 1 && (
                  <button
                    type="button"
                    className="roi-action"
                    onClick={() => openCalloutEditorFor(selectedDrawing)}
                  >
                    수정
                  </button>
                )}
              {(selectedAnnotation?.kind === "rectangle" ||
                selectedDrawing?.kind === "ellipse" ||
                selectedDrawing?.kind === "polygon" ||
                selectedDrawing?.kind === "freehand_roi" ||
                selectedDrawing?.kind === "magic_wand" ||
                selectedDrawing?.kind === "circle3") &&
                onOpenRoiTools && (
                  <button
                    type="button"
                    className="roi-action"
                    onClick={() => onOpenRoiTools()}
                  >
                    ROI 통계/처리
                  </button>
                )}
              <button
                type="button"
                className="danger"
                disabled={annotationsLocked}
                onClick={() => {
                  if (selectedControl || pointSelectionMode) {
                    const drawing = frame.drawings?.find(
                      (d) => d.id === selectedControl?.id,
                    );
                    if (drawing && selectedControl)
                      deleteControlPoint(drawing, selectedControl.indices);
                    return;
                  }
                  if (multiSelected.length > 1) {
                    onErase?.(multiSelected);
                    setMultiSelected([]);
                    onSelect("");
                  } else {
                    const target =
                      selectedAnnotation?.annotation_id || selectedDrawing?.id;
                    if (target) onErase?.(target);
                  }
                }}
              >
                {selectedControl || pointSelectionMode
                  ? "선택 점 삭제 (Del)"
                  : multiSelected.length > 1
                    ? "모두 삭제 (Del)"
                    : "삭제 (Del)"}
              </button>
              <button
                type="button"
                aria-label="선택 해제"
                onClick={() => {
                  setMultiSelected([]);
                  onSelect("");
                }}
              >
                닫기
              </button>
            </div>
          </div>
        )}
      <div className="frame-control">
        <button
          type="button"
          aria-label={`${pane.id} 이전 프레임`}
          disabled={pane.frame === 0}
          onClick={() => onFrame(pane.frame - 1)}
        >
          ‹
        </button>
        <button
          type="button"
          aria-label={`${pane.id} 다음 프레임`}
          disabled={pane.frame + 1 >= pane.source.frameCount}
          onClick={() => onFrame(pane.frame + 1)}
        >
          ›
        </button>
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
