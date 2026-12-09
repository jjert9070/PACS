import { GeometryEntry } from "../../features/viewer-2d/GeometryEntry";
import { ProcessingPanel } from "../../features/processing/ProcessingPanel";
import { Login } from "../../widgets/login";
import { Help, Profile } from "../../widgets/workstation-dialogs";
import { presets, type Guard, type SeriesData } from "./workstationTypes";
import { assertFrameContext } from "../../entities/report";
import type { FrameContext } from "../../entities";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowLeft,
  ArrowUpRight,
  Camera,
  ChevronDown,
  Circle,
  Compass,
  Contrast,
  Crosshair,
  Download,
  Eraser,
  FileCode2,
  Hand,
  HeartPulse,
  Hexagon,
  LayoutGrid,
  LogOut,
  Maximize,
  MousePointer2,
  MoveHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  PenTool,
  Play,
  Redo2,
  RotateCw,
  Ruler,
  Save,
  ScanLine,
  Search,
  Sparkles,
  Square,
  Star,
  Type,
  Undo2,
  X,
  ZoomIn,
} from "lucide-react";
import { captureElementSnapshot } from "../../entities/measurement/snapshot";
import { download } from "../../shared/lib/download";
import { navigateFrames, sameDicomSource } from "../../features/viewer-2d/frameNavigation";
import { isViewTool } from "../../features/viewer-2d/viewportHelpers";
import {
  exportMeasurementsCsv,
  exportStructuredReportJson,
  hangingProtocolFor,
  parseDicomTags,
  type DicomTagEntry,
} from "../../features/viewer-2d/clinicalTools";
import { COLOR_LUT_PRESETS, computeCircumcircle } from "../../entities/measurement";
import {
  ApiClient,
  ApiError,
  collectPages,
  query,
  segment,
  SelectiveRepeatWindowQueue,
  seriesPath,
} from "../../shared/api";

const rawDicomDownloadWindow = new SelectiveRepeatWindowQueue({
  windowSize: 6,
  minWindowSize: 1,
  maxWindowSize: 20,
  maxRetries: 2,
});
const MAX_RAW_SOURCE_CACHE = 36;
const NATIVE_STACK_PREFETCH_AHEAD = 8;
import { Dialog } from "../../shared/ui";
import { ErrorBoundary } from "../../shared/ui";
import { readSource } from "../../entities/dicom";
import {
  acceptReport,
  annotationSignature,
  computeEllipseMetrics,
  computePolygonMetrics,
  computePolylineLength,
  computeSegmentLength,
  defaultView,
  formatDrawingLabel,
  DraftStore,
  formatMeasurement,
  frameFor,
  id,
  makeRef,
  newFrame,
  paneDirty,
  refKey,
  reportDirty,
  reportRequest,
  reportSignature,
  samePatient,
  splitNote,
} from "../../entities/report";
import { ReportPanel, ReportTemplatePreview } from "../../features/reports/ReportPanel";
import { PaneSourcePicker, SourceThumbnail } from "../../features/viewer-2d/SourcePicker";
import { Administration } from "../../features/admin/Administration";
import { Archive } from "../../features/archive/Archive";
import { Register } from "../../features/archive/Register";
import { prefetchVolumeBundle } from "../../features/viewer-3d/volumeCache";
import {
  isAutoDismissNotice,
  isHelpShortcut,
  resolveShortcutKey,
  resolveVolumeShortcut,
  SHORTCUT_2D_TOOLS,
  VOLUME_PANE_LABELS,
} from "./shortcuts";
import type {
  Annotation,
  DicomSource,
  DrawingOverlay,
  FrameDraft,
  Geometry,
  Instance,
  Pane,
  Point,
  ReportSnapshot,
  ReportState,
  SaveResult,
  Series,
  Session,
  Study,
  Tool,
  View,
} from "../../entities";
import {
  ViewportGroup as Viewport,
  clearViewerMemory,
  type MouseProfile,
} from "../../features/viewer-2d";
import { useViewerOverlays } from "../../features/overlays/useViewerOverlays";
import { Worklist } from "../../features/worklist/Worklist";
import { DentalPanel } from "../../features/dental/DentalPanel";
import { useDental } from "../../features/dental/useDental";
import { clearDentalDrafts } from "../../features/dental/draftStore";
const VolumeView = lazy(() =>
  import("../../features/viewer-3d/VolumeView").then((m) => ({ default: m.VolumeView })),
);

export default function WorkstationPage() {
  const [session, setSession] = useState<Session | null>(null),
    [logoutDraft, setLogoutDraft] = useState<{ uid: string; saved: boolean } | null>(null),
    [notice, setNotice] = useState(""),
    [health, setHealth] = useState("확인 중"),
    [orthanc, setOrthanc] = useState("로그인 후 확인");
  const [study, setStudy] = useState<Study | null>(null),
    [series, setSeries] = useState<SeriesData[]>([]),
    [seriesStatus, setSeriesStatus] = useState(""),
    [panes, setPanes] = useState<(Pane | null)[]>([null, null, null, null]),
    [active, setActive] = useState(0),
    [layout, setLayout] = useState("1x1"),
    [tool, setTool] = useState<Tool>("select"),
    [mprTool, setMprTool] = useState<"window" | "zoom" | "pan">("window"),
    [volumePane, setVolumePane] = useState<0 | 1 | 2 | 3>(3),
    [volumeToolbarHost, setVolumeToolbarHost] = useState<HTMLDivElement | null>(null),
    [volumeTool3D, setVolumeTool3D] = useState<"rotate" | "pan" | "zoom">("rotate"),
    [volumeCommand3D, setVolumeCommand3D] = useState<{
      type: "fit3d" | "reset3d" | "preset3d";
      preset?: "ct_bone" | "ct_soft" | "default";
      nonce: number;
    } | null>(null),
    [mode, setMode] = useState("stack"),
    [volumeReady, setVolumeReady] = useState<{ key: string; mode: "preview" | "vtk" | "fallback" } | null>(null),
    [preferredRightTab, setRightTab] = useState("report"),
    [leftVisible, setLeftVisible] = useState(true),
    [rightVisible, setRightVisible] = useState(true),
    [openToolMenu, setOpenToolMenu] = useState<
      "" | "preset" | "measure" | "draw" | "advanced"
    >(""),
    [paneSync, setPaneSync] = useState(false),
    [annotationsHidden, setAnnotationsHidden] = useState(false),
    [annotationsLocked, setAnnotationsLocked] = useState(false),
    [stampMode, setStampMode] = useState<"spine" | "lesion">("spine"),
    [magicWandTolerance, setMagicWandTolerance] = useState(40),
    [manualSpacingBySeries, setManualSpacingBySeries] = useState<
      Record<string, number>
    >({}),
    [segBrushRadius, setSegBrushRadius] = useState(8),
    [segBrushErase, setSegBrushErase] = useState(false),
    [segThresholdRange, setSegThresholdRange] = useState<
      [number, number] | null
    >(null),
    [segMasksBySeries, setSegMasksBySeries] = useState<
      Record<string, Record<number, Uint8Array>>
    >({}),
    [segVersion, setSegVersion] = useState(0),
    [volumeResetNonce, setVolumeResetNonce] = useState(0),
    [mouseProfile, setMouseProfile] = useState<MouseProfile>(() => {
      try {
        const saved = localStorage.getItem("pacs_mouse_profile");
        if (
          saved === "pacs" ||
          saved === "ohif_slicer" ||
          saved === "sectra_radiant"
        )
          return saved;
      } catch {
        /* ignore */
      }
      return "pacs";
    }),
    [drawColor, setDrawColor] = useState<string>(() => {
      try {
        const saved = localStorage.getItem("pacs_draw_color");
        if (saved && /^#[0-9a-fA-F]{6}$/.test(saved)) return saved;
      } catch {
        /* ignore */
      }
      return "#f43f5e";
    }),
    [overlays, setOverlays] = useState(true),
    [scoutEnabled, setScoutEnabled] = useState(true),
    [cine, setCine] = useState(false),
    [linked, setLinked] = useState(false);
  const [dicomTags, setDicomTags] = useState<DicomTagEntry[]>([]),
    [tagFilter, setTagFilter] = useState(""),
    [keyOnly, setKeyOnly] = useState(false),
    [pdfPreview, setPdfPreview] = useState<{
      url: string;
      filename: string;
      blob: Blob;
    } | null>(null);
  const pdfIframeRef = useRef<HTMLIFrameElement>(null);
  const undoStack = useRef<
      Record<string, { annotations: Annotation[]; drawings: DrawingOverlay[] }[]>
    >({}),
    redoStack = useRef<
      Record<string, { annotations: Annotation[]; drawings: DrawingOverlay[] }[]>
    >({});
  const [dialog, setDialog] = useState(""),
    [openMenu, setOpenMenu] = useState(""),
    [adminTab, setAdminTab] = useState("audit"),
    [guard, setGuard] = useState<Guard | null>(null),
    [busy, setBusy] = useState(""),
    [refresh, setRefresh] = useState(0),
    [reportBusy, setReportBusy] = useState(false),
    [profile, setProfile] = useState<any>(null),
    [profileRef, setProfileRef] = useState(""),
    [prior, setPrior] = useState<Study[] | null>(null),
    [filterModality, setFilterModality] = useState(""),
    [storageWarning, setStorageWarning] = useState("");
  const store = useRef(new DraftStore()),
    stageRef = useRef<HTMLElement>(null),
    state = useRef({ session, panes, active, study });
  state.current = { session, panes, active, study };
  const generations = useRef([0, 0, 0, 0]),
    studyEpoch = useRef(0),
    localEpoch = useRef(0),
    retryOpen = useRef<null | (() => void)>(null);
  const apiRef = useRef<ApiClient | null>(null);
  const contextAttempts = useRef(new Set<string>());
  const profileRequest = useRef(0);
  const [role, setRole] = useState("조회 중");
  if (!apiRef.current)
    apiRef.current = new ApiClient(() => {
      // QA fix (F2): an expired session clears viewer caches like a logout.
      rawSourceCacheRef.current.clear();
      rawSourceInFlightRef.current.clear();
      window.dispatchEvent(new Event("pacs:clear-caches"));
      const draftsSaved = persistDrafts();
      localEpoch.current++;
      studyEpoch.current++;
      generations.current = generations.current.map((n) => n + 1);
      setSession(null);
      setPanes([null, null, null, null]);
      setStudy(null);
      setSeries([]);
      setDialog("");
      setGuard(null);
      setBusy("");
      setReportBusy(false);
      setCine(false);
      setPrior(null);
      retryOpen.current = null;
      setNotice(
        draftsSaved
          ? "로그인이 만료됐습니다. 다시 로그인하세요."
          : "로그인이 만료됐습니다. 기기에 저장하지 못한 초안이 있습니다. 다시 로그인한 뒤 저장 상태를 확인하세요.",
      );
    });
  const api = apiRef.current,
    pane = panes[active],
    frame = pane?.frames[pane.frame],
    dirty = panes.some(paneDirty),
    count = layout === "2x2" ? 4 : layout === "1x2" ? 2 : 1;
  const volumeKey = mode === "volume" && pane
    ? `${active}:${pane.generation}:${pane.source.hash}`
    : null;
  const volumeMode = volumeReady?.key === volumeKey ? volumeReady.mode : undefined;
  const volumeVisible = Boolean(volumeMode);
  const centerReader = useRef<(() => Point | null) | null>(null);
  const volumeEntry = useRef<{ frame: number; pixel: Point | null } | null>(null);
  const volumeSlice = useRef<{ key: string; instance: Instance; frame: number; pixel: Point } | null>(null);
  const [nativeStack, setNativeStack] = useState<{ seriesKey: string; instances: Instance[] | null } | null>(null);
  const [stackFocus, setStackFocus] = useState<{ index: number; sopUid: string; frame: number; pixel: Point } | null>(null);
  const onVolumeSlice = useCallback((instance: Instance, frame: number, pixel: Point) => {
    if (volumeKey) volumeSlice.current = { key: volumeKey, instance, frame, pixel };
  }, [volumeKey]);
  const onVolumeReady = useCallback((readyMode: "preview" | "vtk" | "fallback") => {
    if (volumeKey) setVolumeReady({ key: volumeKey, mode: readyMode });
  }, [volumeKey]);
  useEffect(() => {
    if (!volumeKey) setVolumeReady(null);
  }, [volumeKey]);
  const hasLinkSource = Boolean(pane && panes.some(
    (item, index) => index !== active && index < count && item && sameDicomSource(item.source, pane.source),
  ));
  const dental = useDental(
    api,
    session?.uid ?? null,
    pane?.source ?? null,
    mode === "volume" && (volumeMode === "vtk" || volumeMode === "fallback"),
  );
  const rightTab = preferredRightTab === "dental" && !dental.available ? "report" : preferredRightTab;
  const activeSource = pane?.source;
  const selectedSeries = series.find((item) => item.series.series_id === activeSource?.series.series_id);
  const importPath = activeSource ? seriesPath(activeSource.study.study_id, activeSource.series.series_id)
    + "/import-manifest" + query({ issuer: activeSource.study.issuer, patient_id: activeSource.study.patient_id }) : "";
  const [importProgress, setImportProgress] = useState<
    { path: string; saved: number; total: number } | { path: string; error: string } | null
  >(null);
  const [importCheckAttempt, setImportCheckAttempt] = useState(0);
  useEffect(() => {
    setImportProgress(null);
    if (!importPath) return;
    const request = new AbortController();
    api.get<{ total: number; received: string[] } | null>(importPath, true, request.signal)
      .then((progress) => {
        if (!request.signal.aborted) setImportProgress({ path: importPath, saved: progress?.received?.length ?? 0,
          total: progress?.total ?? 0 });
      })
      .catch((error: unknown) => {
        if (!request.signal.aborted) setImportProgress({
          path: importPath,
          error: error instanceof ApiError ? error.message : "연결 상태를 확인하세요.",
        });
      });
    return () => request.abort();
  }, [api, importPath, selectedSeries, importCheckAttempt]);
  const currentImport = importProgress?.path === importPath ? importProgress : null;
  const partialImport = currentImport && "saved" in currentImport && currentImport.saved < currentImport.total
    ? currentImport : null;
  const importError = currentImport && "error" in currentImport ? currentImport.error : null;
  const importUnverified = Boolean(importPath && (!currentImport || importError));
  const isNativeSeries = activeSource?.frameCount === 1 && Boolean(
    selectedSeries && (selectedSeries.instances.length > 1 || selectedSeries.next),
  );
  const nativeKey = isNativeSeries ? JSON.stringify([
    dental.seriesKey, selectedSeries?.instances.map((item) => item.original_key), selectedSeries?.next,
  ]) : "";
  const indexedStack = nativeStack?.seriesKey === nativeKey ? nativeStack.instances : null;
  const stackOrderFailed = nativeStack?.seriesKey === nativeKey && nativeStack.instances === null;
  const nativePath = activeSource && nativeKey ? seriesPath(activeSource.study.study_id, activeSource.series.series_id)
    + "/stack-order" + query({ issuer: activeSource.study.issuer, patient_id: activeSource.study.patient_id }) : "";
  useEffect(() => {
    if (!nativePath || nativeStack?.seriesKey === nativeKey) return;
    const request = new AbortController();
    api.get<{ instances: Instance[] }>(nativePath, true, request.signal)
      .then(({ instances }) => {
        if (!request.signal.aborted) setNativeStack({ seriesKey: nativeKey, instances });
      })
      .catch(() => {
        if (!request.signal.aborted) setNativeStack({ seriesKey: nativeKey, instances: null });
      });
    return () => request.abort();
  }, [api, nativePath, nativeKey, nativeStack?.seriesKey]);
  const rawSourceCacheRef = useRef<Map<string, DicomSource>>(new Map());
  const rawSourceInFlightRef = useRef<Map<string, Promise<DicomSource>>>(new Map());
  const rawSourceKey = (
    selected: Study,
    s: Series,
    inst: Instance,
  ) =>
    `${selected.issuer}|${selected.patient_id}|${selected.study_id}|${s.series_id}|${inst.sop_uid}`;
  const rememberRawSource = (key: string, source: DicomSource) => {
    if (source.frameCount !== 1) return;
    const cache = rawSourceCacheRef.current;
    cache.delete(key);
    cache.set(key, source);
    while (cache.size > MAX_RAW_SOURCE_CACHE) {
      const oldestKey = cache.keys().next().value;
      if (oldestKey === undefined || oldestKey === key) break;
      cache.delete(oldestKey);
    }
  };
  const fetchRawSource = (
    selected: Study,
    s: Series,
    inst: Instance,
    signal?: AbortSignal,
  ): Promise<DicomSource> => {
    const key = rawSourceKey(selected, s, inst);
    const cached = rawSourceCacheRef.current.get(key);
    if (cached) {
      rawSourceCacheRef.current.delete(key);
      rawSourceCacheRef.current.set(key, cached);
      return Promise.resolve(cached);
    }
    const pending = rawSourceInFlightRef.current.get(key);
    if (pending) return pending;
    const promise = rawDicomDownloadWindow
      .enqueue(
        () =>
          api.binary(
            seriesPath(selected.study_id, s.series_id) +
              `/instances/${segment(inst.sop_uid)}/raw` +
              query({
                issuer: selected.issuer,
                patient_id: selected.patient_id,
              }),
            undefined,
            signal,
          ),
        signal,
      )
      .then((result) =>
        readSource(
          result.blob,
          selected,
          s,
          inst,
          result.headers.get("X-PACS-Source-SHA256"),
        ),
      )
      .then((source) => {
        rememberRawSource(key, source);
        return source;
      })
      .finally(() => {
        rawSourceInFlightRef.current.delete(key);
      });
    rawSourceInFlightRef.current.set(key, promise);
    return promise;
  };
  const currentNativeSlice = indexedStack?.findIndex((item) => item.sop_uid === pane?.source.instance.sop_uid) ?? -1;
  useEffect(() => {
    if (!indexedStack || currentNativeSlice < 0 || !pane || pane.source.frameCount !== 1) return;
    const { study: st, series: ser } = pane.source;
    const controller = new AbortController();
    const offsets = [
      ...Array.from({ length: NATIVE_STACK_PREFETCH_AHEAD }, (_, i) => i + 1),
      -1,
      -2,
    ];
    for (const offset of offsets) {
      const target = indexedStack[currentNativeSlice + offset];
      if (!target) continue;
      const key = rawSourceKey(st, ser, target);
      if (rawSourceCacheRef.current.has(key) || rawSourceInFlightRef.current.has(key)) continue;
      void fetchRawSource(st, ser, target, controller.signal).catch(() => {});
    }
    return () => controller.abort();
  }, [indexedStack, currentNativeSlice, pane?.source.study.study_id, pane?.source.series.series_id, pane?.source.frameCount]);
  // Silently pre-warm the 3D/MPR vtk-bundle in the background while viewing a multi-frame/multi-slice study in 2D.
  useEffect(() => {
    if (mode !== "stack" || !pane || importUnverified || partialImport) return;
    const isMultiSlice =
      pane.source.frameCount > 1 || (indexedStack?.length ?? 0) > 2;
    if (!isMultiSlice) return;
    const timer = window.setTimeout(() => {
      prefetchVolumeBundle(api, pane.source, indexedStack);
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [
    api,
    mode,
    pane?.source.study.study_id,
    pane?.source.series.series_id,
    pane?.source.frameCount,
    indexedStack?.length,
    importUnverified,
    partialImport,
  ]);
  function stepNativeStack(direction: number) {
    const item = indexedStack?.[currentNativeSlice + direction];
    if (!item || !pane) return;
    const { study, series } = pane.source;
    protect("다음 슬라이스로 이동할까요?", () =>
      void openImage(study, series, item, active, undefined, { frame: 0, view: frame?.view }),
    active);
  }
  function openVolume() {
    if (!pane || mode === "volume" || importUnverified || partialImport) return;
    volumeEntry.current = { frame: pane.frame, pixel: centerReader.current?.() ?? null };
    volumeSlice.current = null;
    dental.clearTarget();
    setCine(false);
    setOpenToolMenu("");
    setMode("volume");
  }
  function returnToStack() {
    const slice = volumeSlice.current;
    if (pane && slice && slice.key === volumeKey) {
      const applyFocus = () => {
        const last = volumeEntry.current?.pixel;
        if (!last || last.some((value, axis) => Math.abs(value - slice.pixel[axis]) > 0.5))
          setStackFocus({ index: active, sopUid: slice.instance.sop_uid, frame: slice.frame, pixel: slice.pixel });
      };
      if (slice.instance.sop_uid !== pane.source.instance.sop_uid) {
        const { study, series } = pane.source;
        protect("MPR에서 선택한 원본으로 이동할까요?", () => {
          applyFocus();
          void openImage(study, series, slice.instance, active, undefined, { frame: slice.frame, view: frame?.view });
        },
        active);
        return;
      }
      applyFocus();
      if (slice.frame !== pane.frame) frameChange(active, slice.frame);
    }
    setMode("stack");
  }
  function selectTool(next: Tool) {
    if (next !== "select" && !isViewTool(next) && annotationsHidden) {
      // Drawing needs the overlay back, but the user asked to keep the existing marks out of sight:
      // move them to the per-object hidden list (restorable from "숨긴 도형") and lift the bulk hide.
      setPanes((old) =>
        old.map((p) =>
          p
            ? {
                ...p,
                frames: Object.fromEntries(
                  Object.entries(p.frames).map(([index, f]) => [
                    index,
                    {
                      ...f,
                      hiddenObjectIds: [
                        ...new Set([
                          ...(f.hiddenObjectIds ?? []),
                          ...f.annotations.map((a) => a.annotation_id),
                          ...(f.drawings ?? []).map((d) => d.id),
                        ]),
                      ],
                    },
                  ]),
                ),
              }
            : p,
        ),
      );
      setAnnotationsHidden(false);
    }
    setTool(next);
  }
  function toggleAnnotations() {
    if (!annotationsHidden && !isViewTool(tool)) setTool("select");
    setAnnotationsHidden(!annotationsHidden);
  }
  function fail(error: unknown) {
    if (
      (error as Error).name === "AbortError" ||
      (error instanceof ApiError && error.status === 401 && !api.getSession())
    )
      return;
    const detailMsg =
      error instanceof ApiError &&
      typeof error.payload?.message === "string" &&
      error.payload.message.trim()
        ? error.payload.message.trim()
        : "";
    setNotice(detailMsg || (error as Error).message || "작업에 실패했습니다.");
  }
  function persistDrafts() {
    let saved = true;
    for (const p of state.current.panes)
      if (p)
        for (const f of Object.values(p.frames))
          if (!store.current.save(f.ref, f.report, f.annotations, f.baseline, f))
            saved = false;
    return saved;
  }
  useEffect(() => {
    if (!session) clearViewerMemory();
  }, [session]);
  useEffect(() => {
    for (const p of panes)
      if (p)
        for (const f of Object.values(p.frames))
          if (
            !store.current.save(f.ref, f.report, f.annotations, f.baseline, f)
          )
            setStorageWarning(
              "이 기기의 초안 자동 저장에 실패했습니다. 창을 닫기 전 서버 저장을 확인하세요.",
            );
  }, [panes]);
  useEffect(() => {
    const before = (e: BeforeUnloadEvent) => {
      if (state.current.panes.some(paneDirty)) {
        persistDrafts();
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", before);
    return () => window.removeEventListener("beforeunload", before);
  }, []);
  useEffect(() => {
    let cancelled = false;
    api
      .get<any>("/health", false)
      .then((data) => {
        if (!cancelled)
          setHealth(data.status === "ok" ? "200 정상" : "응답 확인 필요");
      })
      .catch(() => {
        if (!cancelled) setHealth("연결 실패");
      });
    return () => {
      cancelled = true;
    };
  }, [session, refresh]);
  useEffect(() => {
    if (!session) {
      setOrthanc("로그인 후 확인");
      return;
    }
    let cancelled = false;
    api
      .get<any>("/dicomweb/status")
      .then((data) => {
        if (!cancelled) setOrthanc(data.ready ? "Online" : "연결 확인 필요");
      })
      .catch((error) => {
        if (!cancelled)
          setOrthanc(
            error instanceof ApiError ? `HTTP ${error.status}` : "연결 실패",
          );
      });
    return () => {
      cancelled = true;
    };
  }, [session, refresh]);
  function protect(
    title: string,
    run: () => void,
    scope: "all" | number = "all",
  ) {
    const changed =
      scope === "all"
        ? state.current.panes.some(paneDirty)
        : paneDirty(state.current.panes[scope]);
    if (changed)
      setGuard({
        title,
        message:
          "미저장 보고서 또는 주석이 있습니다. 전환하면 현재 작업 공간을 닫습니다. 초안은 이 기기에 보존됩니다.",
        run,
      });
    else run();
  }
  const updateFrame = useCallback((key: string, update: (frame: FrameDraft) => FrameDraft) => {
    setPanes((old) =>
      old.map((p) => {
        if (!p) return p;
        let changed = false;
        const frames = { ...p.frames };
        for (const [n, f] of Object.entries(frames))
          if (refKey(f.ref) === key) {
            frames[Number(n)] = update(f);
            changed = true;
          }
        return changed ? { ...p, frames } : p;
      }),
    );
  }, []);
  const { overlaySyncState, syncOverlaysToCloud } = useViewerOverlays(
    api, session, frame?.ref, updateFrame,
  );
  useEffect(() => {
    for (const p of panes) {
      if (!p) continue;
      const f = p.frames[p.frame];
      if (f.context) continue;
      const key = refKey(f.ref),
        requestKey = key + ":" + p.id + ":" + p.generation;
      if (contextAttempts.current.has(requestKey)) continue;
      contextAttempts.current.add(requestKey);
      const src = p.source;
      api
        .get<FrameContext>(
          seriesPath(src.study.study_id, src.series.series_id) +
            `/instances/${segment(src.instance.sop_uid)}/frames/${p.frame}/context` +
            query({
              issuer: src.study.issuer,
              patient_id: src.study.patient_id,
            }),
        )
        .then((context) => {
          assertFrameContext(f.ref, context);
          if (context.frame_count !== src.frameCount)
            throw new Error("프레임 수가 원본과 다릅니다.");
          updateFrame(key, (current) => ({
            ...current,
            ref: context.source_ref,
            context,
          }));
        })
        .catch((error) => {
          fail(error);
          if (error.name !== "AbortError")
            retryOpen.current = () => {
              contextAttempts.current.delete(requestKey);
              setPanes((old) =>
                old.map((item) =>
                  item && item.id === p.id
                    ? { ...item, generation: item.generation + 1 }
                    : item,
                ),
              );
            };
        });
    }
  }, [panes]);
  useEffect(() => {
    if (!session) {
      setRole("로그인 필요");
      return;
    }
    let cancelled = false;
    api
      .get<{ uid: string; role: string }>("/auth/me")
      .then((me) => {
        if (me.uid !== session.uid)
          throw new Error("인증된 사용자와 세션 정보가 다릅니다.");
        if (!cancelled)
          setRole(
            ["viewer", "reviewer", "admin"].includes(me.role)
              ? me.role
              : "미확인",
          );
      })
      .catch((error) => {
        if (!cancelled) fail(error);
      });
    return () => {
      cancelled = true;
    };
  }, [session, refresh]);
  function viewChange(next: View) {
    if (!frame || !pane) return;
    const index = active;
    setPanes((old) =>
      old.map((p, i) => {
        if (!p) return p;
        if (i === index) {
          return {
            ...p,
            viewRevision: p.viewRevision + 1,
            frames: {
              ...p.frames,
              [p.frame]: { ...p.frames[p.frame], view: next },
            },
          };
        }
        if (paneSync && sameDicomSource(p.source, pane.source)) {
          const curF = p.frames[p.frame];
          if (!curF) return p;
          return {
            ...p,
            viewRevision: p.viewRevision + 1,
            frames: {
              ...p.frames,
              [p.frame]: {
                ...curF,
                view: {
                  ...curF.view,
                  zoom: next.zoom,
                  pan: next.pan,
                  center: next.center,
                  width: next.width,
                  invert: next.invert,
                  lut: next.lut,
                },
              },
            },
          };
        }
        return p;
      }),
    );
  }
  function reset() {
    viewChange(defaultView());
    if (mode === "volume") setVolumeResetNonce((n) => n + 1);
    setNotice("보기만 초기화했습니다. 주석과 보고서 초안은 유지됩니다.");
  }
  function frameChange(index: number, n: number) {
    const current = state.current.panes[index],
      owner = state.current.session;
    if (!current || !owner || n < 0 || n >= current.source.frameCount) return;
    setCine(false);
    setPanes((old) =>
      navigateFrames(old, index, n, linked || paneSync, (p, targetFrame) =>
        store.current.restoreFrame(
          frameFor(p, targetFrame, owner.uid, __PACS_PROJECT_ID__),
        ),
      ),
    );
  }
  const renderedFrameRef = useRef<
    Record<number, { hash: string; frame: number; at: number }>
  >({});
  useEffect(() => {
    if (!cine || !pane) return;
    let lastAdvanceAt = Date.now();
    const interval = setInterval(() => {
      const p = state.current.panes[active];
      if (!p) return;
      const rendered = renderedFrameRef.current[active];
      const currentReady =
        rendered &&
        rendered.hash === p.source.hash &&
        rendered.frame === p.frame;
      if (!currentReady && Date.now() - lastAdvanceAt < 4000) return;
      lastAdvanceAt = Date.now();
      const next = (p.frame + 1) % p.source.frameCount;
      const owner = state.current.session;
      if (!owner) return;
      setPanes((old) =>
        navigateFrames(old, active, next, false, (item, targetFrame) =>
          store.current.restoreFrame(
            frameFor(item, targetFrame, owner.uid, __PACS_PROJECT_ID__),
          ),
        ),
      );
    }, 250);
    return () => clearInterval(interval);
  }, [cine, active, pane?.source.hash]);
  function clearWorkspace() {
    rawSourceCacheRef.current.clear();
    rawSourceInFlightRef.current.clear();
    window.dispatchEvent(new Event("pacs:clear-caches"));
    setStackFocus(null);
    setNativeStack(null);
    profileRequest.current++;
    contextAttempts.current.clear();
    retryOpen.current = null;
    const draftsSaved = persistDrafts();
    localEpoch.current++;
    studyEpoch.current++;
    generations.current = generations.current.map((n) => n + 1);
    setPanes([null, null, null, null]);
    setSeries([]);
    setStudy(null);
    setMode("stack");
    setCine(false);
    setLinked(false);
    setPaneSync(false);
    setPrior(null);
    setProfile(null);
    setActive(0);
    setBusy("");
    setReportBusy(false);
    return draftsSaved;
  }
  function logout() {
    const owner = state.current.session;
    const hadDrafts = state.current.panes.some(paneDirty) || dental.hasDrafts();
    const dentalSaved = !dental.storageFailed;
    api.setSession(null);
    const draftsSaved = clearWorkspace() && dentalSaved;
    state.current.session = null;
    setSession(null);
    setDialog("");
    setGuard(null);
    setOpenMenu("");
    if (owner && hadDrafts) setLogoutDraft({ uid: owner.uid, saved: draftsSaved });
    else if (owner) store.current.clearOwner(__PACS_PROJECT_ID__, owner.uid);
    setNotice(hadDrafts && !draftsSaved
      ? "로그아웃했습니다. 기기에 저장하지 못한 초안이 있습니다."
      : "로그아웃했습니다.");
  }
  async function loadStudy(selected: Study, preferred?: DicomSource) {
    clearWorkspace();
    setStudy(selected);
    setSeriesStatus("loading");
    setNotice("");
    const epoch = ++studyEpoch.current;
    try {
      const rows = await collectPages<Series>(async (token) => {
        const result = await api.get<any>(
          `/studies/${segment(selected.study_id)}/series` +
            query({ page_token: token }),
        );
        return { items: result.series, next: result.next_page_token || "" };
      });
      if (epoch !== studyEpoch.current) return;
      setSeries(
        rows.map((s) => ({
          series: s,
          instances: [],
          next: "",
          error: "",
          busy: false,
        })),
      );
      setSeriesStatus("ready");
      if (preferred) {
        const matching = rows.find(
          (s) => s.series_id === preferred.series.series_id,
        );
        if (!matching)
          throw new Error(
            "가져온 원본의 시리즈를 현재 검사에서 찾지 못했습니다.",
          );
        await loadInstances(matching, selected, false, epoch);
        if (epoch === studyEpoch.current)
          await openImage(selected, matching, preferred.instance, 0, preferred);
      } else if (rows.length)
        await loadInstances(rows[0], selected, true, epoch);
    } catch (error) {
      if (epoch === studyEpoch.current) {
        setSeriesStatus("failed");
        fail(error);
      }
    }
  }
  async function loadInstances(
    s: Series,
    selected: Study,
    auto = false,
    epoch = studyEpoch.current,
    token = "",
  ) {
    setSeries((old) =>
      old.map((item) =>
        item.series.series_id === s.series_id
          ? { ...item, busy: true, error: "" }
          : item,
      ),
    );
    try {
      const result = await api.get<any>(
        seriesPath(selected.study_id, s.series_id) +
          "/instances" +
          query({ page_token: token }),
      );
      if (epoch !== studyEpoch.current) return;
      setSeries((old) =>
        old.map((item) =>
          item.series.series_id === s.series_id
            ? {
                ...item,
                busy: false,
                instances: token
                  ? [...item.instances, ...result.instances]
                  : result.instances,
                next: result.next_page_token || "",
                error:
                  result.instances.length || token
                    ? ""
                    : "검사에 연결된 영상이 없습니다.",
              }
            : item,
        ),
      );
      if (auto && result.instances.length)
        await openImage(selected, s, result.instances[0], 0);
    } catch (error) {
      if (epoch === studyEpoch.current)
        setSeries((old) =>
          old.map((item) =>
            item.series.series_id === s.series_id
              ? { ...item, busy: false, error: (error as Error).message }
              : item,
          ),
        );
    }
  }
  async function openImage(
    selected: Study,
    s: Series,
    instance: Instance,
    index: number,
    providedSource?: DicomSource,
    stackPosition?: { frame: number; view?: View },
  ) {
    const owner = state.current.session;
    if (!owner) return;
    const other = state.current.panes.find((p, i) => p && i !== index);
    if (
      other &&
      (other.source.study.issuer !== selected.issuer ||
        other.source.study.patient_id !== selected.patient_id)
    ) {
      setNotice(
        "다른 환자의 비교를 거절했습니다. 발급 주체와 환자 ID가 모두 같아야 합니다.",
      );
      return;
    }
    const generation = ++generations.current[index],
      epoch = localEpoch.current;
    setCine(false);
    setMode("stack");
    setActive(index);
    setPanes((old) => old.map((p, i) => (i === index ? null : p)));
    setBusy(`영상 ${index + 1} · 원본 수신 및 검증 중…`);
    setNotice("");
    retryOpen.current = () => void openImage(selected, s, instance, index, providedSource, stackPosition);
    try {
      const source =
        providedSource ||
        (await fetchRawSource(selected, s, instance));
      if (
        epoch !== localEpoch.current ||
        generation !== generations.current[index]
      )
        return;
      const start = stackPosition?.frame ?? 0;
      if (start < 0 || start >= source.frameCount) throw new Error("선택한 MPR 원본 프레임을 열 수 없습니다.");
      const f = newFrame(makeRef(source, owner.uid, __PACS_PROJECT_ID__, start)),
        cached = store.current.load(f.ref);
      const restored = store.current.restoreFrame(f);
      const p: Pane = {
        id: `pane-${index}`,
        source,
        frame: start,
        frames: { [start]: stackPosition?.view ? { ...restored, view: structuredClone(stackPosition.view) } : restored },
        selected: null,
        error: null,
        viewRevision: 0,
        generation,
      };
      setPanes((old) => old.map((item, i) => (i === index ? p : item)));
      if (cached)
        setNotice("현재 계정·검사·원본 프레임의 기기 초안을 복구했습니다.");
      retryOpen.current = null;
    } catch (error) {
      if (
        epoch === localEpoch.current &&
        generation === generations.current[index]
      )
        fail(error);
    } finally {
      if (
        epoch === localEpoch.current &&
        generation === generations.current[index]
      )
        setBusy("");
    }
  }
  function chooseInstance(s: Series, i: Instance, index = active) {
    if (!study) return;
    if (
      mode === "volume" &&
      panes[index]?.source.instance.sop_uid === i.sop_uid
    ) {
      returnToStack();
      return;
    }
    protect(
      "영상을 교체할까요?",
      () => void openImage(study, s, i, index),
      index,
    );
  }
  async function measure(
    geometry: Geometry,
    isProfile: boolean,
    selectedRef = frame?.ref,
  ) {
    if (!frame || !selectedRef) return;
    const key = refKey(selectedRef),
      ref = structuredClone(selectedRef),
      serial = isProfile ? ++profileRequest.current : 0;
    if (isProfile) {
      setProfile(null);
      setProfileRef(key);
    }
    try {
      const result = await api.post<any>(
        isProfile ? "/measurements/line-profile" : "/measurements/evaluate",
        { source_ref: ref, geometry },
      );
      if (isProfile) {
        if (serial !== profileRequest.current) return;
        if (
          !state.current.panes.some(
            (p) =>
              p && Object.values(p.frames).some((f) => refKey(f.ref) === key),
          )
        )
          return;
        setProfile(result);
        setProfileRef(key);
        setRightTab("measure");
      } else {
        const annotation = {
          ...geometry,
          schema: "pacs_annotation_v1",
          annotation_id: id(),
          source_ref: ref,
          label: geometry.kind === "line" ? "길이" : "사각형 ROI",
          calibration: result.calibration,
          measurement: result.measurement,
        } as Annotation;
        pushHistory(frame);
        updateFrame(key, (f) => ({
          ...f,
          annotations: [...f.annotations, annotation],
        }));
      }
    } catch (error) {
      fail(error);
    }
  }
  async function updateAnnotation(
    annotationId: string,
    geometry: Geometry,
    selectedRef = frame?.ref,
  ) {
    if (!frame || !selectedRef) return;
    if (annotationsLocked) {
      setNotice("주석 잠금 상태입니다. 수정하려면 잠금을 해제하세요.");
      return;
    }
    const key = refKey(selectedRef),
      ref = structuredClone(selectedRef);
    try {
      const result = await api.post<any>("/measurements/evaluate", {
        source_ref: ref,
        geometry,
      });
      pushHistory(frame);
      updateFrame(key, (f) => ({
        ...f,
        annotations: f.annotations.map((existing) =>
          existing.annotation_id === annotationId
            ? ({
                ...geometry,
                schema: "pacs_annotation_v1",
                annotation_id: existing.annotation_id,
                source_ref: ref,
                label: existing.label,
                calibration: result.calibration,
                measurement: result.measurement,
              } as Annotation)
            : existing,
        ),
      }));
    } catch (error) {
      fail(error);
    }
  }
  function pushHistory(target: FrameDraft) {
    const k = refKey(target.ref);
    const list = undoStack.current[k] || [];
    undoStack.current[k] = [
      ...list.slice(-24),
      {
        annotations: structuredClone(target.annotations),
        drawings: structuredClone(target.drawings || []),
      },
    ];
    redoStack.current[k] = [];
  }
  function undoFrame() {
    if (!frame) return;
    const k = refKey(frame.ref);
    const list = undoStack.current[k];
    if (!list?.length) return;
    const prev = list.pop()!;
    redoStack.current[k] = [
      ...(redoStack.current[k] || []).slice(-24),
      {
        annotations: structuredClone(frame.annotations),
        drawings: structuredClone(frame.drawings || []),
      },
    ];
    updateFrame(k, (f) => ({
      ...f,
      annotations: prev.annotations,
      drawings: prev.drawings,
    }));
    void syncOverlaysToCloud(frame.ref, prev.drawings, Boolean(frame.keyImage));
  }
  function redoFrame() {
    if (!frame) return;
    const k = refKey(frame.ref);
    const list = redoStack.current[k];
    if (!list?.length) return;
    const next = list.pop()!;
    undoStack.current[k] = [
      ...(undoStack.current[k] || []).slice(-24),
      {
        annotations: structuredClone(frame.annotations),
        drawings: structuredClone(frame.drawings || []),
      },
    ];
    updateFrame(k, (f) => ({
      ...f,
      annotations: next.annotations,
      drawings: next.drawings,
    }));
    void syncOverlaysToCloud(frame.ref, next.drawings, Boolean(frame.keyImage));
  }
  function addDrawing(drawing: DrawingOverlay) {
    if (!frame) return;
    pushHistory(frame);
    const nextDrawings = [...(frame.drawings || []), drawing];
    updateFrame(refKey(frame.ref), (f) => ({
      ...f,
      drawings: nextDrawings,
    }));
    void syncOverlaysToCloud(frame.ref, nextDrawings, Boolean(frame.keyImage));
  }
  function updateDrawing(drawing: DrawingOverlay) {
    if (!frame) return;
    pushHistory(frame);
    const nextDrawings = (frame.drawings || []).map((d) =>
      d.id === drawing.id ? drawing : d,
    );
    updateFrame(refKey(frame.ref), (f) => ({
      ...f,
      drawings: nextDrawings,
    }));
    void syncOverlaysToCloud(frame.ref, nextDrawings, Boolean(frame.keyImage));
  }
  function eraseById(targetIds: string | string[]) {
    if (!frame) return;
    const ids = Array.isArray(targetIds) ? targetIds : [targetIds];
    if (ids.length === 0) return;
    if (annotationsLocked) {
      setNotice("주석 잠금 상태입니다. 삭제하려면 잠금을 해제하세요.");
      return;
    }
    const idSet = new Set(ids);
    pushHistory(frame);
    const nextDrawings = (frame.drawings || []).filter(
      (d) => !idSet.has(d.id),
    );
    updateFrame(refKey(frame.ref), (f) => ({
      ...f,
      annotations: f.annotations.filter((a) => !idSet.has(a.annotation_id)),
      drawings: (f.drawings || []).filter((d) => !idSet.has(d.id)),
    }));
    void syncOverlaysToCloud(frame.ref, nextDrawings, Boolean(frame.keyImage));
    setPanes((old) =>
      old.map((p, i) =>
        p && i === active && p.selected && idSet.has(p.selected)
          ? { ...p, selected: null }
          : p,
      ),
    );
  }
  function removeAnnotation() {
    if (!pane || !frame || !pane.selected || annotationsHidden) return;
    eraseById(pane.selected);
  }
  function toggleKeyImage() {
    if (!frame) return;
    const next = !frame.keyImage;
    updateFrame(refKey(frame.ref), (f) => ({ ...f, keyImage: next }));
    void syncOverlaysToCloud(frame.ref, frame.drawings || [], next);
    setNotice(
      next
        ? `프레임 ${frame.ref.frame_index + 1}을 Key Image로 즐겨찾기했습니다 (Firestore 동기화).`
        : `프레임 ${frame.ref.frame_index + 1}의 Key Image 표시를 해제했습니다.`,
    );
  }
  async function openTagInspector() {
    if (!pane) return;
    setTagFilter("");
    setDialog("tags");
    try {
      const parsed = await parseDicomTags(pane.source.blob);
      setDicomTags(parsed);
    } catch {
      setDicomTags(
        Object.entries(pane.source.metadata).map(([k, v]) => ({
          tag: "META",
          name: k,
          vr: "LO",
          value: String(v || "-"),
        })),
      );
    }
  }
  function applyHangingProtocol() {
    if (!pane) return;
    const hp = hangingProtocolFor(pane.source.modality, Boolean(prior?.length));
    setMode("stack");
    setLayout(hp.layout);
    if (hp.presetIndex !== null) preset(hp.presetIndex);
    setNotice(`${hp.label} 적용 완료`);
  }
  async function takeSnapshot() {
    if (!pane) return;
    const target =
      mode === "volume"
        ? stageRef.current
        : (stageRef.current?.querySelector<HTMLElement>(
            `[data-testid="viewport-${pane.id}"]`,
          ) ?? stageRef.current);
    const suffix =
      mode === "volume" ? "3d" : `f${pane.frame + 1}`;
    if (!target?.querySelector("canvas, img")) {
      setNotice("캡처할 영상이 아직 화면에 없습니다. 영상이 표시된 뒤 다시 시도하세요.");
      return;
    }
    let png: Blob | null = null;
    try {
      png = await captureElementSnapshot(target);
    } catch {
      png = null;
    }
    if (!png) {
      setNotice("현재 화면을 PNG 스냅샷으로 만들지 못했습니다. 영상이 다 그려진 뒤 다시 시도하세요.");
      return;
    }
    download(
      png,
      `pacs-snap-${pane.source.series.series_id.slice(-8)}-${suffix}.png`,
    );
    setNotice("현재 화면 스냅샷(PNG) 다운로드를 시작했습니다.");
  }
  async function saveReport() {
    if (!frame) return;
    if (!frame.context) {
      setNotice("원본 프레임 문맥 확인 후 저장하세요.");
      return;
    }
    const epoch = localEpoch.current;
    let request;
    try {
      request = frame.report.pending || reportRequest(frame);
    } catch (error) {
      fail(error);
      return;
    }
    const key = refKey(frame.ref);
    updateFrame(key, (f) => ({
      ...f,
      report: { ...f.report, pending: request },
    }));
    store.current.save(frame.ref, { ...frame.report, pending: request });
    setReportBusy(true);
    try {
      const result = await api.post<SaveResult<ReportSnapshot>>(
        "/reports",
        request,
      );
      if (!["saved", "reused"].includes(result.status))
        throw new Error(`저장이 완료되지 않았습니다: ${result.code}`);
      updateFrame(key, (f) => ({
        ...f,
        baseline: annotationSignature(request.draft.annotations),
        report: acceptReport(f.report, result, request),
      }));
      setNotice(
        result.status === "reused"
          ? "동일한 저장 요청의 결과를 확인했습니다."
          : "보고서 저장 완료 · 버전을 고정했습니다.",
      );
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        // C returns only current_version on 409; fetch the immutable head separately.
        try {
          const latest = await api.post<{ snapshot: ReportSnapshot }>(
            `/reports/${segment(request.draft.report_id)}/load`,
            { source_ref: request.draft.source_ref },
          );
          if (
            latest.snapshot &&
            refKey(latest.snapshot.source_ref) === key &&
            latest.snapshot.report_id === request.draft.report_id
          )
            updateFrame(key, (f) => ({
              ...f,
              report: { ...f.report, latest: latest.snapshot },
            }));
        } catch (loadError) {
          fail(loadError);
          return;
        }
      }
      if (
        error instanceof ApiError &&
        error.status === 422 &&
        error.payload?.retryable === false
      ) {
        const clearedReport = { ...frame.report, pending: null };
        updateFrame(key, (f) => ({
          ...f,
          report: { ...f.report, pending: null },
        }));
        store.current.save(frame.ref, clearedReport);
      }
      fail(error);
    } finally {
      if (epoch === localEpoch.current) setReportBusy(false);
    }
  }
  async function history() {
    if (!frame) return [];
    return collectPages<ReportSnapshot>(async (token) => {
      const result = await api.post<any>("/reports/list", {
        source_ref: frame.ref,
        page_token: token,
      });
      if (
        result.status !== "ok" ||
        result.code !== "ok" ||
        !Array.isArray(result.reports)
      )
        throw new Error("보고서 목록 조회에 실패했습니다.");
      return {
        items: result.reports || [],
        next: result.next_page_token || "",
      };
    });
  }
  async function loadReport(snapshot: ReportSnapshot) {
    if (!frame) return;
    const key = refKey(frame.ref);
    if (refKey(snapshot.source_ref) !== key) {
      setNotice(
        "다른 대표 프레임의 보고서입니다. 해당 검사·시리즈·원본과 프레임을 먼저 여세요. 현재 영상에 섞지 않았습니다.",
      );
      return;
    }
    protect(
      "저장된 보고서 버전을 열까요?",
      () => {
        api
          .post<any>(`/reports/${segment(snapshot.report_id)}/load`, {
            source_ref: snapshot.source_ref,
            revision: snapshot.revision,
          })
          .then((result) => {
            if (!result.snapshot)
              throw new Error(`불러오기 실패: ${result.code}`);
            const saved = result.snapshot as ReportSnapshot;
            if (refKey(saved.source_ref) !== key)
              throw new Error("보고서 원본 참조가 다릅니다.");
            const [findings, impression] = splitNote(saved.note);
            updateFrame(key, (f) => ({
              ...f,
              annotations: saved.annotations,
              baseline: annotationSignature(saved.annotations),
              report: {
                ...f.report,
                findings,
                impression,
                reportId: saved.report_id,
                version: saved.version_token,
                revision: saved.revision,
                baseline: JSON.stringify([findings, impression]),
                pending: null,
                saved,
                latest: null,
              },
            }));
          })
          .catch(fail);
      },
      active,
    );
  }
  async function pdf(snapshot: ReportSnapshot, preview = false) {
    const filename = `report-${snapshot.report_id.slice(0, 8)}-rev${snapshot.revision}.pdf`;
    try {
      const result = await api.binary(
        `/reports/${segment(snapshot.report_id)}/pdf`,
        { source_ref: snapshot.source_ref, revision: snapshot.revision },
      );
      if (preview) {
        setPdfPreview((prev) => {
          if (prev) URL.revokeObjectURL(prev.url);
          return {
            url: URL.createObjectURL(result.blob),
            filename,
            blob: result.blob,
          };
        });
      } else {
        download(result.blob, filename);
      }
    } catch (error) {
      fail(error);
    }
  }
  async function exportDicom() {
    if (!frame || !pane) return;
    setBusy("비식별 사본 준비 중…");
    try {
      const result = await api.binary("/export/anonymize", {
        source_ref: frame.ref,
        original_key: pane.source.instance.original_key,
        destination_label: "api_download",
      });
      const finish = () => download(result.blob, "deidentified.dcm");
      if (result.headers.get("X-PACS-Requires-Visual-Review") === "true")
        setGuard({
          title: "비식별 사본의 육안 확인 필요",
          message: `BurnedInAnnotation: ${result.headers.get("X-PACS-Burned-In-Annotation") || "미상"}. 픽셀에 식별 정보가 남을 수 있습니다. 검토용으로 내려받은 후 반드시 영상 전체를 확인하세요.`,
          run: finish,
        });
      else finish();
    } catch (error) {
      fail(error);
    } finally {
      setBusy("");
    }
  }
  function requestExport() {
    if (!pane || !frame) return;
    setGuard({
      title: "비식별 사본 반출 전 확인",
      message:
        "비식별 처리 후에도 영상 픽셀 안에 이름 등 식별 정보가 남을 수 있습니다. 반출 전에 영상 전체를 확인하세요. 원본 파일은 유지됩니다.",
      run: () => void exportDicom(),
    });
  }
  async function loadPrior() {
    if (!pane) return;
    setPrior(null);
    setDialog("prior");
    try {
      const result = await collectPages<Study>(async (token) => {
        const data = await api.get<any>(
          "/studies" +
            query({
              issuer: pane.source.study.issuer,
              patient_id: pane.source.study.patient_id,
              page_token: token,
            }),
        );
        return { items: data.studies, next: data.next_page_token || "" };
      });
      setPrior(result.filter((s) => s.study_id !== pane.source.study.study_id));
    } catch (error) {
      setDialog("");
      fail(error);
    }
  }
  async function openPrior(selected: Study) {
    const current = state.current.panes[0];
    if (
      !current ||
      selected.issuer !== current.source.study.issuer ||
      selected.patient_id !== current.source.study.patient_id
    ) {
      setNotice("동일 환자가 아니어서 비교를 거절했습니다.");
      return;
    }
    setDialog("");
    setLayout("1x2");
    try {
      const rows = await collectPages<Series>(async (token) => {
        const data = await api.get<any>(
          `/studies/${segment(selected.study_id)}/series` +
            query({ page_token: token }),
        );
        return { items: data.series, next: data.next_page_token || "" };
      });
      if (!rows.length) throw new Error("과거 검사에 시리즈가 없습니다.");
      const data = await api.get<any>(
        seriesPath(selected.study_id, rows[0].series_id) + "/instances",
      );
      if (!data.instances.length)
        throw new Error("과거 검사에 연결된 영상이 없습니다.");
      protect(
        "비교 창을 교체할까요?",
        () => void openImage(selected, rows[0], data.instances[0], 1),
        1,
      );
    } catch (error) {
      fail(error);
    }
  }
  function preset(index: number) {
    if (!pane || !frame) return;
    if (pane.source.modality !== "CT") {
      setNotice(
        "CT 프리셋은 CT 영상에서만 적용합니다. 다른 영상은 직접 W/L을 조절하세요.",
      );
      return;
    }
    const p = presets[index];
    viewChange({ ...frame.view, center: p[1], width: p[2] });
  }
  function changeLayout(next: string) {
    const nextCount = next === "1x1" ? 1 : next === "1x2" ? 2 : 4;
    const run = () => {
      setLayout(next);
      setMode("stack");
      setActive((n) => Math.min(n, nextCount - 1));
      setCine(false);
    };
    if (panes.slice(nextCount).some(paneDirty))
      setGuard({
        title: "일부 창을 숨길까요?",
        message:
          "숨겨진 창의 초안은 유지됩니다. 다시 레이아웃을 확장하면 이어서 작업할 수 있습니다.",
        run,
      });
    else run();
  }
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (document.querySelector("dialog[open]") || !state.current.session)
        return;
      const target = event.target as HTMLElement | null;
      if (
        target instanceof HTMLElement &&
        target.closest(
          'textarea,select,[contenteditable="true"],input:not([type="range"]):not([type="checkbox"]):not([type="radio"]):not([type="color"])',
        )
      )
        return;
      const k = resolveShortcutKey(event);
      if (isHelpShortcut(event)) {
        event.preventDefault();
        setDialog("help");
        return;
      }
      if (mode !== "stack") {
        if (!event.ctrlKey && !event.metaKey && !event.altKey) {
          if (k === "s" && pane) {
            void takeSnapshot();
          } else if (volumeMode === "vtk") {
            const action = resolveVolumeShortcut(k, volumePane);
            if (action?.type === "selectPane") {
              setVolumePane(action.pane);
            } else if (action?.type === "setVolumeTool3D") {
              setVolumeTool3D(action.tool);
            } else if (action?.type === "command3D") {
              setVolumeCommand3D((cur) => ({
                type: action.command,
                nonce: (cur?.nonce ?? 0) + 1,
              }));
            } else if (action?.type === "setMprTool") {
              setMprTool(action.tool);
            } else if (action?.type === "resetMpr") {
              reset();
            }
          }
        }
        return;
      }
      if ((event.ctrlKey || event.metaKey) && !event.altKey && k === "z") {
        event.preventDefault();
        if (event.shiftKey) redoFrame();
        else undoFrame();
        return;
      }
      if ((event.ctrlKey || event.metaKey) && !event.altKey && k === "y") {
        event.preventDefault();
        redoFrame();
        return;
      }
      if (event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && k === "h") {
        event.preventDefault();
        toggleAnnotations();
        return;
      }
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (k === "escape") {
        setOpenToolMenu("");
        if (tool !== "select") {
          setTool("select");
        } else if (pane?.selected) {
          setPanes((old) =>
            old.map((p, i) => (p && i === active ? { ...p, selected: null } : p)),
          );
        }
        return;
      }
      if (SHORTCUT_2D_TOOLS[k]) selectTool(SHORTCUT_2D_TOOLS[k]);
      else if (k === "s" && pane) void takeSnapshot();
      else if (k === "0") reset();
      else if (k === "i" && frame)
        viewChange({ ...frame.view, invert: !frame.view.invert });
      else if (k === "delete" || k === "backspace") removeAnnotation();
      else if (k === " ") {
        event.preventDefault();
        if (pane && pane.source.frameCount > 1) setCine((n) => !n);
      } else if (
        pane &&
        pane.source.frameCount > 1 &&
        (event.key === "PageDown" || event.code === "BracketRight")
      ) {
        event.preventDefault();
        frameChange(active, pane.frame + 1);
      } else if (
        pane &&
        pane.source.frameCount > 1 &&
        (event.key === "PageUp" || event.code === "BracketLeft")
      ) {
        event.preventDefault();
        frameChange(active, pane.frame - 1);
      } else if (pane && pane.source.frameCount > 1 && event.key === "Home") {
        event.preventDefault();
        frameChange(active, 0);
      } else if (pane && pane.source.frameCount > 1 && event.key === "End") {
        event.preventDefault();
        frameChange(active, pane.source.frameCount - 1);
      } else if (["1", "2", "3", "4"].includes(k)) preset(Number(k) - 1);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [frame, pane, active, mode, volumeMode, volumePane, tool, annotationsLocked, annotationsHidden]);
  useEffect(() => {
    if (!session || busy || !isAutoDismissNotice(notice)) return;
    const timer = window.setTimeout(() => setNotice(""), 4500);
    return () => window.clearTimeout(timer);
  }, [notice, session, busy]);
  useEffect(() => {
    const closeMenus = (e: Event) => {
      if (!(e.target instanceof Element) || !e.target.closest(".tool-flyout")) {
        setOpenToolMenu("");
      }
    };
    const closeOnEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpenToolMenu("");
    };
    window.addEventListener("pointerdown", closeMenus);
    window.addEventListener("contextmenu", closeMenus);
    window.addEventListener("keydown", closeOnEsc);
    return () => {
      window.removeEventListener("pointerdown", closeMenus);
      window.removeEventListener("contextmenu", closeMenus);
      window.removeEventListener("keydown", closeOnEsc);
    };
  }, []);
  const primaryNavTools = [
    ["select", "선택", MousePointer2, "Q"],
    ["window", "W/L", Contrast, "W"],
    ["zoom", "확대", ZoomIn, "E"],
    ["pan", "이동", Hand, "R"],
    ["rotate", "회전", RotateCw, "O"],
  ] as const;
  const measureTools = [
    ["line", "선/길이 (L)", Ruler],
    ["bidirectional", "양방향 RECIST (B)", MoveHorizontal],
    ["probe", "HU 스팟 프로브 (U)", Crosshair],
    ["rectangle", "사각형 ROI", Square],
    ["polygon", "다각형 ROI (Y)", Hexagon],
    ["freehand_roi", "자유곡선 ROI (D)", PenTool],
    ["polyline", "꺾은선 길이 (N)", Activity],
    ["angle", "각도기 (A)", Compass],
    ["cobb", "Cobb 각도 (C)", ScanLine],
    ["ctr", "심흉비 CTR (K)", HeartPulse],
    ["profile", "HU 프로파일 (H)", Activity],
  ] as const;
  const drawTools = [
    ["pen", "펜 그리기 (F)", PenTool],
    ["ellipse", "원/타원 ROI", Circle],
    ["arrow", "화살표 (G)", ArrowUpRight],
    ["note", "직접 메모 (T)", Type],
    ["stamp", "척추/병변 번호 스탬프", Star],
    ["loupe", "돋보기 (M)", Search],
    ["eraser", "지우개 (X)", Eraser],
  ] as const;
  const advancedTools = [
    ["box_zoom", "영역 확대 (Box Zoom)", ZoomIn],
    ["auto_wl", "영역 자동 W/L", Contrast],
    ["shutter", "디지털 셔터 마스킹", Maximize],
    ["ref_line", "수직/수평 기준선 (정형외과)", MoveHorizontal],
    ["circle3", "3점 원 피팅 (관절/반지름)", Circle],
    ["calibrate", "수동 스케일 캘리브레이션", Ruler],
    ["magic_wand", "매직완드 HU 자동 ROI", Sparkles],
    ["seg_brush", "세그멘테이션/임계값 브러시", PenTool],
  ] as const;
  const toolGuideText: Record<Tool, string> = {
    select: "선택 (Q/V/Esc): 도형 클릭 후 점 드래그, 점 선택 ON에서 박스/Alt+올가미로 여러 점 선택 | 다각형/꺾은선: Ctrl+선 클릭으로 점 추가, Ctrl+점 클릭 또는 점 선택 후 Delete로 점 삭제 | 박스 → 전체 포함, ← 일부 포함 | Alt+드래그는 올가미",
    window: "W/L (W): 좌/우클릭 드래그 밝기 및 대비 조절 | 짧은 우클릭: 빠른 메뉴 | Esc/Q: 선택 모드",
    zoom: "확대 (E/Z): 위/아래 드래그 또는 Ctrl+휠 커서 기준 확대/축소 | 짧은 우클릭: 빠른 메뉴 | Esc/Q: 선택 모드",
    box_zoom: "영역 확대: 보고 싶은 부위를 사각형으로 드래그해 즉시 화면에 꽉 차게 확대 | 0: 초기화",
    auto_wl: "영역 자동 W/L: 관심 영역을 드래그하면 픽셀 분포(2~98%)로 최적 밝기와 대비 자동 설정",
    pan: "이동 (R/P): 드래그로 영상 이동 | 가운데 버튼 또는 Shift+좌클릭 드래그로 즉시 이동 | 휠 더블클릭: 초기화",
    rotate: "자유 회전 (O): 드래그로 0°~360° 자유 회전 | 0 키로 초기화 | Esc/Q: 선택 모드",
    loupe: "돋보기 (M): 영상 위를 누른 채 움직여 2.5배 국소 확대 관찰 | Esc/Q: 선택 모드",
    line: "선/길이 (L): 시작점에서 끝점까지 드래그 (B 서버 검증 길이 계산) | Esc: 선택 모드",
    bidirectional: "양방향 RECIST (B): 장경을 드래그하면 수직 단경 자동 생성, 핸들을 끌어 미세 조정 | Esc: 선택 모드",
    probe: "HU 스팟 프로브 (U): 원하는 위치를 클릭해 좌표와 HU/픽셀 강도 고정 표시 | Esc: 선택 모드",
    rectangle: "사각형 ROI: 드래그로 영역 지정 (B 서버 면적 및 통계 계산) | Esc: 선택 모드",
    polygon: "다각형 ROI (Y): 꼭짓점을 클릭하고 더블클릭 또는 Enter로 닫아 면적과 HU 통계 표시 | Esc: 취소",
    freehand_roi: "자유곡선 ROI (D): 병변 둘레를 드래그해 닫힌 영역의 면적과 HU 통계 계산 | Esc: 선택 모드",
    polyline: "꺾은선 길이 (N): 지점을 차례로 클릭하고 더블클릭 또는 Enter로 누적 길이 계산 | Esc: 취소",
    ellipse: "원/타원 ROI: 드래그로 타원 영역 면적과 HU 통계 표시 (3D 볼륨에도 투영) | Esc: 선택 모드",
    angle: "각도기 (A): 영상 위 3점(시작점 → 꼭짓점 → 끝점)을 차례로 클릭 | Esc: 취소 및 선택 모드",
    cobb: "Cobb 각도 (C): 첫 직선 2점 클릭 후 두 번째 직선 2점 클릭 (총 4클릭) | Esc: 취소 및 선택 모드",
    ctr: "심흉비 CTR (K): 심장 폭 2점 클릭 후 흉곽 폭 2점 클릭 (총 4클릭) | Esc: 취소 및 선택 모드",
    stamp: "순차 번호 스탬프: 클릭할 때마다 척추(C1~S1) 또는 병변(#1~#N) 번호를 자동 증가시켜 표시",
    shutter: "디지털 셔터: 보여줄 영역을 드래그하면 주변부 눈부신 영역을 어둡게 마스킹 | 0: 초기화",
    ref_line: "수직/수평 기준선: 드래그 방향에 맞춰 수평 또는 수직으로 스냅되는 정형외과 기준선 표시",
    circle3: "3점 원 피팅: 관절이나 병변 둘레의 3점을 클릭해 외접원 중심과 반지름/지름 계산",
    calibrate: "수동 스케일 보정: 길이를 아는 기준 물체를 드래그하고 실제 mm 값을 입력해 임시 보정",
    magic_wand: "매직완드 HU 자동 ROI: 병변 내부를 클릭하면 유사 HU 연결 영역을 자동 추출해 면적과 통계 계산",
    seg_brush: "세그멘테이션 브러시: 드래그로 마스크 칠하기/지우기 및 HU 임계값 필터링, 시리즈 3D 부피(mL) 자동 계산",
    arrow: "화살표 (G): 드래그 후 커서 옆 팝업에서 색상, 의미 태그, 설명 지정 (더블클릭 수정) | Esc: 선택 모드",
    pen: "펜 그리기 (F): 마우스 드래그로 자유 곡선 표시 (3D 볼륨에도 투영) | Esc: 선택 모드",
    note: "직접 메모 (T): 클릭 후 커서 옆 팝업에서 색상, 의미 태그, 메모 입력 (더블클릭 수정) | Esc: 선택 모드",
    eraser: "지우개 (X): 지울 주석이나 그림을 클릭해 즉시 삭제 (Ctrl+Z 복구) | Esc: 선택 모드",
    profile: "HU 프로파일 (H): 시작점에서 끝점까지 드래그해 단면 HU 그래프 조회 | Esc: 선택 모드",
    crosshair: "교차선: 3면 MPR 교차 위치 확인",
  };
  const activeMeasureItem = measureTools.find(([k]) => k === tool);
  const activeDrawItem = drawTools.find(([k]) => k === tool);
  const activeAdvancedItem = advancedTools.find(([k]) => k === tool);
  const clearAllFrameAnnotations = () => {
    if (!frame) return;
    if (annotationsLocked) {
      setNotice("주석 잠금 상태입니다. 초기화하려면 잠금을 해제하세요.");
      return;
    }
    if (!frame.annotations.length && !(frame.drawings && frame.drawings.length))
      return;
    setGuard({
      title: "현재 프레임 주석 전체 초기화",
      message:
        "현재 프레임에 작성한 측정과 화면 그림을 모두 삭제할까요? (삭제 후에도 Ctrl+Z로 되돌릴 수 있습니다.)",
      discard: true,
      confirmLabel: "주석 전체 초기화",
      cancelLabel: "취소",
      run: () => {
        pushHistory(frame);
        updateFrame(refKey(frame.ref), (f) => ({
          ...f,
          annotations: [],
          drawings: [],
          hiddenObjectIds: [],
        }));
        setAnnotationsHidden(false);
        void syncOverlaysToCloud(frame.ref, [], Boolean(frame.keyImage));
        setPanes((old) =>
          old.map((p, i) => (p && i === active ? { ...p, selected: null } : p)),
        );
      },
    });
  };
  const workstationMenus: Record<
    string,
    { label: string; disabled?: boolean; run: () => void }[]
  > = {
    파일: [
      { label: "DICOM 등록 및 업로드", run: () => setDialog("register") },
      { label: "Orthanc 보관소 열기", run: () => setDialog("archive") },
      {
        label: "비식별 DICOM 사본 반출",
        disabled: !pane,
        run: requestExport,
      },
      {
        label: "측정값 CSV 내보내기",
        disabled: !pane,
        run: () => pane && exportMeasurementsCsv(pane),
      },
      {
        label: "구조화 보고서 JSON (SR) 내보내기",
        disabled: !pane,
        run: () => pane && exportStructuredReportJson(pane),
      },
      {
        label: "검사 목록으로 이동",
        disabled: !study,
        run: () => protect("검사 목록으로 이동할까요?", clearWorkspace),
      },
      { label: "로그아웃", run: () => logout() },
    ],
    편집: [
      {
        label: "실행 취소 (Ctrl+Z)",
        disabled: !frame || mode !== "stack",
        run: () => undoFrame(),
      },
      {
        label: "다시 실행 (Ctrl+Y)",
        disabled: !frame || mode !== "stack",
        run: () => redoFrame(),
      },
      {
        label: "선택 도구 (V)",
        disabled: !pane || mode !== "stack",
        run: () => setTool("select"),
      },
      {
        label: "지우개 도구 (X)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("eraser"),
      },
      {
        label: "선택한 주석 삭제 (Delete)",
        disabled: !pane?.selected || mode !== "stack" || annotationsHidden,
        run: () => removeAnnotation(),
      },
      {
        label: "현재 프레임 주석 전체 초기화",
        disabled:
          mode !== "stack" ||
          (!frame?.annotations.length && !frame?.drawings?.length),
        run: () => clearAllFrameAnnotations(),
      },
    ],
    보기: [
      {
        label: overlays ? "4코너 오버레이 숨기기" : "4코너 오버레이 표시",
        disabled: mode !== "stack",
        run: () => setOverlays((n) => !n),
      },
      {
        label: scoutEnabled ? "기준선 (Scout) 숨기기" : "기준선 (Scout) 표시",
        disabled: mode !== "stack",
        run: () => setScoutEnabled((n) => !n),
      },
      {
        label: "DICOM 태그 인스펙터 열기",
        disabled: !pane,
        run: () => void openTagInspector(),
      },
      {
        label: "Hanging Protocol 자동 배치 적용",
        disabled: !pane || mode !== "stack",
        run: () => applyHangingProtocol(),
      },
      {
        label: rightVisible ? "우측 패널 닫기" : "우측 패널 열기",
        run: () => setRightVisible((n) => !n),
      },
      {
        label: "흑백 반전 (I)",
        disabled: !frame || mode !== "stack",
        run: () =>
          frame && viewChange({ ...frame.view, invert: !frame.view.invert }),
      },
      {
        label: "보기 초기화 (0)",
        disabled: !pane || mode !== "stack",
        run: () => reset(),
      },
    ],
    도구: [
      {
        label: "W/L 조절 (W)",
        disabled: !pane || mode !== "stack",
        run: () => setTool("window"),
      },
      {
        label: "확대 (Z)",
        disabled: !pane || mode !== "stack",
        run: () => setTool("zoom"),
      },
      {
        label: "이동 (P)",
        disabled: !pane || mode !== "stack",
        run: () => setTool("pan"),
      },
      {
        label: "자유 회전 (O)",
        disabled: !pane || mode !== "stack",
        run: () => setTool("rotate"),
      },
      {
        label: "돋보기 (M)",
        disabled: !pane || mode !== "stack",
        run: () => setTool("loupe"),
      },
      {
        label: "선/길이 계측 (L)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("line"),
      },
      {
        label: "사각형 ROI",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("rectangle"),
      },
      {
        label: "원/타원 그리기",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("ellipse"),
      },
      {
        label: "각도기 (A)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("angle"),
      },
      {
        label: "Cobb 각도기 (C)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("cobb"),
      },
      {
        label: "심흉비 CTR (K)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("ctr"),
      },
      {
        label: "화살표 주석 (G)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("arrow"),
      },
      {
        label: "펜 그리기 (F)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("pen"),
      },
      {
        label: "직접 메모 (T)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("note"),
      },
      {
        label: "지우개 (X)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("eraser"),
      },
      {
        label: "선 HU 프로파일 (H)",
        disabled: !pane || mode !== "stack",
        run: () => selectTool("profile"),
      },
      {
        label: "현재 화면 스냅샷 PNG (S)",
        disabled: !pane,
        run: () => void takeSnapshot(),
      },
    ],
    "MPR/3D": [
      {
        label: "2x2 MPR + 3D 볼륨 뷰어",
        disabled: !pane,
        run: openVolume,
      },
      {
        label: "2D 스택 뷰어 복귀",
        disabled: !pane,
        run: returnToStack,
      },
      {
        label: cine ? "Cine 재생 정지 (Space)" : "Cine 재생 시작 (Space)",
        disabled: !pane || pane.source.frameCount <= 1 || mode !== "stack",
        run: () => setCine((n) => !n),
      },
    ],
    비교: [
      {
        label: "Prior 동일 환자 검사 비교",
        disabled: !pane,
        run: () => void loadPrior(),
      },
      { label: "1x1 단일 창", run: () => changeLayout("1x1") },
      { label: "1x2 좌우 비교", run: () => changeLayout("1x2") },
      { label: "2x2 4분할", run: () => changeLayout("2x2") },
    ],
    보고서: [
      {
        label: frame ? "판독 보고서 패널 열기" : "보고서 양식 미리보기",
        run: () => {
          if (!frame) {
            setDialog("report-template");
            return;
          }
          setRightVisible(true);
          setRightTab("report");
        },
      },
      {
        label: "보고서 저장",
        disabled: !frame || reportBusy,
        run: () => void saveReport(),
      },
      {
        label: "저장된 보고서 PDF 보기",
        disabled: !frame?.report.saved,
        run: () => frame?.report.saved && void pdf(frame.report.saved, true),
      },
    ],
    감사: [
      {
        label: "감사 로그 조회",
        run: () => {
          setAdminTab("audit");
          setDialog("admin");
        },
      },
      {
        label: "보류 및 충돌(Hold) 검토",
        run: () => {
          setAdminTab("holds");
          setDialog("admin");
        },
      },
      {
        label: "역할 및 권한 관리",
        run: () => {
          setAdminTab("roles");
          setDialog("admin");
        },
      },
    ],
    도움말: [
      { label: "단축키 안내 및 라이선스 고지", run: () => setDialog("help") },
    ],
  };
  const menuGroups =
    study && mode === "stack"
      ? workstationMenus
      : Object.fromEntries(
          Object.entries(workstationMenus)
            .filter(([name]) => study ? name !== "비교" : ["파일", "보고서", "감사", "도움말"].includes(name))
            .map(([name, items]) => [name, items.filter((item) => !item.disabled)] as const)
            .filter(([, items]) => items.length > 0),
        );
  useEffect(() => {
    if (!openMenu) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpenMenu("");
    };
    const onClick = (e: MouseEvent) => {
      if (!(e.target as HTMLElement).closest(".menu-bar nav")) setOpenMenu("");
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [openMenu]);
  if (!session)
    return (
      <>
        <Login
          api={api}
          notice={notice}
          health={health}
          onLogin={(value) => {
            api.setSession(value);
            setSession(value);
            setNotice("");
          }}
        />
        {dialog === "help" && <Help onClose={() => setDialog("")} />}
        {logoutDraft && (
          <Dialog
            title="로그아웃 후 초안 보관"
            onClose={() => setLogoutDraft(null)}
          >
            <p>
              로그아웃하여 영상과 인증 정보를 지웠습니다.{" "}
              {logoutDraft.saved
                ? "미저장 초안을 이 기기에 보관했습니다."
                : "기기에 저장하지 못한 초안이 있습니다."}
            </p>
            <button onClick={() => setLogoutDraft(null)}>
              {logoutDraft.saved ? "초안 보존 후 로그인 화면으로" : "로그인 화면으로"}
            </button>
            <button
              className="danger"
              onClick={() => {
                store.current.clearOwner(__PACS_PROJECT_ID__, logoutDraft.uid);
                clearDentalDrafts(logoutDraft.uid);
                setLogoutDraft(null);
              }}
            >
              초안 폐기 후 로그아웃
            </button>
          </Dialog>
        )}
      </>
    );
  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">
        본문으로 건너뛰기
      </a>
      <header className="top-chrome">
        <div className="menu-bar">
          <a
            className="brand"
            href="#"
            onClick={(e) => {
              e.preventDefault();
              protect("검사 목록으로 이동할까요?", clearWorkspace);
            }}
          >
            <ScanLine size={18} /> PACS <span>CLINICAL</span>
          </a>
          <nav
            aria-label="메뉴"
            role="menubar"
            onKeyDown={(e) => {
              const bar = e.currentTarget;
              const triggers = Array.from(
                bar.querySelectorAll<HTMLButtonElement>(
                  ":scope > .menu-item-wrap > button[role='menuitem']",
                ),
              );
              const activeEl = document.activeElement as HTMLElement | null;
              const topIdx = triggers.indexOf(activeEl as HTMLButtonElement);
              if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
                const curIdx =
                  topIdx >= 0
                    ? topIdx
                    : Object.keys(menuGroups).indexOf(openMenu);
                if (curIdx >= 0 && triggers.length > 0) {
                  e.preventDefault();
                  const next =
                    (curIdx + (e.key === "ArrowRight" ? 1 : -1) + triggers.length) %
                    triggers.length;
                  triggers[next].focus();
                  if (openMenu) setOpenMenu(Object.keys(menuGroups)[next]);
                }
              } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                const dropdown = bar.querySelector<HTMLElement>(".menu-dropdown");
                if (topIdx >= 0 && !openMenu && e.key === "ArrowDown") {
                  e.preventDefault();
                  setOpenMenu(Object.keys(menuGroups)[topIdx]);
                  return;
                }
                if (dropdown) {
                  const items = Array.from(
                    dropdown.querySelectorAll<HTMLButtonElement>(
                      "button[role='menuitem']:not(:disabled)",
                    ),
                  );
                  if (items.length > 0) {
                    e.preventDefault();
                    const idx = items.indexOf(activeEl as HTMLButtonElement);
                    const next =
                      idx < 0
                        ? e.key === "ArrowDown"
                          ? 0
                          : items.length - 1
                        : (idx + (e.key === "ArrowDown" ? 1 : -1) + items.length) %
                          items.length;
                    items[next].focus();
                  }
                }
              }
            }}
          >
            {Object.keys(menuGroups).map((label, idx) => (
              <div className="menu-item-wrap" key={label}>
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={idx === 0 || openMenu === label ? 0 : -1}
                  aria-haspopup="menu"
                  aria-expanded={openMenu === label}
                  className={openMenu === label ? "open" : ""}
                  onClick={() =>
                    setOpenMenu((cur) => (cur === label ? "" : label))
                  }
                >
                  {label}
                </button>
                {openMenu === label && (
                  <div className="menu-dropdown" role="menu" aria-label={`${label} 하위 메뉴`}>
                    {menuGroups[label].map((item) => (
                      <button
                        key={item.label}
                        type="button"
                        role="menuitem"
                        disabled={item.disabled}
                        onClick={() => {
                          setOpenMenu("");
                          item.run();
                        }}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </nav>
          <div className="infrastructure">
            <span className={health === "200 정상" ? "good" : "warning"}>
              API {health}
            </span>
            <span className={orthanc === "Online" ? "good" : "warning"}>
              Orthanc {orthanc}
            </span>
            <span title={session.email}>{session.email}</span>
            <span>역할 {role}</span>
            <button className="danger" onClick={logout}>
              <LogOut size={13} /> 로그아웃
            </button>
          </div>
        </div>
        {study && <div className="ribbon ribbon-compact" role="toolbar" aria-label="워크스테이션 도구 모음">
          <button
            type="button"
            onClick={() =>
              protect("검사 목록으로 이동할까요?", clearWorkspace)
            }
          >
            <ArrowLeft size={15} /> 목록
          </button>
          {mode === "stack" && <>
          <label className="sr-only" htmlFor="layout">
            뷰어 레이아웃
          </label>
          <select
            id="layout"
            value={layout}
            title="2D 뷰어 레이아웃"
            onChange={(e) => changeLayout(e.target.value)}
          >
            <option>1x1</option>
            <option>1x2</option>
            <option>2x2</option>
          </select>
          <button
            type="button"
            disabled={!pane}
            title="같은 환자 과거 검사 비교"
            onClick={() => void loadPrior()}
          >
            Prior
          </button>
          <span className="ribbon-sep" aria-hidden="true" />
          </>}
          {mode === "volume" && volumeMode === "vtk" && (
            <span className="volume-pane-badge" aria-live="polite">
              선택: {VOLUME_PANE_LABELS[volumePane]}
            </span>
          )}
          {mode === "volume" && volumeMode === "vtk" && volumePane === 3 ? (
            <>
              {(
                [
                  ["rotate", "회전", RotateCw, "Q"],
                  ["zoom", "확대", ZoomIn, "W"],
                  ["pan", "이동", Hand, "E"],
                ] as const
              ).map(([key, label, Icon, shortcut]) => {
                const selected = volumeTool3D === key;
                return (
                  <button
                    type="button"
                    key={`3d-${key}`}
                    title={`3D ${label} (${shortcut})`}
                    aria-label={`3D ${label} 도구`}
                    aria-keyshortcuts={shortcut.toLowerCase()}
                    aria-pressed={selected}
                    className={selected ? "selected" : ""}
                    disabled={!pane}
                    onClick={() => {
                      setVolumeTool3D(key);
                      setOpenToolMenu("");
                    }}
                  >
                    <Icon size={15} />
                    <span>{label}</span>
                    <kbd className="tool-kbd" aria-hidden="true">{shortcut}</kbd>
                  </button>
                );
              })}
              <button
                type="button"
                disabled={!pane}
                title="3D 전체 맞춤 (R / Home)"
                aria-keyshortcuts="r"
                onClick={() => {
                  setVolumeCommand3D((cur) => ({ type: "fit3d", nonce: (cur?.nonce ?? 0) + 1 }));
                  setOpenToolMenu("");
                }}
              >
                <span>전체 맞춤</span>
                <kbd className="tool-kbd" aria-hidden="true">R</kbd>
              </button>
            </>
          ) : (
            primaryNavTools.map(([key, label, Icon, shortcut]) => {
              const mprSupported =
                key === "window" || key === "zoom" || key === "pan";
              if (mode === "volume" && (!mprSupported || volumeMode !== "vtk")) return null;
              const selected = (mode === "stack" ? tool : mprTool) === key;
              const mprKey = key === "window" ? "Q" : key === "zoom" ? "W" : "E";
              const hintKey = mode === "stack" ? shortcut : mprKey;
              // MPR 단면에서 W/L은 화면 밝기 보정 슬라이더와 구분되도록 역할을 이름에 드러낸다.
              const shownLabel = mode === "volume" && key === "window" ? "밝기·대비 (W/L)" : label;
              return (
                <button
                  type="button"
                  title={mode === "volume" && key === "window"
                    ? `밝기·대비 (W/L) 드래그: 좌우 대비, 상하 밝기 (${hintKey})`
                    : `${shownLabel} (${hintKey})`}
                  aria-label={`${shownLabel} 도구`}
                  aria-keyshortcuts={hintKey.toLowerCase()}
                  aria-pressed={selected}
                  className={selected ? "selected" : ""}
                  key={key}
                  disabled={!pane}
                  onClick={() => {
                    if (mode === "stack") setTool(key);
                    else if (mprSupported) setMprTool(key);
                    setOpenToolMenu("");
                  }}
                >
                  <Icon size={15} />
                  <span>{shownLabel}</span>
                  <kbd className="tool-kbd" aria-hidden="true">{hintKey}</kbd>
                </button>
              );
            })
          )}
          {(mode === "stack" || volumeMode === "vtk") && <div className="tool-flyout">
            <button
              type="button"
              disabled={!pane}
              aria-haspopup="menu"
              aria-expanded={openToolMenu === "preset"}
              onClick={() =>
                setOpenToolMenu((cur) => (cur === "preset" ? "" : "preset"))
              }
            >
              프리셋 <ChevronDown size={13} />
            </button>
            {openToolMenu === "preset" && (
              <div
                className="flyout-panel"
                role="menu"
                aria-label={
                  mode === "volume" && volumePane === 3
                    ? "3D 볼륨 프리셋"
                    : "CT 윈도우 프리셋"
                }
              >
                {mode === "volume" && volumePane === 3 ? (
                  (
                    [
                      ["ct_bone", "3D CT-Bone"],
                      ["ct_soft", "3D CT-Soft"],
                      ["default", "3D Full Range"],
                    ] as const
                  ).map(([presetKey, label]) => (
                    <button
                      key={presetKey}
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setVolumeCommand3D((cur) => ({
                          type: "preset3d",
                          preset: presetKey,
                          nonce: (cur?.nonce ?? 0) + 1,
                        }));
                        setOpenToolMenu("");
                      }}
                    >
                      {label}
                    </button>
                  ))
                ) : (
                  <>
                    {presets.map((p, i) => (
                      <button
                        key={p[0]}
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          preset(i);
                          setOpenToolMenu("");
                        }}
                      >
                        {i + 1} {p[0]} (WL {p[1]} / WW {p[2]})
                      </button>
                    ))}
                    {mode === "stack" && <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        applyHangingProtocol();
                        setOpenToolMenu("");
                      }}
                    >
                      <Sparkles size={13} /> Hanging Protocol 자동 배치
                    </button>}
                  </>
                )}
              </div>
            )}
          </div>}
          {mode === "stack" && <>
          <span className="ribbon-sep" aria-hidden="true" />
          <div className="tool-flyout">
            <button
              type="button"
              disabled={!pane}
              aria-haspopup="menu"
              aria-expanded={openToolMenu === "measure"}
              className={activeMeasureItem ? "selected" : ""}
              onClick={() =>
                setOpenToolMenu((cur) => (cur === "measure" ? "" : "measure"))
              }
            >
              <Ruler size={15} />
              <span>
                {activeMeasureItem
                  ? activeMeasureItem[1].split(" (")[0]
                  : "계측"}
              </span>
              <ChevronDown size={13} />
            </button>
            {openToolMenu === "measure" && (
              <div className="flyout-panel" role="menu" aria-label="계측 도구">
                {measureTools.map(([key, label, Icon]) => (
                  <button
                    key={key}
                    type="button"
                    role="menuitem"
                    className={tool === key ? "selected" : ""}
                    onClick={() => {
                      selectTool(key);
                      setOpenToolMenu("");
                    }}
                  >
                    <Icon size={14} /> {label}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="tool-flyout">
            <button
              type="button"
              disabled={!pane}
              aria-haspopup="menu"
              aria-expanded={openToolMenu === "draw"}
              className={activeDrawItem ? "selected" : ""}
              onClick={() =>
                setOpenToolMenu((cur) => (cur === "draw" ? "" : "draw"))
              }
            >
              <PenTool size={15} />
              <span>
                {annotationsHidden ? "그리기 (기존 주석은 숨김 유지)" : activeDrawItem ? activeDrawItem[1].split(" (")[0] : "그리기"}
              </span>
              <ChevronDown size={13} />
            </button>
            {openToolMenu === "draw" && (
              <div className="flyout-panel" role="menu" aria-label="그리기 및 주석 도구">
                {drawTools.map(([key, label, Icon]) => (
                  <button
                    key={key}
                    type="button"
                    role="menuitem"
                    className={tool === key ? "selected" : ""}
                    onClick={() => {
                      selectTool(key);
                      setOpenToolMenu("");
                    }}
                  >
                    <Icon size={14} /> {label}
                  </button>
                ))}
              </div>
            )}
          </div>
          </>}
          {(mode === "stack" || (volumeMode === "vtk" && volumePane < 3)) && <div className="tool-flyout">
            <button
              type="button"
              disabled={!pane}
              aria-haspopup="menu"
              aria-expanded={openToolMenu === "advanced"}
              className={mode === "stack" && activeAdvancedItem ? "selected" : ""}
              onClick={() =>
                setOpenToolMenu((cur) => (cur === "advanced" ? "" : "advanced"))
              }
            >
              <Sparkles size={15} />
              <span>
                {mode === "volume"
                  ? "MPR 색상"
                  : activeAdvancedItem
                    ? activeAdvancedItem[1].split(" (")[0]
                    : "고급 PACS"}
              </span>
              <ChevronDown size={13} />
            </button>
            {openToolMenu === "advanced" && (
              <div
                className="flyout-panel"
                role="menu"
                aria-label={
                  mode === "stack" ? "고급 PACS 도구 및 화면 제어" : "MPR 단면 색상"
                }
              >
                {mode === "stack" && (
                  <>
                    {advancedTools.map(([key, label, Icon]) => (
                      <button
                        key={key}
                        type="button"
                        role="menuitem"
                        className={tool === key ? "selected" : ""}
                        onClick={() => {
                          selectTool(key);
                          setOpenToolMenu("");
                        }}
                      >
                        <Icon size={14} /> {label}
                      </button>
                    ))}
                    <hr className="flyout-sep" />
                    <button
                      type="button"
                      role="menuitemcheckbox"
                      disabled={!hasLinkSource}
                      aria-checked={paneSync && hasLinkSource}
                      className={paneSync && hasLinkSource ? "selected" : ""}
                      onClick={() => {
                        setPaneSync((v) => !v);
                        setOpenToolMenu("");
                      }}
                    >
                      동일 원본 보기 동기화 {paneSync && hasLinkSource ? "ON" : "OFF"}
                    </button>
                    <button
                      type="button"
                      role="menuitemcheckbox"
                      aria-checked={annotationsHidden}
                      className={annotationsHidden ? "selected" : ""}
                      onClick={() => {
                        toggleAnnotations();
                        setOpenToolMenu("");
                      }}
                    >
                      주석 일괄 숨기기 (Shift+H) {annotationsHidden ? "ON" : "OFF"}
                    </button>
                    <button
                      type="button"
                      role="menuitemcheckbox"
                      aria-checked={annotationsLocked}
                      className={annotationsLocked ? "selected" : ""}
                      onClick={() => {
                        setAnnotationsLocked((v) => !v);
                        setOpenToolMenu("");
                      }}
                    >
                      주석 잠금 {annotationsLocked ? "ON" : "OFF"}
                    </button>
                    <hr className="flyout-sep" />
                  </>
                )}
                {COLOR_LUT_PRESETS.map((lut) => (
                  <button
                    key={lut.id}
                    type="button"
                    role="menuitemradio"
                    aria-checked={(frame?.view.lut ?? "grayscale") === lut.id}
                    className={
                      (frame?.view.lut ?? "grayscale") === lut.id
                        ? "selected"
                        : ""
                    }
                    onClick={() => {
                      if (frame) viewChange({ ...frame.view, lut: lut.id });
                      setOpenToolMenu("");
                    }}
                  >
                    LUT: {lut.label}
                  </button>
                ))}
              </div>
            )}
          </div>}
          {mode === "volume" && (
            <div className="volume-ribbon-slot" ref={setVolumeToolbarHost} />
          )}
          {mode === "stack" && <>
          <button
            type="button"
            title="실행 취소 (Ctrl+Z)"
            aria-label="실행 취소"
            disabled={!frame}
            onClick={undoFrame}
          >
            <Undo2 size={14} />
          </button>
          <button
            type="button"
            title="다시 실행 (Ctrl+Y)"
            aria-label="다시 실행"
            disabled={!frame}
            onClick={redoFrame}
          >
            <Redo2 size={14} />
          </button>
          </>}
          <span className="ribbon-sep" aria-hidden="true" />
          <button
            type="button"
            disabled={!pane || (mode === "stack" && (importUnverified || Boolean(partialImport)))}
            className={mode === "volume" ? "selected" : ""}
            onClick={() => {
              setCine(false);
              setOpenToolMenu("");
              if (mode === "volume") returnToStack();
              else openVolume();
            }}
            aria-pressed={mode === "volume"}
            title={mode === "volume" ? "2D 뷰어로 복귀" : "MPR/3D 열기"}
          >
            <LayoutGrid size={15} /> MPR/3D
          </button>
          <button
            type="button"
            disabled={!pane}
            title="현재 화면 PNG 스냅샷 (S)"
            onClick={() => void takeSnapshot()}
          >
            <Camera size={14} /> 스냅샷
          </button>
          <button
            type="button"
            disabled={!pane}
            title="DICOM 헤더 태그 조회"
            onClick={() => void openTagInspector()}
          >
            <FileCode2 size={14} /> 태그
          </button>
          {(mode === "stack" || volumeMode === "vtk") && (
            <button
              type="button"
              disabled={!pane}
              title={mode === "volume" && volumePane === 3 ? "3D 시점 초기화" : "보기 초기화 (0)"}
              onClick={() => {
                if (mode === "volume" && volumePane === 3) {
                  setVolumeCommand3D((cur) => ({ type: "reset3d", nonce: (cur?.nonce ?? 0) + 1 }));
                } else {
                  reset();
                }
              }}
            >
              초기화
            </button>
          )}
          <span className="ribbon-sep" aria-hidden="true" />
          <button
            type="button"
            disabled={!frame || reportBusy}
            className="primary"
            onClick={() => void saveReport()}
          >
            <Save size={14} /> 저장
          </button>
          <button
            type="button"
            title="영상 집중 보기 (좌우 패널 접기/펼치기)"
            aria-pressed={!leftVisible && !rightVisible}
            className={!leftVisible && !rightVisible ? "selected" : ""}
            onClick={() => {
              const focusOn = leftVisible || rightVisible;
              setLeftVisible(!focusOn);
              setRightVisible(!focusOn);
            }}
          >
            <Maximize size={14} />{" "}
            {!leftVisible && !rightVisible ? "패널 열기" : "집중 보기"}
          </button>
          <button
            type="button"
            aria-label={leftVisible ? "좌측 검사 목록 숨기기" : "좌측 검사 목록 열기"}
            aria-pressed={leftVisible}
            title={leftVisible ? "좌측 검사·시리즈 목록 숨기기" : "좌측 검사·시리즈 목록 열기"}
            onClick={() => setLeftVisible((n) => !n)}
          >
            {leftVisible ? <PanelLeftClose size={15} /> : <PanelLeftOpen size={15} />}
          </button>
          <button
            type="button"
            aria-label={rightVisible ? "우측 작업 패널 숨기기" : "우측 작업 패널 열기"}
            aria-pressed={rightVisible}
            title={rightVisible ? "우측 판독·작업 패널 숨기기" : "우측 판독·작업 패널 열기"}
            onClick={() => setRightVisible((n) => !n)}
          >
            {rightVisible ? <PanelRightClose size={15} /> : <PanelRightOpen size={15} />}
          </button>
        </div>}
        {study && <div className="patient-banner">
          {pane ? (
            <>
              <strong>{pane.source.metadata.name || "이름 미상"}</strong>
              <span>
                {pane.source.study.patient_id} · {pane.source.study.issuer}
              </span>
              <span>
                {pane.source.metadata.sex || "성별 미상"} /{" "}
                {pane.source.metadata.birth || "생년월일 미상"}
              </span>
              <span>Accession {pane.source.metadata.accession || "미상"}</span>
              <span>
                {pane.source.metadata.description || "검사 설명 미상"}
              </span>
              <span className="badge">
                {pane.source.modality} ·{" "}
                {pane.source.metadata.acquired || "촬영일 미상"}
              </span>
              <span className="badge warning">
                {frame && reportDirty(frame.report)
                  ? "미저장 초안"
                  : `Rev ${frame?.report.revision || 0}`}
              </span>
            </>
          ) : (
            <>
              <strong>{study.patient_id}</strong>
              <span>{study.issuer}</span>
              <span>검사 {study.study_id}</span>
            </>
          )}
        </div>}
      </header>
      {(notice || storageWarning || busy) && (() => {
        const msg = busy || notice || storageWarning;
        const severity =
          busy
            ? "info"
            : /실패|오류|거절|차단|충돌|만료|다릅니다|초과|불일치|없습니다|권한/.test(
                  msg,
                )
              ? "critical"
              : storageWarning || /주의|제한|대기|미상|만 적용|먼저|보존/.test(msg)
                ? "warning"
                : "info";
          return (
            <div
              className={`notice notice-${severity}`}
              role={severity === "critical" ? "alert" : "status"}
            >
              <span className="notice-tag">
                {severity === "critical"
                  ? "위험/오류"
                  : severity === "warning"
                    ? "주의"
                    : "안내"}
              </span>
              <span>{msg}</span>
              {notice && retryOpen.current && (
                <button onClick={() => retryOpen.current?.()}>
                  영상 조회 다시 시도
                </button>
              )}
              <button
                aria-label="안내 닫기"
                onClick={() => {
                  setNotice("");
                  setStorageWarning("");
                }}
              >
                ×
              </button>
            </div>
          );
        })()}
      {importError && (
        <div role="alert" className="warning">
          원본 등록 상태를 확인할 수 없습니다. {importError}{" "}
          <button type="button" onClick={() => setImportCheckAttempt((attempt) => attempt + 1)}>
            등록 상태 다시 조회
          </button>
        </div>
      )}
      {partialImport && (
        <p role="status" className="warning">
          부분 등록 · 원본 {partialImport.saved}/{partialImport.total}개 저장 · 전체 등록 뒤 MPR/3D를 열 수 있습니다.
        </p>
      )}
      {!study ? (
        <Worklist
          key={refresh}
          api={api}
          onStudy={(selected) => void loadStudy(selected)}
          onUpload={() => setDialog("register")}
          onArchive={() => setDialog("archive")}
          onAdmin={(tab) => {
            setAdminTab(tab);
            setDialog("admin");
          }}
          reportPreview={<ReportTemplatePreview />}
        />
      ) : (
        <main
          id="main-content"
          tabIndex={-1}
          className={`workstation ${leftVisible ? "" : "left-hidden"} ${rightVisible ? "" : "right-hidden"}`}
        >
          <h1 className="sr-only">영상 워크스테이션</h1>
          {leftVisible && (
            <aside className="series-panel" aria-label="시리즈 목록">
              <div className="panel-heading">
                <h2>현재 검사</h2>
                <div className="panel-heading-actions">
                  <button
                    type="button"
                    aria-label="시리즈 새로고침"
                    title="시리즈 새로고침"
                    onClick={() =>
                      protect(
                        "현재 검사를 새로고침할까요?",
                        () => void loadStudy(study),
                      )
                    }
                  >
                    ↻
                  </button>
                  <button
                    type="button"
                    aria-label="좌측 패널 숨기기"
                    title="좌측 패널 숨기기"
                    onClick={() => setLeftVisible(false)}
                  >
                    <PanelLeftClose size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>
              <details>
                <summary>검사 식별 정보</summary>
                <code>{study.study_id}</code>
              </details>
              <label>
                불러온 시리즈의 영상 종류
                <select
                  value={filterModality}
                  onChange={(e) => setFilterModality(e.target.value)}
                >
                  <option value="">전체</option>
                  {[
                    ...new Set(
                      series.map((s) => s.series.modality).filter(Boolean),
                    ),
                  ].map((m) => (
                    <option key={m}>{m}</option>
                  ))}
                </select>
              </label>
              <p className="hint">현재 조회한 검사 범위</p>
              {seriesStatus === "loading" ? (
                <p role="status">시리즈 조회 중…</p>
              ) : seriesStatus === "failed" ? (
                <p className="error">
                  시리즈 조회 실패 · 위 안내에서 원인을 확인하세요.
                </p>
              ) : !series.length ? (
                <p>검사에 시리즈가 없습니다.</p>
              ) : (
                series
                  .filter(
                    (item) =>
                      !filterModality ||
                      item.series.modality === filterModality,
                  )
                  .map((item) => (
                    <section
                      className="series-card"
                      key={item.series.series_id}
                    >
                      <button
                        className={`series-title ${panes[0]?.source.series.series_id === item.series.series_id ? "mapped-first" : ""} ${panes[1]?.source.series.series_id === item.series.series_id ? "mapped-second" : ""}`}
                        draggable={item.instances.length > 0}
                        onDragStart={(e) => {
                          if (!item.instances[0]) return;
                          e.dataTransfer.setData(
                            "application/x-pacs-instance",
                            JSON.stringify({ series: item.series, instance: item.instances[0] }),
                          );
                        }}
                        onDoubleClick={() => {
                          if (item.instances[0]) chooseInstance(item.series, item.instances[0]);
                        }}
                        onClick={() => void loadInstances(item.series, study)}
                      >
                        <span className="modality-icon">
                          {item.series.modality || "DCM"}
                        </span>
                        <strong>
                          {item.series.body_region || "부위 미상"}
                          <small>…{item.series.series_id.slice(-10)}</small>
                        </strong>
                        <ChevronDown size={14} />
                      </button>
                      {item.busy && <p role="status">영상 목록 조회 중…</p>}
                      {item.error && (
                        <p className="warning">
                          {item.error}{" "}
                          <button
                            onClick={() =>
                              void loadInstances(item.series, study)
                            }
                          >
                            재시도
                          </button>
                        </p>
                      )}
                      {item.instances.map((instance, index) => (
                        <button
                          className={`instance-card ${pane?.source.instance.sop_uid === instance.sop_uid ? "selected" : ""} ${panes[0]?.source.instance.sop_uid === instance.sop_uid ? "mapped-first" : ""} ${panes[1]?.source.instance.sop_uid === instance.sop_uid ? "mapped-second" : ""}`}
                          draggable
                          key={instance.sop_uid}
                          onDragStart={(e) =>
                            e.dataTransfer.setData(
                              "application/x-pacs-instance",
                              JSON.stringify({ series: item.series, instance }),
                            )
                          }
                          onClick={() => chooseInstance(item.series, instance)}
                        >
                          <span className="thumbnail">
                            <SourceThumbnail
                              api={api}
                              study={study}
                              series={item.series}
                              instance={instance}
                            />
                            <small>{index + 1}</small>
                          </span>
                          <span>
                            {instance.modality ||
                              item.series.modality ||
                              "DICOM"}
                            <small>…{instance.sop_uid.slice(-8)}</small>
                            <small>{instance.frame_count || 1} 프레임</small>
                            <small className="pane-mapping">
                              {panes
                                .map((p, i) =>
                                  p &&
                                  p.source.study.study_id === study.study_id &&
                                  p.source.series.series_id ===
                                    item.series.series_id &&
                                  p.source.instance.sop_uid === instance.sop_uid
                                    ? `창 ${i + 1}`
                                    : "",
                                )
                                .filter(Boolean)
                                .join(" · ")}
                            </small>
                          </span>
                        </button>
                      ))}
                      {item.next && (
                        <button
                          className="full"
                          disabled={item.busy}
                          onClick={() =>
                            void loadInstances(
                              item.series,
                              study,
                              false,
                              studyEpoch.current,
                              item.next,
                            )
                          }
                        >
                          다음 영상 페이지
                        </button>
                      )}
                    </section>
                  ))
              )}
              <button className="full" onClick={() => setDialog("archive")}>
                Orthanc 보관소
              </button>
              <button className="full" onClick={() => setDialog("register")}>
                원본 / 검사 등록
              </button>
              {mode === "stack" && <>
              <button
                className="full"
                disabled={!pane}
                onClick={() => void loadPrior()}
              >
                같은 환자 다른 검사
              </button>
              <details>
                <summary>보기 조작</summary>
                {frame && (
                  <div className="coordinate-grid">
                    <label>
                      확대 배율
                      <input
                        type="number"
                        min="0.1"
                        max="10"
                        step="0.1"
                        value={frame.view.zoom}
                        onChange={(e) => {
                          const n = e.target.valueAsNumber;
                          if (n >= 0.1 && n <= 10)
                            viewChange({ ...frame.view, zoom: n });
                        }}
                      />
                    </label>
                    {([0, 1] as const).map((axis) => (
                      <label key={axis}>
                        {axis === 0 ? "가로 이동 (px)" : "세로 이동 (px)"}
                        <input
                          type="number"
                          step="10"
                          value={frame.view.pan[axis]}
                          onChange={(e) => {
                            const n = e.target.valueAsNumber;
                            if (Number.isFinite(n))
                              viewChange({
                                ...frame.view,
                                pan:
                                  axis === 0
                                    ? [n, frame.view.pan[1]]
                                    : [frame.view.pan[0], n],
                              });
                          }}
                        />
                      </label>
                    ))}
                    <label>
                      Window Center
                      <input
                        type="number"
                        step="1"
                        value={
                          frame.view.center ??
                          frame.context?.window_center ??
                          40
                        }
                        onChange={(e) => {
                          const n = e.target.valueAsNumber;
                          if (Number.isFinite(n))
                            viewChange({
                              ...frame.view,
                              center: n,
                              width:
                                frame.view.width ??
                                frame.context?.window_width ??
                                400,
                            });
                        }}
                      />
                    </label>
                    <label>
                      Window Width
                      <input
                        type="number"
                        min="1"
                        step="1"
                        value={
                          frame.view.width ?? frame.context?.window_width ?? 400
                        }
                        onChange={(e) => {
                          const n = e.target.valueAsNumber;
                          if (n >= 1)
                            viewChange({
                              ...frame.view,
                              width: n,
                              center:
                                frame.view.center ??
                                frame.context?.window_center ??
                                40,
                            });
                        }}
                      />
                    </label>
                  </div>
                )}
                <div className="actions wrap">
                  <button
                    disabled={!frame}
                    onClick={() =>
                      frame &&
                      viewChange({
                        ...frame.view,
                        turns: (frame.view.turns + 1) % 4,
                      })
                    }
                  >
                    <RotateCw size={14} /> 90°
                  </button>
                  <button
                    disabled={!frame}
                    onClick={() =>
                      frame &&
                      viewChange({ ...frame.view, flipH: !frame.view.flipH })
                    }
                  >
                    좌우 반전
                  </button>
                  <button
                    disabled={!frame}
                    onClick={() =>
                      frame &&
                      viewChange({ ...frame.view, flipV: !frame.view.flipV })
                    }
                  >
                    상하 반전
                  </button>
                  <button
                    disabled={!frame}
                    onClick={() =>
                      frame &&
                      viewChange({ ...frame.view, invert: !frame.view.invert })
                    }
                  >
                    명암 반전
                  </button>
                  <button onClick={() => setOverlays((n) => !n)}>
                    {overlays ? "오버레이 숨기기" : "오버레이 표시"}
                  </button>
                  <button
                    disabled={
                      !panes[0] ||
                      !panes[1] ||
                      !sameDicomSource(panes[0].source, panes[1].source)
                    }
                    aria-pressed={linked}
                    onClick={() => setLinked((n) => !n)}
                  >
                    동일 원본 프레임 동기화
                  </button>
                </div>
                <p className="hint">
                  동일 원본끼리 보기 설정과 프레임 이동을 연결할 수 있습니다.
                  서로 다른 검사나 시리즈는 창마다 프레임과 보기 설정을 조절합니다.
                  ROI 통계와 처리 결과 저장은 검토 / 처리 탭에서
                  사용할 수 있습니다. 자유 회전, 각도기, 펜, 원/타원, 메모,
                  스냅샷 도구를 상단 리본에서 바로 사용할 수 있습니다.
                </p>
              </details>
              </>}
            </aside>
          )}
          <section
            ref={stageRef}
            className="viewer-stage"
            aria-label="영상 작업 공간"
          >
            {pane && (
              <div className="tool-guide-bar" role="status">
                <span tabIndex={0}>
                  {volumeMode === "vtk"
                    ? volumePane === 3
                      ? `3D Volume 선택됨 | 단축키 Q: 회전, W: 확대, E: 이동, R: 전체 맞춤, 1~4: 뷰 선택 | 방향 큐브: 면·모서리 클릭, 링 끌기 회전 | 현재: ${volumeTool3D === "rotate" ? "회전" : volumeTool3D === "zoom" ? "확대 및 축소" : "이동"}`
                      : `${VOLUME_PANE_LABELS[volumePane]} 선택됨 | 단축키 Q: 밝기·대비(W/L), W: 확대, E: 이동, R: 초기화, 휠: 단면 이동, 1~4: 뷰 선택 | 현재: ${mprTool === "window" ? "밝기·대비(W/L)" : mprTool === "zoom" ? "확대 및 축소" : "이동"}`
                    : volumeMode === "fallback"
                      ? "서버 2D MPR에서 평면과 단면을 선택할 수 있습니다."
                      : volumeMode === "preview"
                        ? "단면 미리보기입니다. 볼륨이 준비되면 3D를 조작할 수 있습니다."
                        : toolGuideText[tool]}
                </span>
                {volumeKey && !volumeVisible && <span>3D 볼륨 준비 중</span>}
                {!volumeKey && (
                  <div className="guide-quick">
                    {pane.source.frameCount > 1 && (
                      <button
                        type="button"
                        className={cine ? "selected" : ""}
                        onClick={() => setCine((n) => !n)}
                      >
                        <Play size={12} /> {cine ? "정지" : "Cine"}
                      </button>
                    )}
                    <button
                      type="button"
                      className={frame?.keyImage ? "selected" : ""}
                      onClick={toggleKeyImage}
                    >
                      <Star size={12} />{" "}
                      {frame?.keyImage ? "Key 지정됨" : "Key"}
                    </button>
                  </div>
                )}
              </div>
            )}
            {volumeKey && pane && (
              <ErrorBoundary
                title="3D / MPR 렌더링 안전 복구"
                description="3D 볼륨 렌더링 중 메모리 또는 그래픽 오류가 발생했습니다. 2D 워크스테이션과 저장된 데이터는 안전하게 유지됩니다."
                fallbackActionLabel="2D 뷰어로 복귀"
                onFallbackAction={returnToStack}
                resetKey={volumeKey}
              >
                <Suspense fallback={null}>
                  <VolumeView
                    key={volumeKey}
                    source={pane.source}
                    frames={annotationsHidden ? undefined : pane.frames}
                    api={api}
                    indexedOriginals={indexedStack?.length ? indexedStack : null}
                    activeTool={mprTool}
                    selectedPane={volumePane}
                    onSelectPane={setVolumePane}
                    tool3D={volumeTool3D}
                    onTool3DChange={setVolumeTool3D}
                    command3D={volumeCommand3D}
                    toolbarHost={volumeToolbarHost}
                    windowLevel={{
                      center: frame?.view.center ?? null,
                      width: frame?.view.width ?? null,
                    }}
                    lut={frame?.view.lut ?? "grayscale"}
                    resetNonce={volumeResetNonce}
                    onBackTo2D={returnToStack}
                    entry={volumeEntry.current}
                    onSliceChange={onVolumeSlice}
                    onError={fail}
                    boxes={dental.boxes}
                    boxLabel={dental.boxLabel}
                    target={dental.target}
                    onPosition={dental.onPosition}
                    pending={!volumeVisible}
                    onReady={onVolumeReady}
                  />
                </Suspense>
              </ErrorBoundary>
            )}
            {!volumeVisible && (
              <div className={`viewport-grid layout-${layout}`}>
                {Array.from({ length: count }, (_, index) => (
                  <div
                    className="viewport-slot"
                    key={index}
                    onDragOver={(e) => {
                      if (
                        e.dataTransfer.types.includes(
                          "application/x-pacs-instance",
                        )
                      )
                        e.preventDefault();
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      try {
                        const value = JSON.parse(
                          e.dataTransfer.getData("application/x-pacs-instance"),
                        );
                        const found = series.find(
                          (item) =>
                            item.series.series_id === value.series.series_id,
                        );
                        const instance = found?.instances.find(
                          (i) => i.sop_uid === value.instance.sop_uid,
                        );
                        if (found && instance)
                          chooseInstance(found.series, instance, index);
                      } catch {
                        /* Unknown drag payload is ignored. */
                      }
                    }}
                  >
                    <PaneSourcePicker
                      api={api}
                      study={panes[index]?.source.study || study}
                      source={panes[index]?.source}
                      index={index}
                      onOpen={(selectedSeries, instance) => {
                        const selectedStudy =
                          panes[index]?.source.study || study;
                        protect(
                          `영상 ${index + 1}의 원본을 바꿀까요?`,
                          () => {
                            void openImage(
                              selectedStudy,
                              selectedSeries,
                              instance,
                              index,
                            );
                            // QA: slice navigation needs this series' instance list in the
                            // workstation state; the pane picker keeps its own copy.
                            const known = series.find(
                              (row) =>
                                row.series.series_id ===
                                selectedSeries.series_id,
                            );
                            if (
                              known &&
                              !known.instances.length &&
                              !known.busy &&
                              selectedStudy.study_id === study?.study_id
                            )
                              void loadInstances(selectedSeries, selectedStudy);
                          },
                          index,
                        );
                      }}
                    />
                    {index === active && stackOrderFailed && (
                      <p role="status" className="warning">
                        슬라이스 순서를 불러오지 못했습니다. {" "}
                        <button type="button" onClick={() => setNativeStack(null)}>
                          슬라이스 순서 다시 불러오기
                        </button>
                      </p>
                    )}
                    {panes[index] ? (
                      <Viewport
                        pane={panes[index]!}
                        active={active === index}
                        tool={tool}
                        api={api}
                        overlays={overlays}
                        scoutRatio={
                          scoutEnabled &&
                          count > 1 &&
                          index !== active &&
                          pane &&
                          panes[index] &&
                          sameDicomSource(panes[index]!.source, pane.source) &&
                          pane.source.frameCount > 1
                            ? pane.frame / (pane.source.frameCount - 1)
                            : null
                        }
                        onActive={() => {
                          setActive(index);
                          setCine(false);
                        }}
                        onFrame={(n) => frameChange(index, n)}
                        onFrameDisplayed={(frameIndex) => {
                          const p = state.current.panes[index];
                          if (p) {
                            renderedFrameRef.current[index] = {
                              hash: p.source.hash,
                              frame: frameIndex,
                              at: Date.now(),
                            };
                          }
                        }}
                        onView={(value) => {
                          if (index === active) viewChange(value);
                        }}
                        centerReader={index === active ? centerReader : undefined}
                        restoreCenter={stackFocus?.index === index &&
                          stackFocus.sopUid === panes[index]?.source.instance.sop_uid &&
                          stackFocus.frame === panes[index]?.frame ? stackFocus.pixel : undefined}
                        onCenterRestored={() => setStackFocus(null)}
                        onStackStep={index === active && currentNativeSlice >= 0 ? stepNativeStack : undefined}
                        onGeometry={(geometry, profile) => {
                          if (index === active && !annotationsHidden) void measure(geometry, profile);
                        }}
                        onUpdateAnnotation={(annotationId, geometry) => {
                          if (index === active && !annotationsHidden)
                            void updateAnnotation(annotationId, geometry);
                        }}
                        onDrawing={(drawing) => {
                          if (index === active && !annotationsHidden) addDrawing(drawing);
                        }}
                        onUpdateDrawing={(drawing) => {
                          if (index === active && !annotationsHidden) updateDrawing(drawing);
                        }}
                        drawColor={drawColor}
                        onDrawColorChange={(nextColor) => {
                          setDrawColor(nextColor);
                          try {
                            localStorage.setItem("pacs_draw_color", nextColor);
                          } catch {
                            /* ignore */
                          }
                        }}
                        annotationsHidden={annotationsHidden}
                        annotationsLocked={annotationsLocked}
                        onToggleAnnotationsHidden={toggleAnnotations}
                        onToggleAnnotationsLocked={() =>
                          setAnnotationsLocked((v) => !v)
                        }
                        stampMode={stampMode}
                        onStampModeChange={setStampMode}
                        magicWandTolerance={magicWandTolerance}
                        onMagicWandToleranceChange={setMagicWandTolerance}
                        manualSpacingMm={
                          panes[index]
                            ? manualSpacingBySeries[
                                panes[index]!.source.series.series_id
                              ] ?? null
                            : null
                        }
                        onManualSpacingChange={(mm) => {
                          const sid = panes[index]?.source.series.series_id;
                          if (!sid) return;
                          setManualSpacingBySeries((old) => {
                            const next = { ...old };
                            if (mm === null) delete next[sid];
                            else next[sid] = mm;
                            return next;
                          });
                          const rescaledDrawing = (
                            d: DrawingOverlay,
                            sp: number | null,
                          ): DrawingOverlay => {
                            if (d.kind === "ref_line") {
                              const seg = computeSegmentLength(
                                d.points[0],
                                d.points[1],
                                sp,
                                sp,
                              );
                              const orientLabel =
                                d.orientation === "horizontal" ? "수평" : "수직";
                              return {
                                ...d,
                                deltaPx: seg.px,
                                deltaMm: seg.mm,
                                label:
                                  seg.mm !== null
                                    ? `${orientLabel} 기준선 ${seg.mm} mm`
                                    : `${orientLabel} 기준선 ${seg.px} px`,
                              };
                            }
                            if (d.kind === "ellipse") {
                              const m = computeEllipseMetrics(d.bounds, sp, sp);
                              return {
                                ...d,
                                ...m,
                                label: `타원 ROI ${m.areaMm2 !== null ? `${m.areaMm2} mm²` : `${m.areaPx} px²`}`,
                              };
                            }
                            if (d.kind === "polygon") {
                              const m = computePolygonMetrics(d.points, sp, sp);
                              return {
                                ...d,
                                ...m,
                                label: `다각 ROI ${m.areaMm2 !== null ? `${m.areaMm2} mm²` : `${m.areaPx} px²`}`,
                              };
                            }
                            if (d.kind === "freehand_roi") {
                              const m = computePolygonMetrics(d.points, sp, sp);
                              return {
                                ...d,
                                ...m,
                                label: `자유 ROI ${m.areaMm2 !== null ? `${m.areaMm2} mm²` : `${m.areaPx} px²`}`,
                              };
                            }
                            if (d.kind === "polyline") {
                              const m = computePolylineLength(d.points, sp, sp);
                              return {
                                ...d,
                                ...m,
                                label: `꺾은선 길이 ${m.lengthMm !== null ? `${m.lengthMm} mm` : `${m.lengthPx} px`}`,
                              };
                            }
                            if (d.kind === "bidirectional") {
                              const l = computeSegmentLength(
                                d.longAxis[0],
                                d.longAxis[1],
                                sp,
                                sp,
                              );
                              const s = computeSegmentLength(
                                d.shortAxis[0],
                                d.shortAxis[1],
                                sp,
                                sp,
                              );
                              return {
                                ...d,
                                longPx: l.px,
                                shortPx: s.px,
                                longMm: l.mm,
                                shortMm: s.mm,
                                label:
                                  l.mm !== null && s.mm !== null
                                    ? `RECIST ${l.mm} × ${s.mm} mm`
                                    : `RECIST ${l.px} × ${s.px} px`,
                              };
                            }
                            if (d.kind === "circle3") {
                              const fit = computeCircumcircle(
                                d.points[0],
                                d.points[1],
                                d.points[2],
                                sp,
                                sp,
                              );
                              if (!fit) return d;
                              return {
                                ...d,
                                radiusPx: fit.radiusPx,
                                radiusMm: fit.radiusMm,
                                label:
                                  fit.radiusMm !== null
                                    ? `3점 원 R=${fit.radiusMm} mm (D=${Math.round(fit.radiusMm * 20) / 10} mm)`
                                    : `3점 원 R=${fit.radiusPx} px`,
                              };
                            }
                            if (d.kind === "magic_wand") {
                              const areaMm2 =
                                sp !== null
                                  ? Math.round(d.areaPx * sp * sp * 10) / 10
                                  : null;
                              return {
                                ...d,
                                areaMm2,
                                label: `매직완드 ROI ${areaMm2 !== null ? `${areaMm2} mm²` : `${d.areaPx} px²`} (±${d.tolerance})`,
                              };
                            }
                            return d;
                          };
                          setPanes((old) =>
                            old.map((p) => {
                              if (!p || p.source.series.series_id !== sid)
                                return p;
                              const nextFrames: Record<number, FrameDraft> = {};
                              for (const [k, f] of Object.entries(p.frames)) {
                                nextFrames[Number(k)] = f.drawings?.length
                                  ? {
                                      ...f,
                                      drawings: f.drawings.map((d) =>
                                        rescaledDrawing(d, mm),
                                      ),
                                    }
                                  : f;
                              }
                              return { ...p, frames: nextFrames };
                            }),
                          );
                        }}
                        segBrushRadius={segBrushRadius}
                        segBrushErase={segBrushErase}
                        segThresholdRange={segThresholdRange}
                        onSegBrushConfigChange={(cfg) => {
                          if (cfg.radius !== undefined)
                            setSegBrushRadius(cfg.radius);
                          if (cfg.erase !== undefined)
                            setSegBrushErase(cfg.erase);
                          if (cfg.thresholdRange !== undefined)
                            setSegThresholdRange(cfg.thresholdRange);
                        }}
                        segMasks={
                          panes[index]
                            ? segMasksBySeries[
                                panes[index]!.source.series.series_id
                              ]
                            : undefined
                        }
                        segVersion={segVersion}
                        onSegMaskPaint={(frameIndex, mask) => {
                          const sid = panes[index]?.source.series.series_id;
                          if (!sid) return;
                          setSegMasksBySeries((old) => ({
                            ...old,
                            [sid]: {
                              ...(old[sid] || {}),
                              [frameIndex]: mask,
                            },
                          }));
                          setSegVersion((v) => v + 1);
                        }}
                        onSegClear={() => {
                          const sid = panes[index]?.source.series.series_id;
                          if (!sid) return;
                          setSegMasksBySeries((old) => {
                            const next = { ...old };
                            delete next[sid];
                            return next;
                          });
                          setSegVersion((v) => v + 1);
                        }}
                        onVisibilityChange={(hiddenObjectIds) => setPanes((old) => old.map((p,i) => i === index && p ? {...p,selected:null,frames:{...p.frames,[p.frame]:{...p.frames[p.frame],hiddenObjectIds}}} : p))}
                        onErase={(targetId) => {
                          if (index === active) eraseById(targetId);
                        }}
                        onSelect={(selected) =>
                          setPanes((old) =>
                            old.map((p, i) =>
                              i === index && p
                                ? { ...p, selected: selected || null }
                                : p,
                            ),
                          )
                        }
                        onToolChange={(nextTool) => {
                          selectTool(nextTool);
                          setOpenToolMenu("");
                        }}
                        onResetView={() => {
                          if (index === active) reset();
                        }}
                        onUndo={() => {
                          if (index === active) undoFrame();
                        }}
                        focusMode={!leftVisible && !rightVisible}
                        mouseProfile={mouseProfile}
                        onMouseProfileChange={(nextProfile) => {
                          setMouseProfile(nextProfile);
                          try {
                            localStorage.setItem("pacs_mouse_profile", nextProfile);
                          } catch {
                            /* ignore */
                          }
                        }}
                        seriesOptions={series.map((item, sIdx) => ({
                          id: item.series.series_id,
                          label: `S${sIdx + 1} · ${item.series.modality || "DICOM"} ${item.series.body_region || ""}`.trim(),
                          active:
                            panes[index]?.source.series.series_id ===
                            item.series.series_id,
                        }))}
                        onSwitchSeries={(targetSeriesId) => {
                          const found = series.find(
                            (item) => item.series.series_id === targetSeriesId,
                          );
                          if (!found) return;
                          if (found.instances.length > 0) {
                            chooseInstance(found.series, found.instances[0], index);
                          } else if (study) {
                            void loadInstances(found.series, study, true);
                          }
                        }}
                        onToggleFocus={() => {
                          const focusOn = leftVisible || rightVisible;
                          setLeftVisible(!focusOn);
                          setRightVisible(!focusOn);
                        }}
                        onError={(text) => setNotice(text)}
                      />
                    ) : (
                      <button
                        className="empty-viewport"
                        onClick={() => setActive(index)}
                        aria-pressed={active === index}
                      >
                        <Maximize size={30} />
                        <strong>영상 {index + 1}</strong>
                        <span>
                          {busy
                            ? "원본 조회 중 또는 다른 창 선택 가능"
                            : "왼쪽 원본을 선택하거나 이 창으로 끌어오세요"}
                        </span>
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
          {rightVisible && (
            <aside className="reading-panel" aria-label="판독 패널">
              <div className="reading-panel-header">
                <div
                  className="tabs"
                  role="tablist"
                  aria-label="판독 기능"
                onKeyDown={(e) => {
                  const order = ["measure", "report", "audit", "processing"];
                  if (dental.available) order.push("dental");
                  const idx = order.indexOf(rightTab);
                  if (idx < 0) return;
                  let nextIdx = -1;
                  if (e.key === "ArrowRight") nextIdx = (idx + 1) % order.length;
                  else if (e.key === "ArrowLeft")
                    nextIdx = (idx - 1 + order.length) % order.length;
                  else if (e.key === "Home") nextIdx = 0;
                  else if (e.key === "End") nextIdx = order.length - 1;
                  if (nextIdx >= 0) {
                    e.preventDefault();
                    setRightTab(order[nextIdx]);
                    const tabButtons =
                      e.currentTarget.querySelectorAll<HTMLButtonElement>(
                        'button[role="tab"]',
                      );
                    tabButtons[nextIdx]?.focus();
                  }
                }}
              >
                <button
                  role="tab"
                  tabIndex={rightTab === "measure" ? 0 : -1}
                  aria-selected={rightTab === "measure"}
                  aria-label="측정 추적"
                  title="측정 추적"
                  className={rightTab === "measure" ? "selected" : ""}
                  onClick={() => setRightTab("measure")}
                >
                  측정
                </button>
                <button
                  role="tab"
                  tabIndex={rightTab === "report" ? 0 : -1}
                  aria-selected={rightTab === "report"}
                  aria-label="판독 보고서"
                  title="판독 보고서"
                  className={rightTab === "report" ? "selected" : ""}
                  onClick={() => setRightTab("report")}
                >
                  보고서
                </button>
                <button
                  role="tab"
                  tabIndex={rightTab === "audit" ? 0 : -1}
                  aria-selected={rightTab === "audit"}
                  aria-label="감사 / 반출"
                  title="감사 / 반출"
                  className={rightTab === "audit" ? "selected" : ""}
                  onClick={() => setRightTab("audit")}
                >
                  감사
                </button>
                <button
                  role="tab"
                  tabIndex={rightTab === "processing" ? 0 : -1}
                  aria-selected={rightTab === "processing"}
                  aria-label="검토 / 처리"
                  title="검토 / 처리"
                  className={rightTab === "processing" ? "selected" : ""}
                  onClick={() => setRightTab("processing")}
                >
                  처리
                </button>
                {dental.available && (
                  <button
                    role="tab"
                    tabIndex={rightTab === "dental" ? 0 : -1}
                    aria-selected={rightTab === "dental"}
                    className={rightTab === "dental" ? "selected" : ""}
                    onClick={() => setRightTab("dental")}
                  >
                    치과
                  </button>
                )}
                </div>
                <button
                  type="button"
                  className="panel-hide-btn"
                  aria-label="우측 패널 숨기기"
                  title="우측 패널 숨기기"
                  onClick={() => setRightVisible(false)}
                >
                  <PanelRightClose size={14} aria-hidden="true" />
                </button>
              </div>
              {rightTab === "dental" && dental.available && pane ? (
                <DentalPanel
                  key={dental.seriesKey}
                  source={pane.source}
                  api={api}
                  measurement={dental.measurement}
                  panorama={dental.panorama}
                  aiMode={dental.aiMode}
                  draft={dental.draft}
                  position={dental.position}
                  onDraft={dental.setDraft}
                  onMove={dental.moveTo}
                  activeFindingId={dental.target?.findingId}
                  canFit={volumeMode === "vtk"}
                  savedDraft={dental.savedDraft}
                  onForget={dental.forgetDraft}
                  storageFailed={dental.storageFailed}
                />
              ) : !frame ? (
                <p className="empty">영상을 열어 주세요.</p>
              ) : rightTab === "processing" ? (
                <ProcessingPanel
                  key={refKey(frame.ref)}
                  frame={frame}
                  api={api}
                  onUpdate={(update) => updateFrame(refKey(frame.ref), update)}
                  onDisplay={(displaymode) => {
                    setMode("stack");
                    setPanes((old) =>
                      old.map((p, i) =>
                        p && i === active ? { ...p, displaymode } : p,
                      ),
                    );
                  }}
                  onError={fail}
                />
              ) : rightTab === "report" ? (
                <ReportPanel
                  key={refKey(frame.ref)}
                  frame={frame}
                  busy={reportBusy || !frame.context}
                  onChange={(report) =>
                    updateFrame(refKey(frame.ref), (f) => ({ ...f, report }))
                  }
                  onSave={() => void saveReport()}
                  onResetPending={() =>
                    setGuard({
                      title: "전송 요청을 새로 준비할까요?",
                      message:
                        "기존 요청의 서버 저장을 취소하는 동작은 아닙니다. 입력한 초안은 유지하고 새 작업 ID로 저장을 준비합니다. 이미 저장되었다면 충돌을 확인한 후 최신 버전을 비교하세요.",
                      run: () =>
                        updateFrame(refKey(frame.ref), (f) => ({
                          ...f,
                          report: { ...f.report, pending: null },
                        })),
                    })
                  }
                  onHistory={history}
                  onLoad={(snapshot) => void loadReport(snapshot)}
                  onPdf={(snapshot, preview) => void pdf(snapshot, preview)}
                  onRebase={() =>
                    updateFrame(refKey(frame.ref), (f) =>
                      f.report.latest
                        ? {
                            ...f,
                            report: {
                              ...f.report,
                              version: f.report.latest.version_token,
                              revision: f.report.latest.revision,
                              pending: null,
                              latest: null,
                            },
                          }
                        : f,
                    )
                  }
                  onError={fail}
                />
              ) : rightTab === "measure" ? (
                <section className="panel-content">
                  <h2>측정 추적</h2>
                  <GeometryEntry
                    key={refKey(frame.ref)}
                    source={frame.ref}
                    onGeometry={(geometry, profile) =>
                      void measure(geometry, profile)
                    }
                  />
                  <p className="hint">
                    활성 원본 | 프레임 {pane!.frame + 1} | B 서버 검증 계산
                  </p>
                  {(() => {
                    const allItems = Object.values(pane!.frames).flatMap((f) =>
                      f.annotations.map((a) => ({
                        annotation: a,
                        frameIndex: f.ref.frame_index,
                      })),
                    );
                    if (allItems.length === 0)
                      return (
                        <p>선 또는 사각형 도구로 원본 영역에서 그리세요.</p>
                      );
                    return allItems.map(({ annotation: a, frameIndex }) => (
                      <article
                        className={`record ${pane?.selected === a.annotation_id && pane.frame === frameIndex ? "selected" : ""}`}
                        key={`${frameIndex}-${a.annotation_id}`}
                      >
                        <button
                          className="full"
                          onClick={() => {
                            setMode("stack");
                            if (pane && pane.frame !== frameIndex)
                              frameChange(active, frameIndex);
                            if (a.kind === "line")
                              void measure(
                                { kind: "line", points: a.points },
                                true,
                                a.source_ref,
                              );
                            viewChange({ ...frame.view, zoom: 1, pan: [0, 0] });
                            setPanes((old) =>
                              old.map((p, i) =>
                                p && i === active
                                  ? {
                                      ...p,
                                      frame: frameIndex,
                                      selected: a.annotation_id,
                                    }
                                  : p,
                              ),
                            );
                          }}
                        >
                          [Im {frameIndex + 1}] {a.label} ({formatMeasurement(a)}
                          {a.measurement.physical_value === null &&
                          manualSpacingBySeries[pane!.source.series.series_id]
                            ? ` · 수동 ${
                                a.kind === "line"
                                  ? `${(a.measurement.pixel_value * manualSpacingBySeries[pane!.source.series.series_id]!).toFixed(1)} mm`
                                  : `${(a.measurement.pixel_value * manualSpacingBySeries[pane!.source.series.series_id]! ** 2).toFixed(1)} mm²`
                              }`
                            : ""}
                          )
                        </button>
                        <label>
                          주석 이름
                          <input
                            value={a.label}
                            maxLength={128}
                            onChange={(e) => {
                              const targetRef = makeRef(
                                pane!.source,
                                session.uid,
                                __PACS_PROJECT_ID__,
                                frameIndex,
                              );
                              updateFrame(refKey(targetRef), (f) => ({
                                ...f,
                                annotations: f.annotations.map((item) =>
                                  item.annotation_id === a.annotation_id
                                    ? { ...item, label: e.target.value }
                                    : item,
                                ),
                              }));
                            }}
                          />
                        </label>
                        <small>
                          {a.measurement.method_version} |{" "}
                          {a.measurement.calibration_status}
                        </small>
                      </article>
                    ));
                  })()}
                  {(() => {
                    const allDrawings = Object.values(pane!.frames).flatMap(
                      (f) =>
                        (f.drawings || []).map((d) => ({
                          drawing: d,
                          frameIndex: f.ref.frame_index,
                        })),
                    );
                    if (allDrawings.length === 0) return null;
                    return (
                      <div className="drawing-records">
                        {allDrawings.map(({ drawing: d, frameIndex }) => (
                          <article
                            className={`record ${pane?.selected === d.id && pane.frame === frameIndex ? "selected" : ""}`}
                            key={`draw-${frameIndex}-${d.id}`}
                          >
                            <button
                              type="button"
                              className="drawing-row-main"
                              title={formatDrawingLabel(d)}
                              onClick={() => {
                                setMode("stack");
                                if (pane && pane.frame !== frameIndex)
                                  frameChange(active, frameIndex);
                                setPanes((old) =>
                                  old.map((p, i) =>
                                    p && i === active
                                      ? {
                                          ...p,
                                          frame: frameIndex,
                                          selected: d.id,
                                        }
                                      : p,
                                  ),
                                );
                              }}
                            >
                              <span className="drawing-row-im">Im {frameIndex + 1}</span>
                              <span
                                className="record-color-dot"
                                style={{ backgroundColor: d.color }}
                              />
                              <span className="drawing-row-text">
                                {formatDrawingLabel(d)}
                              </span>
                            </button>
                            <button
                              type="button"
                              className="drawing-row-del"
                              aria-label={`${formatDrawingLabel(d)} 삭제`}
                              title={
                                annotationsLocked
                                  ? "주석 잠금 상태에서는 삭제할 수 없습니다"
                                  : "삭제"
                              }
                              disabled={annotationsLocked}
                              onClick={() => {
                                if (annotationsLocked) {
                                  setNotice(
                                    "주석 잠금 상태입니다. 삭제하려면 잠금을 해제하세요.",
                                  );
                                  return;
                                }
                                if (pane && pane.frame !== frameIndex) {
                                  const targetRef = makeRef(
                                    pane.source,
                                    session.uid,
                                    __PACS_PROJECT_ID__,
                                    frameIndex,
                                  );
                                  const targetFrame = pane.frames[frameIndex];
                                  const nextDrawings = (
                                    targetFrame?.drawings || []
                                  ).filter((item) => item.id !== d.id);
                                  updateFrame(refKey(targetRef), (f) => ({
                                    ...f,
                                    drawings: nextDrawings,
                                  }));
                                  void syncOverlaysToCloud(
                                    targetRef,
                                    nextDrawings,
                                    Boolean(targetFrame?.keyImage),
                                  );
                                } else {
                                  eraseById(d.id);
                                }
                              }}
                            >
                              ×
                            </button>
                          </article>
                        ))}
                      </div>
                    );
                  })()}
                  {(() => {
                    const keyFrames = Object.values(pane!.frames)
                      .filter((f) => f.keyImage)
                      .sort((a, b) => a.ref.frame_index - b.ref.frame_index);
                    return (
                      <div className="key-strip">
                        <button
                          type="button"
                          className={keyOnly ? "preset-pill active" : "preset-pill"}
                          onClick={() => setKeyOnly((v) => !v)}
                        >
                          ★ Key Image ({keyFrames.length})
                        </button>
                        {keyFrames.map((kf) => (
                          <button
                            key={kf.ref.frame_index}
                            type="button"
                            className="preset-pill"
                            onClick={() => {
                              setMode("stack");
                              frameChange(active, kf.ref.frame_index);
                            }}
                          >
                            Im {kf.ref.frame_index + 1}
                          </button>
                        ))}
                      </div>
                    );
                  })()}
                  <div className="actions wrap">
                    <button disabled={!pane?.selected || annotationsHidden} onClick={removeAnnotation}>
                      선택한 주석 삭제
                    </button>
                    <button
                      disabled={
                        !frame.annotations.length &&
                        !(frame.drawings && frame.drawings.length)
                      }
                      onClick={clearAllFrameAnnotations}
                    >
                      현재 프레임 전체 초기화
                    </button>
                    <button
                      type="button"
                      disabled={!frame}
                      onClick={() =>
                        frame &&
                        void syncOverlaysToCloud(
                          frame.ref,
                          frame.drawings || [],
                          Boolean(frame.keyImage),
                        )
                      }
                    >
                      {overlaySyncState === "syncing"
                        ? "Firestore 동기화 중…"
                        : overlaySyncState === "synced"
                          ? "Firestore 동기화됨"
                          : overlaySyncState === "conflict"
                            ? "최신 버전 충돌 확인 필요"
                            : "Firestore 동기화"}
                    </button>
                    <button
                      type="button"
                      disabled={!pane}
                      onClick={() => pane && exportMeasurementsCsv(pane)}
                    >
                      <Download size={13} /> CSV
                    </button>
                    <button
                      type="button"
                      disabled={!pane}
                      onClick={() => pane && exportStructuredReportJson(pane)}
                    >
                      <Download size={13} /> SR JSON
                    </button>
                  </div>
                  {overlaySyncState && (
                    <small
                      className="hint"
                      role={
                        overlaySyncState === "conflict" || overlaySyncState === "local"
                          ? "alert"
                          : undefined
                      }
                    >
                      화면 주석 상태:{" "}
                      {overlaySyncState === "conflict"
                        ? "다른 창의 최신 버전과 충돌했습니다. 내 초안은 유지되며 자동 덮어쓰기는 하지 않았습니다."
                        : overlaySyncState === "local"
                          ? "Firestore 저장을 확인하지 못했습니다. 내 초안은 유지됩니다."
                          : overlaySyncState}
                    </small>
                  )}
                  {profile && profileRef === refKey(frame.ref) && (
                    <Profile data={profile} />
                  )}
                  <p className="warning">
                    주석은 보고서에 포함해 저장합니다. 원본 픽셀과 물리 단위는
                    B가 검증한 결과만 사용합니다.
                  </p>
                </section>
              ) : (
                <section className="panel-content">
                  <h2>감사 / 반출</h2>
                  <button
                    className="full"
                    onClick={() => {
                      setAdminTab("audit");
                      setDialog("admin");
                    }}
                  >
                    감사 로그
                  </button>
                  <button
                    className="full"
                    onClick={() => {
                      setAdminTab("holds");
                      setDialog("admin");
                    }}
                  >
                    보류 해결 / 이력
                  </button>
                  <button
                    className="full"
                    onClick={() => {
                      setAdminTab("roles");
                      setDialog("admin");
                    }}
                  >
                    역할 변경
                  </button>
                  <button className="full" onClick={requestExport}>
                    비식별 사본 반출
                  </button>
                  <details>
                    <summary>원본 참조 · 개발 정보</summary>
                    <pre>{JSON.stringify(frame.ref, null, 2)}</pre>
                  </details>
                  <p className="hint">
                    Lean 검증은 배포 시 코드 검증 결과이며 실시간 의료 정확성
                    상태가 아닙니다.
                  </p>
                </section>
              )}
            </aside>
          )}
        </main>
      )}
      {dialog === "register" && (
        <Register
          api={api}
          onClose={() => setDialog("")}
          onDone={(selected) => {
            setDialog("");
            protect("등록한 검사를 열까요?", () => void loadStudy(selected));
          }}
        />
      )}
      {dialog === "report-template" && (
        <Dialog
          title="검사 선택 전 보고서 미리보기"
          onClose={() => setDialog("")}
        >
          <ReportTemplatePreview />
        </Dialog>
      )}
      {dialog === "archive" && (
        <Archive
          api={api}
          onClose={() => setDialog("")}
          onImported={() => setRefresh((n) => n + 1)}
          onOpen={(source) => {
            setDialog("");
            protect(
              "가져온 WADO 원본을 열까요?",
              () => void loadStudy(source.study, source),
            );
          }}
        />
      )}
      {dialog === "admin" && (
        <Administration
          api={api}
          tab={adminTab}
          onClose={() => setDialog("")}
          onResolved={() => {
            setRefresh((n) => n + 1);
            setDialog("");
            if (study)
              protect(
                "보류 해결 후 현재 목록을 새로고침할까요?",
                () => void loadStudy(study),
              );
          }}
        />
      )}
      {dialog === "help" && <Help onClose={() => setDialog("")} />}
      {pdfPreview && (
        <Dialog
          title="저장된 보고서 PDF 미리보기"
          onClose={() => {
            URL.revokeObjectURL(pdfPreview.url);
            setPdfPreview(null);
          }}
        >
          <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="primary"
              onClick={() => download(pdfPreview.blob, pdfPreview.filename)}
            >
              PDF 내려받기
            </button>
            <button
              type="button"
              onClick={() => {
                try {
                  pdfIframeRef.current?.contentWindow?.print();
                } catch {
                  download(pdfPreview.blob, pdfPreview.filename);
                }
              }}
            >
              인쇄
            </button>
          </div>
          <iframe
            ref={pdfIframeRef}
            src={pdfPreview.url}
            title="저장된 보고서 PDF 미리보기"
            style={{
              width: "100%",
              height: "70vh",
              border: "1px solid #334155",
              borderRadius: 6,
              background: "#ffffff",
            }}
          />
        </Dialog>
      )}
      {dialog === "tags" && (
        <Dialog title="DICOM 태그 인스펙터" onClose={() => setDialog("")}>
          <label>
            태그 또는 키워드 검색
            <input
              autoFocus
              placeholder="예: 0028,0030 또는 PixelSpacing, Modality"
              value={tagFilter}
              onChange={(e) => setTagFilter(e.target.value)}
            />
          </label>
          <div className="tag-table-wrap">
            <table className="tag-table">
              <thead>
                <tr>
                  <th>Tag</th>
                  <th>Keyword</th>
                  <th>VR</th>
                  <th>Value</th>
                </tr>
              </thead>
              <tbody>
                {dicomTags
                  .filter((t) => {
                    const q = tagFilter.trim().toLowerCase();
                    if (!q) return true;
                    return (
                      t.tag.toLowerCase().includes(q) ||
                      t.name.toLowerCase().includes(q) ||
                      t.value.toLowerCase().includes(q)
                    );
                  })
                  .slice(0, 200)
                  .map((t) => (
                    <tr key={t.tag}>
                      <td><code>{t.tag}</code></td>
                      <td>{t.name}</td>
                      <td>{t.vr}</td>
                      <td>{t.value}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </Dialog>
      )}
      {dialog === "prior" && (
        <Dialog title="같은 환자의 다른 검사" onClose={() => setDialog("")}>
          <p>
            환자 ID와 발급 주체가 같은 검사만 표시합니다. 촬영일이 없는 검사를
            임의로 과거라고 분류하지 않습니다.
          </p>
          {prior === null ? (
            <p role="status">검사 조회 중…</p>
          ) : prior.length === 0 ? (
            <p>비교할 다른 검사가 없습니다.</p>
          ) : (
            prior.map((s) => (
              <button
                className="full record"
                key={s.study_id}
                onClick={() => void openPrior(s)}
              >
                {s.patient_id} · {s.issuer}
                <small>{s.study_id}</small>
                <small>촬영일 미상 · 오른쪽 창으로 열기</small>
              </button>
            ))
          )}
        </Dialog>
      )}
      {guard && (
        <Dialog title={guard.title} onClose={() => setGuard(null)}>
          <p>{guard.message}</p>
          <div className="actions">
            <button autoFocus onClick={() => setGuard(null)}>
              {guard.cancelLabel || "돌아가서 계속 편집"}
            </button>
            <button
              className={guard.discard ? "danger" : "primary"}
              onClick={() => {
                const action = guard.run;
                setGuard(null);
                action();
              }}
            >
              {guard.confirmLabel ||
                (guard.discard ? "초안 폐기 후 로그아웃" : "확인 후 계속")}
            </button>
          </div>
        </Dialog>
      )}
    </div>
  );
}
