import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronDown, ChevronUp, Minus, Plus, RotateCcw, RotateCw } from "lucide-react";
import { ApiClient, collectPages, query, seriesPath } from "../../shared/api";
import { boxLines, type Vec3 } from "../../shared/lib/geometry3d";
import {
  MPR_VIEWS,
  mprCross,
  mprScreenOffset,
  mprViewUp,
  type MprCross,
  cutVolumeScalars,
  obliqueNormalFromDegrees,
  projectFrameOverlaysTo3D,
  robustWindow,
  volumeAxisSpacing,
  volumeBounds,
  volumeContainsPoint,
  volumeEntryPoint,
  volumePresetTransfer,
  volumeSourceFrame,
  verifiedVolumeGeometry,
  type VolumePreset,
} from "./volume";
import { readVolumeResponse, type VolumePreview } from "./volumeStream";
import { OrientationCube } from "./OrientationCube";
import { viewForDirection } from "./cubeOrientation";
import {
  getCachedVolume,
  getInFlightVolume,
  getVolumeCacheKey,
  setCachedVolume,
} from "./volumeCache";
import {
  CROSS_REACH,
  loadVtk as vtk,
  planeNames,
  volumeErrorMessage,
} from "./volumeHelpers";
import {
  captureElementSnapshot,
  COLOR_LUT_PRESETS,
  computeThickSlabImage,
  type SlabMode,
} from "../../entities/measurement";
import type {
  ColorLut,
  DicomSource,
  FrameDraft,
  Instance,
  Point,
  Tool,
  VtkBundle,
} from "../../entities";

const AXES = [0, 1, 2] as const;
const FULL_CROP = [[0, 1], [0, 1], [0, 1]];
// 월드 좌표는 LPS라 X는 오른쪽→왼쪽, Y는 앞→뒤, Z는 아래→위다.
const CROP_AXES = [["좌우", "R→L"], ["앞뒤", "A→P"], ["상하", "I→S"]] as const;
const fallbackAxis = (plane: string) => plane === "sagittal" ? 0 : plane === "coronal" ? 1 : 2;
const CAMERA_STEPS = [
  ["ArrowLeft", "3D 왼쪽 15도 회전", RotateCcw, "azimuth", -15],
  ["ArrowRight", "3D 오른쪽 15도 회전", RotateCw, "azimuth", 15],
  ["ArrowUp", "3D 위로 15도 회전", ChevronUp, "elevation", 15],
  ["ArrowDown", "3D 아래로 15도 회전", ChevronDown, "elevation", -15],
  ["+", "3D 확대", Plus, "zoom", 1.2],
  ["-", "3D 축소", Minus, "zoom", 1 / 1.2],
] as const;

function mprCameraState(camera: any) {
  return {
    focalPoint: camera.getFocalPoint() as Vec3,
    direction: camera.getDirectionOfProjection() as Vec3,
    viewUp: camera.getViewUp() as Vec3,
    parallelScale: camera.getParallelScale() as number,
  };
}

function centerMprCamera(camera: any, plane: number, point: Vec3) {
  const focal = [...camera.getFocalPoint()] as Vec3;
  const position = [...camera.getPosition()] as Vec3;
  AXES.forEach((axis) => {
    if (axis === plane) return;
    position[axis] += point[axis] - focal[axis];
    focal[axis] = point[axis];
  });
  camera.setFocalPoint(...focal);
  camera.setPosition(...position);
}

export function VolumeView({
  source,
  api,
  indexedOriginals,
  frames,
  activeTool = "window",
  windowLevel,
  lut = "grayscale",
  resetNonce = 0,
  onBackTo2D,
  onError,
  boxes,
  boxLabel,
  target,
  entry,
  onSliceChange,
  onPosition,
  pending = false,
  onReady,
  selectedPane,
  onSelectPane,
  tool3D,
  onTool3DChange,
  command3D,
  toolbarHost,
}: {
  source: DicomSource;
  api: ApiClient;
  indexedOriginals?: Instance[] | null;
  frames?: Record<number, FrameDraft>;
  activeTool?: Tool;
  windowLevel?: { center: number | null; width: number | null };
  lut?: ColorLut;
  resetNonce?: number;
  onBackTo2D?: () => void;
  onError: (error: Error) => void;
  boxes?: { id?: string; corners: Vec3[]; color: Vec3 }[];
  boxLabel?: string;
  target?: { point: Vec3; nonce: number; findingId?: string; fit?: boolean } | null;
  entry?: { frame: number; pixel: Point | null } | null;
  onSliceChange?: (instance: Instance, frame: number, pixel: Point) => void;
  onPosition?: (point: Vec3) => void;
  pending?: boolean;
  onReady?: (mode: "preview" | "vtk" | "fallback") => void;
  selectedPane?: 0 | 1 | 2 | 3;
  onSelectPane?: (pane: 0 | 1 | 2 | 3) => void;
  tool3D?: "rotate" | "pan" | "zoom";
  onTool3DChange?: (tool: "rotate" | "pan" | "zoom") => void;
  command3D?: { type: "fit3d" | "reset3d" | "preset3d"; preset?: VolumePreset; nonce: number } | null;
  /** 상단 리본에 MPR/3D 도구를 그릴 자리. 없으면 뷰어 위 도구줄에 그린다. */
  toolbarHost?: HTMLElement | null;
}) {
  const keyboardHelpId = useId();
  const boxKit = useRef<{ PolyData: any; Mapper: any; Actor: any; Renderer: any } | null>(null);
  const [sceneNonce, setSceneNonce] = useState(0);
  const [crossings, setCrossings] = useState<(MprCross | null)[]>([null, null, null]);
  const rootRef = useRef<HTMLElement>(null);
  const originalsRef = useRef<Instance[]>([]);
  const pan3DStart = useRef<{
    pointer: number; x: number; y: number; position: Vec3; camera: ReturnType<typeof mprCameraState>;
  } | null>(null);
  const zoom3DStart = useRef<{ pointer: number; lastY: number } | null>(null);
  const lastCommandNonceRef = useRef(command3D?.nonce ?? 0);
  const [localSelectedPane, setLocalSelectedPane] = useState<0 | 1 | 2 | 3>(3);
  const [pan3D, setPan3D] = useState(false);
  const activePane = selectedPane ?? localSelectedPane;
  const effectiveTool3D = tool3D ?? (pan3D ? "pan" : "rotate");
  const isPan3D = effectiveTool3D === "pan";
  const isZoom3D = effectiveTool3D === "zoom";
  const selectPane = (paneIdx: 0 | 1 | 2 | 3) => {
    setLocalSelectedPane(paneIdx);
    onSelectPane?.(paneIdx);
  };
  const last3DCamera = useRef<{
    position: Vec3; focal: Vec3; up: Vec3; angle: number; scale: number;
  } | null>(null);
  const hosts = useRef<(HTMLDivElement | null)[]>([]),
    views = useRef<any[]>([]),
    volumeControls = useRef<{ mapper: any; planes: any[]; opacity: any; color: any } | null>(null),
    originalScalarsRef = useRef<Float32Array | null>(null),
    cutScalarsRef = useRef<Float32Array | null>(null),
    defaultWindowRef = useRef<{ scalars: Float32Array; center: number; width: number } | null>(null),
    slabApplied = useRef(false),
    scissorsPointsRef = useRef<Point[] | null>(null),
    mprDragRef = useRef<{
      pane: number;
      startX: number;
      startY: number;
      startW: number;
      startL: number;
      startBrightness: number;
      startScale: number;
      tool: "window" | "zoom" | "pan" | "brightness3d";
      camera: ReturnType<typeof mprCameraState>;
      position: Vec3;
      pointer: number;
    } | null>(null),
    rightDownPos = useRef<[number, number] | null>(null);
  useEffect(() => {
    const onCollectWebgl = (evt: Event) => {
      const detail = (evt as CustomEvent<{
        captures?: Array<{ canvas: HTMLCanvasElement; promise: Promise<string> }>;
      }>).detail;
      if (!detail?.captures) return;
      for (let i = 0; i < views.current.length; i++) {
        const rw = views.current[i]?.rw;
        const canvas =
          rw?.getOpenGLRenderWindow?.()?.getCanvas?.() ??
          hosts.current[i]?.querySelector("canvas");
        if (!rw || !canvas) continue;
        try {
          const rwCore = rw.getRenderWindow();
          if (typeof rwCore?.captureImages === "function") {
            const captures = rwCore.captureImages("image/png");
            if (Array.isArray(captures) && captures[0]) {
              detail.captures.push({ canvas, promise: captures[0] });
            }
          }
        } catch {
          /* ignore disposed WebGL context */
        }
      }
    };
    const onPrepareSnapshot = () => {
      for (let i = 0; i < views.current.length; i++) {
        const rw = views.current[i]?.rw;
        if (!rw) continue;
        try {
          rw.getRenderWindow()?.render();
          rw.getOpenGLRenderWindow?.()?.getContext?.()?.finish?.();
        } catch {
          /* ignore disposed WebGL context */
        }
      }
    };
    window.addEventListener("pacs:collect-webgl-snapshots", onCollectWebgl);
    window.addEventListener("pacs:prepare-snapshot", onPrepareSnapshot);
    return () => {
      window.removeEventListener("pacs:collect-webgl-snapshots", onCollectWebgl);
      window.removeEventListener("pacs:prepare-snapshot", onPrepareSnapshot);
    };
  }, []);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number } | null>(
    null,
  );
  const [slabMode, setSlabMode] = useState<SlabMode>("single"),
    [slabThickness, setSlabThickness] = useState(5),
    [crosshairAngle, setCrosshairAngle] = useState(0),
    [soloPane, setSoloPane] = useState<number | null>(null),
    [scissorsActive, setScissorsActive] = useState(false),
    [scissorsCutInside, setScissorsCutInside] = useState(true),
    [scissorsCutCount, setScissorsCutCount] = useState(0),
    [scissorsLasso, setScissorsLasso] = useState<Point[] | null>(null);
  const [bundle, setBundle] = useState<VtkBundle | null>(null),
    [loading, setLoading] = useState(true),
    [preview, setPreview] = useState<VolumePreview[]>([]),
    [transferPercent, setTransferPercent] = useState<number | null>(null),
    [fallback, setFallback] = useState(false),
    [failed, setFailed] = useState(""),
    [retry, setRetry] = useState(0),
    [indices, setIndices] = useState([0, 0, 0]),
    [crop, setCrop] = useState(FULL_CROP),
    [opacityPercent, setOpacityPercent] = useState(100),
    [paneBrightness, setPaneBrightness] = useState<[number, number, number, number]>([100, 100, 100, 100]),
    [pickPoint, setPickPoint] = useState(false),
    [pointError, setPointError] = useState(""),
    [orbitPoint, setOrbitPoint] = useState<Vec3 | null>(null),
    [threshold, setThreshold] = useState(""),
    [requestThreshold, setRequestThreshold] = useState<number | undefined>(),
    [originalResolution, setOriginalResolution] = useState(false),
    [renderMode, setRenderMode] = useState("volume"),
    [volumePreset, setVolumePreset] = useState<VolumePreset>("ct_bone"),
    [showCrosshairs, setShowCrosshairs] = useState(true),
    [show2DOverlays, setShow2DOverlays] = useState(true),
    [showCrop, setShowCrop] = useState(false),
    [cropAxis, setCropAxis] = useState<0 | 1 | 2>(0),
    [obliqueAngle, setObliqueAngle] = useState(15);
  const [png, setPng] = useState(""),
    [loadInfo, setLoadInfo] = useState({ listed: 0, total: 0, loaded: 0 }),
    [fallbackStatus, setFallbackStatus] = useState(""),
    [fallbackError, setFallbackError] = useState(""),
    [sliceRetry, setSliceRetry] = useState(0),
    [fallbackPlane, setFallbackPlane] = useState("axial"),
    [fallbackIndex, setFallbackIndex] = useState(0),
    [fallbackMode, setFallbackMode] = useState("orthogonal"),
    [fallbackInfo, setFallbackInfo] = useState<unknown>(null);
  useEffect(() => {
    if (loading && preview.length) onReady?.("preview");
    if (loading) return;
    if (fallback && ["ready", "failed"].includes(fallbackStatus)) onReady?.("fallback");
    else if (!fallback && sceneNonce > 0) onReady?.("vtk");
  }, [loading, preview.length, sceneNonce, fallback, fallbackStatus, onReady]);
  const selectVolumePreset = (preset: VolumePreset) => {
    setRenderMode("volume");
    setVolumePreset(preset);
    if (!bundle) setRequestThreshold(undefined);
  };
  const path = seriesPath(source.study.study_id, source.series.series_id),
    identity = {
      issuer: source.study.issuer,
      patient_id: source.study.patient_id,
    };
  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    const volumeCacheKey = getVolumeCacheKey(source, requestThreshold, originalResolution);
    originalScalarsRef.current = null;
    cutScalarsRef.current = null;
    setScissorsCutCount(0);
    setPreview([]);
    setTransferPercent(null);
    setFailed("");
    const applyLoadedVolume = (hit: {
      bundle: VtkBundle;
      scalars: Float32Array;
      originals: Instance[];
    }) => {
      originalsRef.current = hit.originals;
      originalScalarsRef.current = hit.scalars;
      setBundle(hit.bundle);
      setLoadInfo({
        listed: hit.originals.length,
        total: hit.bundle.slice_count,
        loaded: hit.bundle.slice_count,
      });
      const limits = volumeBounds(hit.bundle.vtk_image_data);
      const point =
        (entry && volumeEntryPoint(hit.bundle, source.instance.sop_uid, entry.frame, entry.pixel)) ||
        limits.map(([lo, hi]) => (lo + hi) / 2);
      setIndices(point);
      setFallbackIndex(Math.round((point[2] - limits[2][0]) / volumeAxisSpacing(hit.bundle.vtk_image_data, 2)));
      setFallback(!document.createElement("canvas").getContext("webgl2"));
      setLoading(false);
    };
    const cachedVolume = getCachedVolume(api, volumeCacheKey);
    if (cachedVolume) {
      applyLoadedVolume(cachedVolume);
      return () => {
        cancelled = true;
        controller.abort();
      };
    }
    setBundle(null);
    setLoadInfo({ listed: 0, total: 0, loaded: 0 });
    setLoading(true);
    (async () => {
      let maxTextureSize: number | undefined;
      if (originalResolution) {
        const gl = document.createElement("canvas").getContext("webgl2");
        if (!gl) throw new Error("원본 해상도 3D에는 WebGL 2가 필요합니다.");
        maxTextureSize = Number(gl.getParameter(gl.MAX_3D_TEXTURE_SIZE));
        gl.getExtension("WEBGL_lose_context")?.loseContext();
      }
      const inFlight = getInFlightVolume(api, volumeCacheKey);
      if (inFlight) {
        const hit = await inFlight;
        if (cancelled) return null;
        if (hit) {
          applyLoadedVolume(hit);
          return null;
        }
      }

      let listed = 0;
      const listOriginals = indexedOriginals
        ? Promise.resolve(indexedOriginals)
        : collectPages<Instance>(async (token) => {
            const page = await api.get<{
              instances: Instance[];
              next_page_token?: string;
            }>(
              path + "/instances" + query({ page_token: token }),
              true,
              controller.signal,
            );
            listed += page.instances.length;
            if (!cancelled) setLoadInfo({ listed, total: 0, loaded: 0 });
            return { items: page.instances, next: page.next_page_token || "" };
          });
      const reportedOriginals = listOriginals.then((originals) => {
        if (!controller.signal.aborted) {
          setLoadInfo({
            listed: originals.length,
            total: originals.reduce((sum, row) => sum + row.frame_count, 0),
            loaded: 0,
          });
        }
        return originals;
      });
      const loadVolume = api.response(
        path + "/vtk-bundle",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...identity,
            stream: true,
            gzip_stream: true,
            allow_reduced: !originalResolution,
            ...(originalResolution ? { original_resolution: true } : {}),
            threshold: requestThreshold,
            preview: entry ? { sop_uid: source.instance.sop_uid, frame: entry.frame, pixel: entry.pixel } : undefined,
          }),
          signal: controller.signal,
        },
        true,
        420_000,
      ).then((response) => readVolumeResponse(response, source.series.series_id,
        (parts) => { if (!cancelled) setPreview(parts); },
        (percent) => { if (!cancelled) setTransferPercent(percent); },
        maxTextureSize,
      ));
      const [originals, result] = await Promise.all([reportedOriginals, loadVolume]);
      return { originals, ...result };
    })()
      .then((result) => {
        if (!cancelled && result) {
          const { bundle: volume, scalars: decoded, originals } = result;
          const scalarArray = decoded instanceof Float32Array
            ? decoded
            : Float32Array.from(decoded);
          const hit = {
            key: volumeCacheKey,
            bundle: volume,
            scalars: scalarArray,
            originals,
          };
          setCachedVolume(api, hit);
          applyLoadedVolume(hit);
        }
      })
      .catch((error) => {
        controller.abort();
        if (!cancelled) {
          setFailed(volumeErrorMessage(error));
          setFallback(true);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [source.hash, retry, requestThreshold, originalResolution]);
  useEffect(() => {
    if (!bundle || fallback) return;
    let disposed = false;
    let contextLost = false;
    const root = rootRef.current;
    const cleanups: (() => void)[] = [];
    const handleContextLoss = () => {
      if (contextLost) return;
      contextLost = true;
      setFailed("그래픽 연결이 끊겼습니다. 서버 2D MPR로 전환했습니다.");
      setFallback(true);
    };
    // Context loss does not bubble from vtk.js's canvases.
    root?.addEventListener("webglcontextlost", handleContextLoss, true);
    (async () => {
      try {
        const [
          Window,
          Image,
          ArrayType,
          ImageMapper,
          Slice,
          VolumeMapper,
          Volume,
          Color,
          Opacity,
          PolyData,
          Plane,
          Mapper,
          Actor,
          Renderer,
        ] = await vtk();
        if (disposed || contextLost) return;
        const decoded = originalScalarsRef.current;
        if (!decoded) return;
        const p = bundle.vtk_image_data;
        const makeImage = (values: Float32Array) => {
          const image = Image.newInstance();
          image.setDimensions(...p.dimensions);
          image.setSpacing(...p.spacing);
          image.setOrigin(...p.origin);
          image.setDirection(...p.direction);
          const scalars = ArrayType.newInstance({
            name: "B verified scalars",
            values,
            numberOfComponents: 1,
          });
          image.getPointData().setScalars(scalars);
          cleanups.push(() => {
            image.delete();
            scalars.delete();
          });
          return image;
        };
        // The three images share read-only scalars until a view replaces its own data.
        const image = makeImage(decoded);
        const axialImage = makeImage(decoded);
        slabApplied.current = false;
        for (let i = 0; i < 4; i++) {
          const element = hosts.current[i];
          if (!element) continue;
          if (i < 3) {
            const stayInPane = (event: WheelEvent) => event.preventDefault();
            element.addEventListener("wheel", stayInPane, { passive: false });
            cleanups.push(() => element.removeEventListener("wheel", stayInPane));
          }
          const rw = Window.newInstance({ background: [0, 0, 0] });
          rw.setContainer(element);
          const renderer = rw.getRenderer();
          if (i < 3) {
            rw.getInteractor().unbindEvents();
            const mapper = ImageMapper.newInstance();
            mapper.setInputData(i === 2 ? axialImage : image);
            mapper.setSlicingMode(i + 3);
            const bounds = volumeBounds(p);
            mapper.setSlice((bounds[i][0] + bounds[i][1]) / 2);
            const actor = Slice.newInstance();
            actor.setMapper(mapper);
            const initial = mprDefaultWindow();
            actor.getProperty().setColorWindow(windowLevel?.width ?? initial?.width ?? 1);
            actor.getProperty().setColorLevel(windowLevel?.center ?? initial?.center ?? 0);
            renderer.addActor(actor);
            renderer.getActiveCamera().setParallelProjection(true);
            const { from, up } = MPR_VIEWS[i];
            const center = image.getCenter();
            renderer.getActiveCamera().setFocalPoint(...center);
            renderer
              .getActiveCamera()
              .setPosition(
                ...center.map((n: number, j: number) => n + from[j] * 1000),
              );
            renderer.getActiveCamera().setViewUp(...up);
            views.current[i] = { mapper, rw, renderer, actor };
            cleanups.push(() => {
              actor.delete();
              mapper.delete();
            });
          } else if (renderMode === "points" && bundle.vtk_surface_points) {
            const surface = bundle.vtk_surface_points;
            const raw = atob(surface.points_b64);
            if (raw.length !== surface.count * 12 || surface.count > 2_000_000)
              throw new Error("표면 점 데이터 길이가 다릅니다.");
            const bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0)),
              data = new DataView(bytes.buffer),
              points = new Float32Array(surface.count * 3);
            for (let j = 0; j < points.length; j++) {
              points[j] = data.getFloat32(j * 4, true);
              if (!Number.isFinite(points[j]))
                throw new Error("표면 좌표가 유한하지 않습니다.");
            }
            const poly = PolyData.newInstance();
            poly.getPoints().setData(points, 3);
            const cells = new Uint32Array(surface.count * 2);
            for (let j = 0; j < surface.count; j++) {
              cells[j * 2] = 1;
              cells[j * 2 + 1] = j;
            }
            poly.getVerts().setData(cells);
            const mapper = Mapper.newInstance();
            mapper.setInputData(poly);
            const actor = Actor.newInstance();
            actor.setMapper(mapper);
            actor.getProperty().setPointSize(2);
            actor.getProperty().setColor(0.8, 0.85, 0.9);
            renderer.addActor(actor);
            cleanups.push(() => {
              actor.delete();
              mapper.delete();
              poly.delete();
            });
          } else {
            const mapper = VolumeMapper.newInstance();
            mapper.setInputData(makeImage(cutScalarsRef.current ?? decoded));
            mapper.setSampleDistance(Math.min(...p.spacing) / 2);
            const planes = AXES.flatMap((axis) => [1, -1].map((sign) => {
              const plane = Plane.newInstance();
              const normal = [0, 0, 0];
              normal[axis] = sign;
              plane.setNormal(normal);
              return plane;
            }));
            const actor = Volume.newInstance();
            actor.setMapper(mapper);
            const color = Color.newInstance(),
              opacity = Opacity.newInstance();
            volumeControls.current = { mapper, planes, opacity, color };
            const transfer = volumePresetTransfer(volumePreset, p.data_range);
            transfer.colorPoints.forEach(([x, r, g, b]) =>
              color.addRGBPoint(x, r, g, b),
            );
            transfer.opacityPoints.forEach(([x, a]) => opacity.addPoint(x, a));
            actor.getProperty().setRGBTransferFunction(0, color);
            actor.getProperty().setScalarOpacity(0, opacity);
            actor.getProperty().setShade(transfer.shade);
            renderer.addVolume(actor);
            cleanups.push(() => {
              volumeControls.current = null;
              mapper.removeAllClippingPlanes();
              planes.forEach((pl) => pl.delete());
              actor.delete();
              mapper.delete();
              color.delete();
              opacity.delete();
            });
          }
          if (i === 3) {
            views.current[3] = { renderer, rw };
            if (show2DOverlays && frames) {
              const projected = projectFrameOverlaysTo3D(p, frames);
              if (projected.lineCoords.length > 0) {
                const linePoly = PolyData.newInstance();
                linePoly.getPoints().setData(projected.lineCoords, 3);
                linePoly.getLines().setData(projected.lineCells);
                const lineMapper = Mapper.newInstance();
                lineMapper.setInputData(linePoly);
                const lineActor = Actor.newInstance();
                lineActor.setMapper(lineMapper);
                lineActor.getProperty().setColor(0.13, 0.83, 0.93);
                lineActor.getProperty().setLineWidth(3);
                renderer.addActor(lineActor);
                cleanups.push(() => {
                  lineActor.delete();
                  lineMapper.delete();
                  linePoly.delete();
                });
              }
              if (projected.pointCoords.length > 0) {
                const ptPoly = PolyData.newInstance();
                ptPoly.getPoints().setData(projected.pointCoords, 3);
                ptPoly.getVerts().setData(projected.pointVerts);
                const ptMapper = Mapper.newInstance();
                ptMapper.setInputData(ptPoly);
                const ptActor = Actor.newInstance();
                ptActor.setMapper(ptMapper);
                ptActor.getProperty().setColor(0.99, 0.88, 0.28);
                ptActor.getProperty().setPointSize(8);
                renderer.addActor(ptActor);
                cleanups.push(() => {
                  ptActor.delete();
                  ptMapper.delete();
                  ptPoly.delete();
                });
              }
            }
          }
          renderer.resetCamera();
          if (i < 3 && sceneNonce === 0 && entry && verifiedVolumeGeometry(p)) {
            centerMprCamera(renderer.getActiveCamera(), i, [indices[0], indices[1], indices[2]]);
          }
          if (i === 3) {
            const camera = renderer.getActiveCamera();
            const direction = [...camera.getDirectionOfProjection()] as Vec3;
            const up = [...camera.getViewUp()] as Vec3;
            views.current[3].resetView = () => {
              camera.setDirectionOfProjection(...direction);
              camera.setViewUp(...up);
              renderer.resetCamera();
              rw.getRenderWindow().render();
            };
            const saved = last3DCamera.current;
            if (saved) {
              camera.setFocalPoint(...saved.focal);
              camera.setPosition(...saved.position);
              camera.setViewUp(...saved.up);
              camera.setViewAngle(saved.angle);
              camera.setParallelScale(saved.scale);
              renderer.resetCameraClippingRange();
            }
          }
          rw.resize();
          rw.getRenderWindow().render();
          const observer = new ResizeObserver(() => {
            if (!disposed && !contextLost) rw.resize();
          });
          observer.observe(element);
          cleanups.push(() => {
            observer.disconnect();
            rw.setContainer(null);
            // Cancel animation frames while the interactor's WebGL view is still alive.
            rw.getInteractor().delete();
            rw.delete();
          });
        }
        boxKit.current = { PolyData, Mapper, Actor, Renderer };
        setSceneNonce((n) => n + 1);
      } catch (error) {
        if (!disposed) {
          setFailed((error as Error).message);
          setFallback(true);
        }
      }
    })();
    return () => {
      const camera = views.current[3]?.renderer.getActiveCamera();
      if (camera && !contextLost) last3DCamera.current = {
        position: [...camera.getPosition()] as Vec3,
        focal: [...camera.getFocalPoint()] as Vec3,
        up: [...camera.getViewUp()] as Vec3,
        angle: camera.getViewAngle(),
        scale: camera.getParallelScale(),
      };
      disposed = true;
      boxKit.current = null;
      root?.removeEventListener("webglcontextlost", handleContextLoss, true);
      views.current = [];
      cleanups.reverse().forEach((fn) => {
        try {
          fn();
        } catch {
          /* GPU context already lost */
        }
      });
    };
  }, [bundle, fallback, renderMode, volumePreset, show2DOverlays, frames]);
  // Plugin boxes live in their own layer of the 3D pane, drawn after the volume with the same camera, so bone
  // cannot hide them. Core annotations are not touched.
  useEffect(() => {
    const kit = boxKit.current,
      view = views.current[3];
    if (!kit || !view || !boxes?.length) return;
    const window3d = view.rw.getRenderWindow(),
      camera = view.renderer.getActiveCamera(),
      layer = kit.Renderer.newInstance();
    layer.setLayer(1);
    layer.setInteractive(false);
    layer.setActiveCamera(camera);
    window3d.setNumberOfLayers(2);
    window3d.addRenderer(layer);
    const selected = boxes.some((box) => box.id === target?.findingId && box.id !== undefined);
    const shown = boxes.map(({ id, corners, color }) => {
      const focused = id !== undefined && id === target?.findingId;
      const shape = boxLines([corners]);
      const poly = kit.PolyData.newInstance();
      poly.getPoints().setData(shape.points, 3);
      poly.getLines().setData(shape.lines);
      const mapper = kit.Mapper.newInstance();
      mapper.setInputData(poly);
      const actor = kit.Actor.newInstance();
      actor.setMapper(mapper);
      actor.getProperty().setColor(...(focused ? color.map((channel) => channel * 0.65 + 0.35) : color));
      actor.getProperty().setLineWidth(focused ? 5 : 3);
      actor.getProperty().setOpacity(selected && !focused ? 0.55 : 1);
      layer.addActor(actor);
      return { poly, mapper, actor };
    });
    window3d.render();
    return () => {
      const live = views.current[3] === view;
      for (const { poly, mapper, actor } of shown) {
        try {
          if (live) layer.removeActor(actor);
          actor.delete();
          mapper.delete();
          poly.delete();
        } catch {
          /* scene already disposed */
        }
      }
      if (live) {
        window3d.removeRenderer(layer);
        window3d.setNumberOfLayers(1);
        window3d.render();
      }
      layer.delete();
    };
  }, [boxes, sceneNonce, target?.findingId]);
  useEffect(() => {
    if (!target || !bundle) return;
    if (!verifiedVolumeGeometry(bundle.vtk_image_data)) {
      setPointError("슬라이스 위치를 확인할 수 없어 외부 관심점을 연결할 수 없습니다.");
      return;
    }
    if (!volumeContainsPoint(bundle.vtk_image_data, target.point)) {
      setPointError("선택한 관심점이 현재 볼륨 범위를 벗어났습니다.");
      return;
    }
    setPointError("");
    const limits = volumeBounds(bundle.vtk_image_data);
    setIndices(
      target.point.map((value, axis) =>
        Math.max(limits[axis][0], Math.min(limits[axis][1], value)),
      ),
    );
    setShowCrosshairs(true);
    for (const axis of AXES) {
      const section = views.current[axis];
      if (section) centerMprCamera(section.renderer.getActiveCamera(), axis, target.point);
    }
    if (fallback && fallbackMode === "orthogonal") {
      const axis = fallbackAxis(fallbackPlane);
      setFallbackIndex(Math.round((target.point[axis] - limits[axis][0]) / volumeAxisSpacing(bundle.vtk_image_data, axis)));
    }
    const focused = target.fit && boxes?.find((box) => box.id === target.findingId);
    const view = views.current[3];
    if (focused && view) {
      const boxBounds = AXES.flatMap((axis) => {
        const values = focused.corners.map((corner) => corner[axis]);
        return [Math.min(...values), Math.max(...values)];
      });
      setOrbitPoint(null);
      view.renderer.resetCamera(boxBounds);
      view.renderer.resetCameraClippingRange();
      view.rw.getRenderWindow().render();
    } else if (!target.findingId) {
      setOrbitPoint(target.point);
    }
  }, [target?.nonce, bundle]);
  useEffect(() => {
    const view = views.current[3];
    if (!orbitPoint || !view) return;
    const camera = view.renderer.getActiveCamera();
    const oldCenter = [...camera.getFocalPoint()] as Vec3;
    const position = [...camera.getPosition()] as Vec3;
    camera.setFocalPoint(...orbitPoint);
    camera.setPosition(...AXES.map((axis) => position[axis] + orbitPoint[axis] - oldCenter[axis]));
    view.renderer.resetCameraClippingRange();
    view.rw.getRenderWindow().render();
  }, [orbitPoint, sceneNonce]);
  useEffect(() => {
    if (bundle && verifiedVolumeGeometry(bundle.vtk_image_data)) {
      const point: Vec3 = [indices[0], indices[1], indices[2]];
      onPosition?.(point);
      const selected = volumeSourceFrame(bundle, point);
      if (selected) {
        const instance = originalsRef.current.find(({ sop_uid }) => sop_uid === selected.frame[0]);
        if (instance) onSliceChange?.(instance, selected.frame[1], selected.pixel);
      }
    }
  }, [indices, bundle, onPosition, onSliceChange]);
  /** Percentile window of the decoded volume, cached per scalars array (see robustWindow). */
  function mprDefaultWindow() {
    const scalars = originalScalarsRef.current;
    if (!scalars || !bundle) return null;
    const cached = defaultWindowRef.current;
    if (cached?.scalars === scalars) return cached;
    const next = { scalars, ...robustWindow(scalars, bundle.vtk_image_data.data_range) };
    defaultWindowRef.current = next;
    return next;
  }
  function selectFallbackSlice(plane: string, index?: number) {
    setFallbackPlane(plane);
    if (!bundle || !verifiedVolumeGeometry(bundle.vtk_image_data)) {
      setFallbackIndex(index ?? 0);
      return;
    }
    const axis = fallbackAxis(plane);
    const [lo, hi] = volumeBounds(bundle.vtk_image_data)[axis];
    const spacing = volumeAxisSpacing(bundle.vtk_image_data, axis);
    const nearest = index ?? Math.round((indices[axis] - lo) / spacing);
    const clamped = Math.max(0, Math.min(Math.round((hi - lo) / spacing), nearest));
    setFallbackIndex(clamped);
    if (index !== undefined)
      setIndices((old) => old.map((value, i) => i === axis ? Math.min(hi, lo + clamped * spacing) : value));
  }
  useEffect(() => {
    indices.forEach((value, index) => {
      const v = views.current[index];
      if (v) {
        v.mapper.setSlice(value);
        v.rw.getRenderWindow().render();
      }
    });
  }, [indices, sceneNonce]);
  useEffect(() => {
    if (!fallback) return;
    let cancelled = false;
    const controller = new AbortController();
    setPng("");
    setFallbackInfo(null);
    setFallbackStatus("loading");
    setFallbackError("");
    const body: any = {
      ...identity,
      mode: fallbackMode,
      allow_reduced: true,
      plane: fallbackPlane,
      index: fallbackIndex,
    };
    if (fallbackMode === "oblique" && bundle) {
      const p = bundle.vtk_image_data;
      body.center_mm = p.origin.map(
        (o, axis) =>
          o +
          (p.direction[axis] * (p.dimensions[0] - 1) * p.spacing[0]) / 2 +
          (p.direction[axis + 3] * (p.dimensions[1] - 1) * p.spacing[1]) / 2 +
          (p.direction[axis + 6] * (p.dimensions[2] - 1) * p.spacing[2]) / 2,
      );
      body.normal = obliqueNormalFromDegrees(obliqueAngle);
      body.up = [0, 1, 0];
      body.size = [256, 256];
      body.step_mm = Math.min(...p.spacing);
    }
    const timer = setTimeout(() => {
      api
        .post<any>(path + "/mpr-fallback", body, true, controller.signal)
        .then((result) => {
          if (!cancelled) {
            if (typeof result.png_b64 !== "string" || !result.png_b64)
              throw new Error("서버가 단면 영상을 반환하지 않았습니다.");
            setPng("data:image/png;base64," + result.png_b64);
            setFallbackInfo(result.derivation);
            setFallbackStatus("ready");
          }
        })
        .catch((error) => {
          if (!cancelled) {
            setFallbackError(volumeErrorMessage(error));
            setFallbackStatus("failed");
            onError(error);
          }
        });
    }, 150);
    return () => {
      cancelled = true;
      controller.abort();
      clearTimeout(timer);
    };
  }, [
    fallback,
    fallbackPlane,
    fallbackIndex,
    fallbackMode,
    obliqueAngle,
    bundle,
    sliceRetry,
  ]);
  const bounds = bundle ? volumeBounds(bundle.vtk_image_data) : null;
  useEffect(() => {
    const axial = views.current[2];
    const img = axial?.mapper.getInputData();
    const orig = originalScalarsRef.current;
    if (!img || !orig || !bundle) return;
    const p = bundle.vtk_image_data;
    const scalars = img.getPointData()?.getScalars();
    if (!scalars) return;
    if (slabMode === "single" || slabThickness <= 1) {
      if (slabApplied.current) {
        scalars.setData(orig, 1);
        img.modified();
        axial.rw.getRenderWindow().render();
      }
      slabApplied.current = false;
      return;
    }
    const projected = computeThickSlabImage(
      orig,
      p.dimensions,
      axial.mapper.getClosestIJKAxis().ijkMode,
      Math.round(axial.mapper.getSliceAtPosition(indices[2])),
      slabThickness,
      slabMode,
    );
    scalars.setData(projected, 1);
    slabApplied.current = true;
    img.modified();
    axial.rw.getRenderWindow().render();
  }, [slabMode, slabThickness, indices[2], bundle, sceneNonce]);
  useEffect(() => {
    if (!bundle) return;
    const p = bundle.vtk_image_data;
    const fallbackWindow = mprDefaultWindow() ?? {
      center: (p.data_range[1] + p.data_range[0]) / 2,
      width: Math.max(1, p.data_range[1] - p.data_range[0]),
    };
    const w =
      windowLevel?.width !== null && windowLevel?.width !== undefined
        ? Math.max(1, windowLevel.width)
        : fallbackWindow.width;
    const baseLevel =
      windowLevel?.center !== null && windowLevel?.center !== undefined
        ? windowLevel.center
        : fallbackWindow.center;
    for (let i = 0; i < 3; i++) {
      const v = views.current[i];
      if (v?.actor && v?.rw) {
        const adjustedLevel = baseLevel - ((paneBrightness[i] - 100) / 100) * w * 0.45;
        v.actor.getProperty().setColorWindow(w);
        v.actor.getProperty().setColorLevel(adjustedLevel);
        v.rw.getRenderWindow().render();
      }
    }
  }, [windowLevel?.center, windowLevel?.width, paneBrightness[0], paneBrightness[1], paneBrightness[2], bundle, sceneNonce]);
  const resetClipPlanes = () => {
    setCrop(FULL_CROP);
  };
  useEffect(() => {
    const controls = volumeControls.current;
    if (!controls || !bundle) return;
    const { mapper, planes } = controls;
    if (showCrop) {
      const limits = volumeBounds(bundle.vtk_image_data);
      const attach = mapper.getNumberOfClippingPlanes() === 0;
      planes.forEach((plane, index) => {
        const axis = Math.floor(index / 2);
        const [lo, hi] = limits[axis];
        const origin = [0, 0, 0];
        origin[axis] = lo + (hi - lo) * crop[axis][index % 2];
        plane.setOrigin(origin);
        if (attach) mapper.addClippingPlane(plane);
      });
    } else {
      mapper.removeAllClippingPlanes();
    }
    views.current[3]?.rw.getRenderWindow().render();
  }, [bundle, crop, showCrop, sceneNonce]);
  // 절단 범위를 켜면 남은 상자를 옅은 선으로, 지금 조절하는 축의 두 절단면을 노란 사각형으로 3D에 그린다.
  useEffect(() => {
    const kit = boxKit.current,
      view = views.current[3];
    if (!kit || !view || !bundle || !showCrop || !volumeControls.current) return;
    const limits = volumeBounds(bundle.vtk_image_data);
    const range = AXES.map((axis) => {
      const [lo, hi] = limits[axis];
      return [lo + (hi - lo) * crop[axis][0], lo + (hi - lo) * crop[axis][1]];
    });
    const corners = [0, 1, 2, 3, 4, 5, 6, 7].map((n) =>
      AXES.map((axis) => range[axis][(n >> axis) & 1]) as Vec3,
    );
    const outline = boxLines([corners]);
    const [b, c] = AXES.filter((axis) => axis !== cropAxis);
    const planePoints: number[] = [];
    const planeLines: number[] = [];
    range[cropAxis].forEach((value, side) => {
      const loop = [[0, 0], [1, 0], [1, 1], [0, 1]].map(([u, v]) => {
        const point: Vec3 = [0, 0, 0];
        point[cropAxis] = value;
        point[b] = range[b][u];
        point[c] = range[c][v];
        return point;
      });
      planePoints.push(...loop.flat());
      planeLines.push(5, side * 4, side * 4 + 1, side * 4 + 2, side * 4 + 3, side * 4);
    });
    const parts = [
      { points: outline.points, lines: outline.lines, color: [0.58, 0.64, 0.72] as Vec3, width: 1 },
      { points: new Float32Array(planePoints), lines: new Uint32Array(planeLines), color: [0.98, 0.8, 0.15] as Vec3, width: 3 },
    ].map(({ points, lines, color, width }) => {
      const poly = kit.PolyData.newInstance();
      poly.getPoints().setData(points, 3);
      poly.getLines().setData(lines);
      const mapper = kit.Mapper.newInstance();
      mapper.setInputData(poly);
      const actor = kit.Actor.newInstance();
      actor.setMapper(mapper);
      actor.getProperty().setColor(...color);
      actor.getProperty().setLineWidth(width);
      view.renderer.addActor(actor);
      return { poly, mapper, actor };
    });
    view.rw.getRenderWindow().render();
    return () => {
      const live = views.current[3] === view;
      for (const { poly, mapper, actor } of parts) {
        try {
          if (live) view.renderer.removeActor(actor);
          actor.delete();
          mapper.delete();
          poly.delete();
        } catch {
          /* scene already disposed */
        }
      }
      if (live) view.rw.getRenderWindow().render();
    };
  }, [bundle, crop, cropAxis, showCrop, sceneNonce]);
  // 영역 지우기는 3D 화면에서만 그리므로 다른 뷰를 고르면 끈다.
  useEffect(() => {
    if (activePane !== 3) setScissorsActive(false);
  }, [activePane]);
  useEffect(() => {
    const controls = volumeControls.current;
    if (!controls || !bundle) return;
    const { colorPoints, opacityPoints } = volumePresetTransfer(volumePreset, bundle.vtk_image_data.data_range);
    const gain = paneBrightness[3] / 100;
    if (controls.color) {
      controls.color.removeAllPoints();
      colorPoints.forEach(([x, r, g, b]) =>
        controls.color.addRGBPoint(
          x,
          Math.min(1, r * gain),
          Math.min(1, g * gain),
          Math.min(1, b * gain),
        ),
      );
    }
    controls.opacity.removeAllPoints();
    opacityPoints.forEach(([x, value]) => controls.opacity.addPoint(x, value * opacityPercent / 100));
    views.current[3]?.rw.getRenderWindow().render();
  }, [bundle, opacityPercent, paneBrightness[3], sceneNonce, volumePreset]);
  const fit3D = () => {
    const view = views.current[3];
    if (!view) return;
    setOrbitPoint(null);
    view.renderer.resetCamera();
    view.rw.getRenderWindow().render();
  };
  const step3D = (action: (typeof CAMERA_STEPS)[number][3], value: number) => {
    const view = views.current[3];
    if (!view?.renderer || !view.rw) return;
    const camera = view.renderer.getActiveCamera();
    camera[action](value);
    if (action === "elevation") camera.orthogonalizeViewUp();
    view.renderer.resetCameraClippingRange();
    view.rw.getRenderWindow().render();
  };
  const focusCurrentPoint = () => {
    if (!bundle || !verifiedVolumeGeometry(bundle.vtk_image_data)) return;
    const point: Vec3 = [indices[0], indices[1], indices[2]];
    if (!volumeContainsPoint(bundle.vtk_image_data, point)) {
      setPointError("선택한 관심점이 현재 볼륨 범위를 벗어났습니다.");
      return;
    }
    setPointError("");
    setOrbitPoint(point);
  };
  useEffect(() => {
    if (resetNonce === 0) return;
    setCrosshairAngle(0);
    setSlabMode("single");
    setSoloPane(null);
    setShowCrop(false);
    setPickPoint(false);
    setPan3D(false);
    setPointError("");
    setOrbitPoint(null);
    setOpacityPercent(100);
    onTool3DChange?.("rotate");
    resetClipPlanes();
    for (let i = 0; i < 3; i++) {
      const v = views.current[i];
      if (v?.renderer && v?.rw) {
        v.renderer.resetCamera();
        v.rw.getRenderWindow().render();
      }
    }
    views.current[3]?.resetView?.();
  }, [resetNonce]);
  useEffect(() => {
    if (!command3D || command3D.nonce === lastCommandNonceRef.current) return;
    lastCommandNonceRef.current = command3D.nonce;
    if (command3D.type === "fit3d") {
      fit3D();
    } else if (command3D.type === "reset3d") {
      setOrbitPoint(null);
      setPan3D(false);
      onTool3DChange?.("rotate");
      views.current[3]?.resetView?.();
    } else if (command3D.type === "preset3d" && command3D.preset) {
      selectVolumePreset(command3D.preset);
    }
  }, [command3D?.nonce]);
  useEffect(() => {
    setSoloPane((cur) => (cur !== null ? activePane : null));
  }, [activePane]);
  useEffect(() => {
    for (let i = 0; i < 3; i++) {
      const v = views.current[i];
      if (v?.renderer && v?.rw) {
        v.renderer.getActiveCamera().setViewUp(...mprViewUp(i, crosshairAngle));
        v.rw.getRenderWindow().render();
      }
    }
  }, [crosshairAngle, sceneNonce]);
  // The crosshair follows the camera, because zoom, pan, rotation and pane shape all move the image.
  useEffect(() => {
    if (!bundle || fallback) return;
    let frame = 0;
    const update = () => {
      frame = 0;
      const next = [0, 1, 2].map((i) => {
        const camera = views.current[i]?.renderer?.getActiveCamera?.();
        const host = hosts.current[i];
        if (!camera || !host) return null;
        return mprCross(
          i,
          mprCameraState(camera),
          { width: host.clientWidth, height: host.clientHeight },
          [indices[0], indices[1], indices[2]],
        );
      });
      setCrossings((old) =>
        JSON.stringify(old) === JSON.stringify(next) ? old : next,
      );
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    update();
    const listeners = [0, 1, 2].map((i) =>
      views.current[i]?.renderer?.getActiveCamera?.().onModified?.(schedule),
    );
    const observer = new ResizeObserver(schedule);
    for (let i = 0; i < 3; i++) {
      const host = hosts.current[i];
      if (host) observer.observe(host);
    }
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      listeners.forEach((l) => l?.unsubscribe());
    };
  }, [indices, sceneNonce, bundle, fallback]);
  const apply3DScissorsLasso = (lassoPx: Point[], boxW: number, boxH: number) => {
    const img = volumeControls.current?.mapper.getInputData();
    const v3 = views.current[3];
    const orig = originalScalarsRef.current;
    if (
      !img || !v3?.renderer || !v3?.rw || !bundle || !orig ||
      lassoPx.length < 3 || boxW <= 0 || boxH <= 0
    ) return;
    const p = bundle.vtk_image_data;
    const scalarsObj = img.getPointData()?.getScalars();
    if (!scalarsObj) return;
    const data = cutVolumeScalars(
      p,
      orig,
      cutScalarsRef.current,
      lassoPx.map(([x, y]) => [x / boxW, 1 - y / boxH]),
      scissorsCutInside,
      (world) => v3.renderer.worldToNormalizedDisplay(...world, boxW / boxH),
    );
    if (data) {
      scalarsObj.setData(data, 1);
      cutScalarsRef.current = data;
      img.modified();
      v3.rw.getRenderWindow().render();
      setScissorsCutCount((c) => c + 1);
    }
  };
  const reset3DScissors = () => {
    const img = volumeControls.current?.mapper.getInputData();
    const orig = originalScalarsRef.current;
    if (!img || !orig) return;
    const scalarsObj = img.getPointData()?.getScalars();
    if (!scalarsObj) return;
    cutScalarsRef.current = null;
    scalarsObj.setData(orig, 1);
    img.modified();
    views.current[3]?.rw.getRenderWindow().render();
    setScissorsCutCount(0);
  };
  const showVtkTools = Boolean(bundle && !loading && !fallback);
  const showVolumeTools = showVtkTools && renderMode === "volume";
  const planeEdges = MPR_VIEWS.map((view) => view.edges);
  const sectionPane = activePane < 3;
  const paneName = (["Sagittal", "Coronal", "Axial", "3D"] as const)[activePane];
  const setActiveBrightness = (value: number) =>
    setPaneBrightness((prev) => {
      if (prev[activePane] === value) return prev;
      const next: [number, number, number, number] = [...prev];
      next[activePane] = value;
      return next;
    });
  const [cropLo, cropHi] = crop[cropAxis];
  const cropWidth = cropHi - cropLo;
  const toolbarControls = (
    <div
      className="volume-ribbon-tools"
      role="group"
      aria-label={showVtkTools ? `${paneName} 뷰 도구` : "MPR/3D 표시 방식"}
      data-pane={activePane}
    >
      {showVtkTools && <button
        type="button"
        className={showCrosshairs ? "preset-pill active" : "preset-pill"}
        aria-pressed={showCrosshairs}
        title="세 단면의 교차 위치 표시"
        onClick={() => setShowCrosshairs((v) => !v)}
      >
        교차선 {showCrosshairs ? "ON" : "OFF"}
      </button>}
      {showVtkTools && sectionPane && <>
        <button
          type="button"
          className={pickPoint ? "preset-pill active" : "preset-pill"}
          aria-pressed={pickPoint}
          title="단면을 클릭해 세 단면이 만나는 관심점을 옮깁니다."
          onClick={() => {
            setPointError("");
            setPickPoint((active) => !active);
            setShowCrosshairs(true);
          }}
        >
          {pickPoint ? "관심점 선택 취소" : "관심점 선택"}
        </button>
        <label
          className="preset-pill"
          title="W/L(밝기·대비) 값은 그대로 두고 선택한 단면의 화면 밝기만 보정합니다. 더블클릭하면 100%로 돌아갑니다."
          onDoubleClick={() => setActiveBrightness(100)}
        >
          {paneName} 화면 밝기 보정 {paneBrightness[activePane]}%
          <input
            aria-label="선택한 단면 화면 밝기 보정"
            type="range"
            min={50}
            max={200}
            step={5}
            value={paneBrightness[activePane]}
            onChange={(e) => setActiveBrightness(Number(e.target.value))}
          />
        </label>
        <label className="preset-pill" title="세 단면의 교차선을 기울여 사선 단면을 봅니다.">
          사선 각도 {crosshairAngle}°
          <input
            aria-label="Oblique 교차선 회전 각도"
            type="range"
            min={-45}
            max={45}
            step={5}
            value={crosshairAngle}
            onChange={(e) => setCrosshairAngle(Number(e.target.value))}
          />
        </label>
        {activePane === 2 && <select
          aria-label="Thick-Slab MPR 투영 방식"
          className="preset-pill"
          title="Axial 단면을 여러 장 겹쳐 투영합니다."
          value={slabMode}
          onChange={(e) => setSlabMode(e.target.value as SlabMode)}
        >
          <option value="single">Axial 두께 투영: 끔</option>
          <option value="mip">Axial 두께 투영: MIP</option>
          <option value="minip">Axial 두께 투영: MinIP</option>
          <option value="aip">Axial 두께 투영: AIP</option>
        </select>}
        {activePane === 2 && slabMode !== "single" && (
          <label className="preset-pill">
            두께 {slabThickness}장
            <input
              aria-label="Thick-Slab 두께"
              type="range"
              min={3}
              max={15}
              step={2}
              value={slabThickness}
              onChange={(e) => setSlabThickness(Number(e.target.value))}
            />
          </label>
        )}
      </>}
      {showVtkTools && !sectionPane && <>
        <select
          aria-label="3D 렌더링 프리셋"
          className="preset-pill"
          value={renderMode === "points" ? "points" : volumePreset}
          onChange={(e) => {
            const val = e.target.value;
            if (val === "points") {
              setScissorsActive(false);
              setRenderMode("points");
              if (!bundle?.vtk_surface_points) {
                const [lo, hi] = bundle?.vtk_image_data.data_range ?? [0, 800];
                const smartDefault = Math.round((lo + hi) / 2);
                const defaultTh =
                  threshold && Number.isFinite(Number(threshold))
                    ? Number(threshold)
                    : smartDefault;
                setThreshold(String(defaultTh));
                setRequestThreshold(defaultTh);
              }
            } else {
              selectVolumePreset(val as VolumePreset);
            }
          }}
        >
          <option value="ct_bone">3D 표현: CT-Bone</option>
          <option value="ct_soft">3D 표현: CT-Soft</option>
          <option value="default">3D 표현: Full Range</option>
          <option value="points" disabled={originalResolution}>3D 표현: Surface</option>
        </select>
        {renderMode === "points" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const n = Number(threshold);
              if (threshold && Number.isFinite(n)) setRequestThreshold(n);
            }}
          >
            <label className="sr-only" htmlFor="threshold">
              표면 점 임계값
            </label>
            <input
              id="threshold"
              type="number"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
              placeholder="임계값"
            />
            <button>표면 점 생성</button>
          </form>
        )}
        {showVolumeTools && <>
          <label
            className="preset-pill"
            title="3D 볼륨의 색 밝기. 3D 화면을 오른쪽 버튼으로 위아래로 끌어도 바뀝니다. 더블클릭하면 100%."
            onDoubleClick={() => setActiveBrightness(100)}
          >
            3D 밝기 {paneBrightness[3]}%
            <input
              aria-label="3D 밝기"
              type="range"
              min={50}
              max={200}
              step={5}
              value={paneBrightness[3]}
              onChange={(e) => setActiveBrightness(Number(e.target.value))}
            />
          </label>
          <label className="preset-pill" title="3D 볼륨 전체의 투명도">
            3D 불투명도 {opacityPercent}%
            <input
              type="range"
              aria-label="3D 불투명도"
              min={0}
              max={100}
              value={opacityPercent}
              onChange={(e) => setOpacityPercent(e.currentTarget.valueAsNumber)}
            />
          </label>
          <button
            type="button"
            className={showCrop ? "preset-pill active" : "preset-pill"}
            aria-pressed={showCrop}
            title="축을 고른 뒤 시작·끝 위치로 3D 볼륨을 상자 모양으로 잘라 봅니다. 끄면 원래대로 돌아갑니다."
            onClick={() => {
              if (showCrop) resetClipPlanes();
              setShowCrop((v) => !v);
            }}
          >
            절단 범위 {showCrop ? "ON" : "OFF"}
          </button>
          {showCrop && bounds && <>
            <span className="segmented" role="group" aria-label="절단할 축 선택">
              {CROP_AXES.map(([name, ends], axis) => (
                <button
                  type="button"
                  key={name}
                  aria-pressed={cropAxis === axis}
                  title={`${name} (${ends}) 방향 범위 조절`}
                  onClick={() => setCropAxis(axis as 0 | 1 | 2)}
                >
                  {name}
                </button>
              ))}
            </span>
            {[
              { label: "시작", min: 0, max: cropHi - 0.02, value: cropLo, range: (value: number) => [value, cropHi] },
              { label: "끝", min: cropLo + 0.02, max: 1, value: cropHi, range: (value: number) => [cropLo, value] },
              { label: "이동", min: 0, max: 1 - cropWidth, value: cropLo, range: (value: number) => [value, Math.min(1, value + cropWidth)] },
            ].map(({ label, min, max, value, range }) => (
              <label key={label} className="preset-pill">
                {label}
                <input
                  type="range"
                  aria-label={`절단 범위 ${CROP_AXES[cropAxis][0]} ${label}`}
                  min={min}
                  max={Math.max(min, max)}
                  step="any"
                  value={value}
                  disabled={min >= max}
                  onChange={(e) => {
                    const next = range(e.currentTarget.valueAsNumber);
                    setCrop((prev) => prev.map((old, i) => i === cropAxis ? next : old));
                  }}
                />
              </label>
            ))}
            <button type="button" className="preset-pill" onClick={resetClipPlanes}>절단 범위 초기화</button>
          </>}
          <button
            type="button"
            className={scissorsActive ? "preset-pill active" : "preset-pill"}
            aria-pressed={scissorsActive}
            title="3D 화면에 영역을 그려 그 부분의 볼륨을 지웁니다."
            onClick={() => {
              setPan3D(false);
              setScissorsActive((v) => !v);
            }}
          >
            영역 지우기 {scissorsActive ? "ON" : "OFF"}
          </button>
          {scissorsActive && (
            <span className="segmented" role="group" aria-label="지울 쪽 선택">
              <button type="button" aria-pressed={scissorsCutInside} onClick={() => setScissorsCutInside(true)}>
                그린 영역 안쪽
              </button>
              <button type="button" aria-pressed={!scissorsCutInside} onClick={() => setScissorsCutInside(false)}>
                그린 영역 바깥쪽
              </button>
            </span>
          )}
          {scissorsCutCount > 0 && (
            <button type="button" className="preset-pill" onClick={() => reset3DScissors()}>
              지운 영역 복원
            </button>
          )}
        </>}
        {frames && <button
          type="button"
          className={show2DOverlays ? "preset-pill active" : "preset-pill"}
          aria-pressed={show2DOverlays}
          onClick={() => setShow2DOverlays((v) => !v)}
        >
          2D 주석 3D 투영 {show2DOverlays ? "ON" : "OFF"}
        </button>}
        {bundle && verifiedVolumeGeometry(bundle.vtk_image_data) && <button
          type="button"
          className={orbitPoint ? "preset-pill active" : "preset-pill"}
          onClick={focusCurrentPoint}
          aria-pressed={!!orbitPoint}
          title={orbitPoint
            ? `3D 회전 중심 LPS: ${orbitPoint.map((value) => value.toFixed(1)).join(", ")} mm`
            : "현재 MPR 관심점을 3D 회전 중심으로 이동"}
        >
          관심점 중심
        </button>}
      </>}
      {showVtkTools && <button
        type="button"
        className={soloPane === activePane ? "preset-pill active" : "preset-pill"}
        aria-pressed={soloPane === activePane}
        title={soloPane === activePane ? "4분할 보기로 복귀 (더블클릭으로도 전환)" : `${paneName} 화면만 크게 보기 (더블클릭으로도 전환)`}
        onClick={() => setSoloPane((pane) => (pane === activePane ? null : activePane))}
      >
        {soloPane === activePane ? "4분할 보기" : `${paneName}만 크게 보기`}
      </button>}
      <button
        type="button"
        className="preset-pill"
        title={fallback ? "WebGL 2 3D 렌더링을 다시 시도합니다." : "WebGL 없이 서버가 만든 2D 단면으로 봅니다."}
        onClick={() => {
          if (fallback && !bundle) {
            setRetry((n) => n + 1);
          } else {
            setFailed("");
            setFallback((n) => !n);
          }
        }}
      >
        {fallback ? "WebGL 2 다시 시도" : "서버 2D"}
      </button>
    </div>
  );
  const orient3D = (direction: Vec3) => {
    const view = views.current[3];
    if (!view?.renderer || !view.rw) return;
    const camera = view.renderer.getActiveCamera();
    const { from, up } = viewForDirection(direction);
    const center = camera.getFocalPoint() as Vec3;
    const distance = camera.getDistance();
    camera.setPosition(...AXES.map((axis) => center[axis] + from[axis] * distance));
    camera.setViewUp(...up);
    view.renderer.resetCameraClippingRange();
    view.rw.getRenderWindow().render();
  };
  const roll3D = (degrees: number) => {
    const view = views.current[3];
    if (!view?.renderer || !view.rw) return;
    // 링을 시계 방향으로 끌면 영상도 시계 방향으로 돈다. vtk roll은 반시계가 양수다.
    view.renderer.getActiveCamera().roll(-degrees);
    view.rw.getRenderWindow().render();
  };
  const bundleDeriv =
    bundle?.vtk_image_data?.derivation &&
    typeof bundle.vtk_image_data.derivation === "object"
      ? (bundle.vtk_image_data.derivation as {
          z_spacing_verified?: boolean;
          z_spacing_source?: string;
          source_dimensions?: [number, number, number];
        })
      : null;
  const fallbackDeriv =
    fallbackInfo && typeof fallbackInfo === "object"
      ? (fallbackInfo as {
          z_spacing_verified?: boolean;
          z_spacing_source?: string;
          source_dimensions?: [number, number, number];
        })
      : null;
  const activeDeriv = bundleDeriv ?? fallbackDeriv;
  const zSpacingUnverified = activeDeriv?.z_spacing_verified === false;
  const zSpacingSource = activeDeriv?.z_spacing_source;
  const zWarningLabel =
    zSpacingSource === "slice_thickness_fallback"
      ? "Z축 간격 미확인 (SliceThickness 참고)"
      : zSpacingSource === "spacing_between_slices_assumed_normal"
        ? "Z축 방향(+normal) 가정 (SpacingBetweenSlices 참고)"
        : "Z축 간격/방향 미확인 (참고용)";
  const zWarningTitle =
    zSpacingSource === "slice_thickness_fallback"
      ? "SpacingBetweenSlices 또는 프레임별 위치 정보가 없어 SliceThickness를 참고해 재구성했습니다. 3D Z축 거리(mm)와 방향은 참고용입니다."
      : "프레임별 위치(ImagePositionPatient)가 없어 +normal 방향으로 적층을 가정했습니다. Z축 방향(머리/발)과 3D 거리는 참고용입니다.";
  return (
    <section
      ref={rootRef}
      className={`volume-view${pending ? " volume-pending" : ""}`}
      inert={pending || undefined}
      aria-label="MPR 및 3D 파생 영상"
      onContextMenu={(e) => e.preventDefault()}
      onPointerDown={(e) => {
        if ((e.target as HTMLElement)?.closest(".viewport-context-menu")) return;
        setContextMenu(null);
        if (e.button === 2) {
          rightDownPos.current = [e.clientX, e.clientY];
        }
      }}
      onPointerUp={(e) => {
        if (e.button === 2 && rightDownPos.current) {
          const [sx, sy] = rightDownPos.current;
          rightDownPos.current = null;
          if (Math.hypot(e.clientX - sx, e.clientY - sy) < 5) {
            const box = rootRef.current?.getBoundingClientRect();
            const rawX = box ? e.clientX - box.left : 24;
            const rawY = box ? e.clientY - box.top : 24;
            const clampedX = box
              ? Math.max(8, Math.min(rawX, Math.max(8, box.width - 248)))
              : rawX;
            const clampedY = box
              ? Math.max(8, Math.min(rawY, Math.max(8, box.height - 260)))
              : rawY;
            setContextMenu({ x: clampedX, y: clampedY });
          }
        }
      }}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        setContextMenu(null);
        setPickPoint(false);
        setPan3D(false);
        setScissorsActive(false);
        mprDragRef.current = null;
      }}
    >
      <div className="volume-toolbar">
        <strong>MPR / 3D</strong>
        {bundle && !fallback && (
          <span className="badge">
            {verifiedVolumeGeometry(bundle.vtk_image_data) ? "환자 좌표 (LPS)" : "참고용 좌표"}
          </span>
        )}
        {zSpacingUnverified && (
          <span className="badge warning" role="status" title={zWarningTitle}>
            {zWarningLabel}
          </span>
        )}
        {activeDeriv?.source_dimensions && (
          <span className="badge warning" role="status" title="2D에서 전체 해상도 원본을 확인할 수 있습니다. 이 크기의 원본에는 치과 AI 분석이 지원되지 않습니다.">
            대용량 영상 표시용 축소 해상도
          </span>
        )}
        {originalResolution && bundle && !fallback && !loading && (
          <span className="badge" role="status">
            원본 해상도 3D · {bundle.vtk_image_data.dimensions.join("×")}
          </span>
        )}
        {(originalResolution || (showVtkTools && activeDeriv?.source_dimensions)) && (
          <button type="button" className="preset-pill" onClick={() => {
            setRenderMode("volume");
            setRequestThreshold(undefined);
            setOriginalResolution((enabled) => !enabled);
          }}>
            {originalResolution ? "기본 해상도로 돌아가기" : "원본 해상도 3D 열기"}
          </button>
        )}
        <span className="badge" role="status">
          로드됨 {loadInfo.loaded}/{loadInfo.total || "확인 중"}
        </span>
        {showVtkTools && pickPoint && <span role="status">단면에서 관심점을 클릭하세요.</span>}
        {showVtkTools && pointError && <span className="warning" role="status">{pointError}</span>}
        {toolbarHost ? createPortal(toolbarControls, toolbarHost) : toolbarControls}
      </div>
      {loading && preview.length ? (
        <div className="mpr-grid mpr-preview" aria-label="MPR 미리보기">
          {preview.map((part) => (
            <div className="mpr-cell" key={part.plane}>
              <span className="mpr-label">{part.plane} ({part.position_mm.toFixed(1)} mm)</span>
              <svg role="img" aria-label={`${part.plane} 미리보기`}
                viewBox={`0 0 ${part.width * part.column_spacing_mm} ${part.height * part.row_spacing_mm}`}>
                <image href={"data:image/png;base64," + part.png_b64} preserveAspectRatio="none"
                  width={part.width * part.column_spacing_mm} height={part.height * part.row_spacing_mm} />
              </svg>
            </div>
          ))}
          <div className="mpr-cell mpr-preview-status" role="status">
            <p>전체 3D 준비 중</p>
            <progress aria-label="전체 3D 수신" max={100} value={transferPercent ?? undefined} />
            {transferPercent !== null && <span>{transferPercent}%</span>}
          </div>
        </div>
      ) : loading ? (
        <div className="empty" role="status">
          <p>원본 목록 {loadInfo.listed}건 확인 · 볼륨 수신 중</p>
          <p>
            로드됨 {loadInfo.loaded} / {loadInfo.total || "확인 중"}
          </p>
          <progress aria-label="볼륨 로딩" />
        </div>
      ) : fallback ? (
        <div className="fallback-volume">
          <p className="warning" role="alert">
            {failed ? `3D 볼륨: ${failed}` : "서버에서 생성한 2D MPR 단면을 표시합니다."}
          </p>
          {fallbackError && <p className="warning" role="alert">2D MPR: {fallbackError} · 단면 조회 실패</p>}
          <div className="actions">
            <select
              aria-label="2D 파생 영상 종류"
              value={fallbackMode}
              onChange={(e) => setFallbackMode(e.target.value)}
            >
              <option value="orthogonal">직교 MPR</option>
              <option value="mip">MIP</option>
              <option value="oblique" disabled={!bundle}>
                자유 사선 MPR (Oblique)
              </option>
            </select>
            {fallbackMode === "oblique" ? (
              <label>
                사선 각도 ({obliqueAngle}°)
                <input
                  aria-label="사선 각도 조절"
                  type="range"
                  min={-85}
                  max={85}
                  step={5}
                  value={obliqueAngle}
                  onChange={(e) => setObliqueAngle(Number(e.target.value))}
                />
              </label>
            ) : (
              <>
                <select
                  aria-label="MPR 평면"
                  value={fallbackPlane}
                  onChange={(e) => selectFallbackSlice(e.target.value)}
                >
                  {["axial", "coronal", "sagittal"].map((p) => (
                    <option key={p}>{p}</option>
                  ))}
                </select>
                <label>
                  단면 인덱스 (0부터)
                  <input
                    type="number"
                    min={0}
                    value={fallbackIndex}
                    onChange={(e) => selectFallbackSlice(fallbackPlane, Math.max(0, Math.trunc(Number(e.target.value))))}
                  />
                </label>
              </>
            )}
            <button type="button" onClick={() => setRetry((n) => n + 1)}>
              볼륨 다시 조회
            </button>
            <button
              type="button"
              disabled={fallbackStatus === "loading"}
              onClick={() => setSliceRetry((n) => n + 1)}
            >
              단면 다시 요청
            </button>
          </div>
          {png ? (
            <img
              src={png}
              onError={() => {
                setPng("");
                setFallbackInfo(null);
                setFallbackStatus("failed");
                setFallbackError("파생 PNG를 읽지 못했습니다. 단면을 다시 조회하세요.");
              }}
              alt={`${fallbackPlane} ${fallbackMode} 파생 영상, 단면 ${fallbackIndex}`}
            />
          ) : fallbackStatus === "failed" ? null : (
            <p role="status">파생 영상 요청 중…</p>
          )}
        </div>
      ) : (
        <div className={`mpr-grid ${soloPane !== null ? "mpr-solo" : ""}`}>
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
                  id={`mpr-lut-${p.id}`}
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
          {[0, 1, 2, 3].map((i) => (
            <div
              className={`mpr-cell ${activePane === i ? "mpr-selected" : ""} ${soloPane !== null && soloPane !== i ? "mpr-hidden" : ""} ${i === 3 && scissorsActive ? "mpr-scissors-active" : ""}`}
              data-selected={activePane === i ? "true" : "false"}
              data-tool={i === 3 ? (scissorsActive ? "scissors" : effectiveTool3D) : pickPoint ? "pick" : activeTool}
              aria-current={activePane === i ? "true" : undefined}
              key={i}
              role={i === 3 ? "region" : undefined}
              aria-label={i === 3 ? "3D 볼륨 조작" : undefined}
              aria-describedby={i === 3 ? keyboardHelpId : undefined}
              tabIndex={i === 3 ? 0 : undefined}
              onFocus={() => selectPane(i as 0 | 1 | 2 | 3)}
              onKeyDown={i === 3 ? (e) => {
                if (e.target !== e.currentTarget || e.ctrlKey || e.altKey || e.metaKey) return;
                const step = CAMERA_STEPS.find(([key]) => key === e.key);
                if (e.key === "Home") fit3D();
                else if (step) step3D(step[3], step[4]);
                else return;
                e.preventDefault();
                e.stopPropagation();
              } : undefined}
              onDoubleClick={(e) => {
                if (pickPoint && i < 3) return;
                if ((e.target as HTMLElement)?.closest("button,input,select,.orientation-cube"))
                  return;
                setSoloPane((cur) => (cur === i ? null : i));
              }}
              onWheel={(e) => {
                if (i >= 3 || !bundle || !bounds || !e.deltaY ||
                    (e.target as HTMLElement).closest("button,input,select")) return;
                const step = volumeAxisSpacing(bundle.vtk_image_data, i);
                const direction = Math.sign(e.deltaY);
                setIndices((old) =>
                  old.map((val, j) => j === i
                    ? Math.max(bounds[i][0], Math.min(bounds[i][1], val + direction * step))
                    : val),
                );
              }}
              onPointerDownCapture={(e) => {
                selectPane(i as 0 | 1 | 2 | 3);
                if (i !== 3 || e.button !== 0 ||
                    (e.target as HTMLElement).closest("button,input,select,.orientation-cube")) return;
                if (isZoom3D && !scissorsActive) {
                  zoom3DStart.current = { pointer: e.pointerId, lastY: e.clientY };
                  e.preventDefault();
                  e.stopPropagation();
                  e.currentTarget.focus({ preventScroll: true });
                  e.currentTarget.setPointerCapture(e.pointerId);
                  return;
                }
                if (!isPan3D || scissorsActive) return;
                const camera = views.current[3]?.renderer.getActiveCamera();
                if (!camera) return;
                const state = mprCameraState(camera);
                if (!camera.getParallelProjection())
                  state.parallelScale = camera.getDistance() * Math.tan(camera.getViewAngle() * Math.PI / 360);
                pan3DStart.current = {
                  pointer: e.pointerId, x: e.clientX, y: e.clientY,
                  position: [...camera.getPosition()] as Vec3, camera: state,
                };
                e.preventDefault();
                e.stopPropagation();
                e.currentTarget.focus({ preventScroll: true });
                e.currentTarget.setPointerCapture(e.pointerId);
              }}
              onPointerMoveCapture={(e) => {
                const zoomDrag = zoom3DStart.current;
                if (i === 3 && zoomDrag && zoomDrag.pointer === e.pointerId) {
                  const view = views.current[3];
                  if (view?.renderer && view.rw) {
                    const dy = e.clientY - zoomDrag.lastY;
                    zoomDrag.lastY = e.clientY;
                    if (dy !== 0) {
                      const camera = view.renderer.getActiveCamera();
                      camera.zoom(Math.exp(-dy / 200));
                      view.renderer.resetCameraClippingRange();
                      view.rw.getRenderWindow().render();
                    }
                  }
                  e.stopPropagation();
                  return;
                }
                const drag = pan3DStart.current;
                const view = views.current[3];
                if (i !== 3 || !drag || drag.pointer !== e.pointerId || !view) return;
                const offset = mprScreenOffset(drag.camera, e.currentTarget.getBoundingClientRect(),
                  e.clientX - drag.x, e.clientY - drag.y);
                if (!offset) return;
                e.stopPropagation();
                const camera = view.renderer.getActiveCamera();
                camera.setFocalPoint(...AXES.map((axis) => drag.camera.focalPoint[axis] - offset[axis]));
                camera.setPosition(...AXES.map((axis) => drag.position[axis] - offset[axis]));
                view.renderer.resetCameraClippingRange();
                view.rw.getRenderWindow().render();
              }}
              onPointerUpCapture={(e) => {
                if (i === 3 && zoom3DStart.current?.pointer === e.pointerId) {
                  zoom3DStart.current = null;
                  if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId);
                  }
                  e.stopPropagation();
                  return;
                }
                if (i === 3 && pan3DStart.current?.pointer === e.pointerId) {
                  pan3DStart.current = null;
                  if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId);
                  }
                  e.stopPropagation();
                }
              }}
              onContextMenu={(e) => {
                if (!(e.target as HTMLElement)?.closest("input,select,textarea")) {
                  e.preventDefault();
                }
              }}
              onPointerDown={(e) => {
                if ((e.button !== 0 && e.button !== 2) || (e.target as HTMLElement)?.closest("button,input,select,.orientation-cube")) return;
                const isRightDrag = e.button === 2;
                if (i === 3) {
                  e.currentTarget.focus({ preventScroll: true });
                  // The 3D pane follows its own tool (rotate/zoom/pan); the sections' W/L tool must not turn a
                  // left drag here into a brightness change. Right drag still adjusts 3D brightness.
                  if (isRightDrag) {
                    mprDragRef.current = {
                      pane: 3,
                      startX: e.clientX,
                      startY: e.clientY,
                      startW: 0,
                      startL: 0,
                      startBrightness: paneBrightness[3],
                      startScale: 1,
                      tool: "brightness3d",
                      camera: { focalPoint: [0, 0, 0], viewUp: [0, 1, 0], direction: [0, 0, 1], parallelScale: 1 },
                      position: [0, 0, 0],
                      pointer: e.pointerId,
                    };
                    e.currentTarget.setPointerCapture(e.pointerId);
                    e.stopPropagation();
                  }
                  return;
                }
                const v = views.current[i];
                const host = hosts.current[i];
                if (!v?.actor || !v?.renderer || !host) return;
                const camera = v.renderer.getActiveCamera();
                const state = mprCameraState(camera);
                if (!isRightDrag && pickPoint && bundle && bounds) {
                  const rect = host.getBoundingClientRect();
                  const offset = mprScreenOffset(
                    state,
                    rect,
                    e.clientX - rect.left - rect.width / 2,
                    e.clientY - rect.top - rect.height / 2,
                  );
                  if (!offset) return;
                  const point = AXES.map((axis) =>
                    axis === i ? indices[i] : state.focalPoint[axis] + offset[axis],
                  ) as Vec3;
                  if (!volumeContainsPoint(bundle.vtk_image_data, point)) {
                    setPointError("현재 단면의 영상 영역 안에서 관심점을 선택하세요.");
                    return;
                  }
                  setIndices(point.map((value, axis) =>
                    Math.max(bounds[axis][0], Math.min(bounds[axis][1], value)),
                  ));
                  setPointError("");
                  setPickPoint(false);
                  return;
                }
                const dragTool: "window" | "zoom" | "pan" | null = isRightDrag
                  ? "window"
                  : activeTool === "window" || activeTool === "select"
                    ? "window"
                    : activeTool === "zoom"
                      ? "zoom"
                      : activeTool === "pan"
                        ? "pan"
                        : null;
                if (dragTool) {
                  mprDragRef.current = {
                    pane: i,
                    startX: e.clientX,
                    startY: e.clientY,
                    startW: v.actor.getProperty().getColorWindow(),
                    startL: v.actor.getProperty().getColorLevel(),
                    startBrightness: paneBrightness[i],
                    startScale: state.parallelScale,
                    tool: dragTool,
                    camera: { ...state, focalPoint: [...state.focalPoint] },
                    position: [...camera.getPosition()] as Vec3,
                    pointer: e.pointerId,
                  };
                  e.currentTarget.setPointerCapture(e.pointerId);
                  if (isRightDrag) e.stopPropagation();
                }
              }}
              onPointerMove={(e) => {
                const d = mprDragRef.current;
                if (!d || d.pane !== i || d.pointer !== e.pointerId) return;
                const dx = e.clientX - d.startX;
                const dy = e.clientY - d.startY;
                if (d.tool === "brightness3d") {
                  const nextBrightness = Math.max(
                    50,
                    Math.min(200, Math.round((d.startBrightness - dy * 0.5) / 5) * 5),
                  );
                  setPaneBrightness((prev) => {
                    if (prev[3] === nextBrightness) return prev;
                    const next: [number, number, number, number] = [...prev];
                    next[3] = nextBrightness;
                    return next;
                  });
                } else if (d.tool === "window") {
                  const step = Math.max(1, d.startW / 250);
                  const nextW = Math.max(1, d.startW + dx * step * 1.5);
                  const nextL = d.startL + dy * step;
                  const vk = views.current[i];
                  if (vk?.actor && vk?.rw) {
                    vk.actor.getProperty().setColorWindow(nextW);
                    vk.actor.getProperty().setColorLevel(nextL);
                    vk.rw.getRenderWindow().render();
                  }
                } else if (d.tool === "zoom") {
                  const v = views.current[i];
                  if (v?.renderer && v?.rw) {
                    const nextScale = Math.max(
                      5,
                      d.startScale * Math.exp(dy / 220),
                    );
                    v.renderer.getActiveCamera().setParallelScale(nextScale);
                    v.rw.getRenderWindow().render();
                  }
                } else {
                  const view = views.current[i];
                  const host = hosts.current[i];
                  if (!view || !host) return;
                  const offset = mprScreenOffset(d.camera, host.getBoundingClientRect(), -dx, -dy);
                  if (!offset) return;
                  const camera = view.renderer.getActiveCamera();
                  camera.setFocalPoint(...AXES.map((axis) => d.camera.focalPoint[axis] + offset[axis]));
                  camera.setPosition(...AXES.map((axis) => d.position[axis] + offset[axis]));
                  view.rw.getRenderWindow().render();
                }
              }}
              onLostPointerCapture={(e) => {
                if (i === 3 && pan3DStart.current?.pointer === e.pointerId) pan3DStart.current = null;
                if (i === 3 && zoom3DStart.current?.pointer === e.pointerId) zoom3DStart.current = null;
                if (mprDragRef.current?.pointer === e.pointerId) {
                  mprDragRef.current = null;
                }
              }}
            >
              <div
                ref={(node) => {
                  hosts.current[i] = node;
                }}
                className={i < 3 && pickPoint ? "vtk-host mpr-pick-point" : "vtk-host"}
                style={
                  i < 3 && lut !== "grayscale"
                    ? { filter: `url(#mpr-lut-${lut})` }
                    : undefined
                }
              />
              {i < 3 && showCrosshairs && crossings[i] && (
                <>
                  <div
                    className="mpr-crosshair-v"
                    style={{
                      left: crossings[i].x,
                      transformOrigin: `50% ${crossings[i].y + CROSS_REACH}px`,
                      transform: `translateX(-50%) rotate(${crossings[i].vertical}deg)`,
                    }}
                    aria-hidden="true"
                  />
                  <div
                    className="mpr-crosshair-h"
                    style={{
                      top: crossings[i].y,
                      transformOrigin: `${crossings[i].x + CROSS_REACH}px 50%`,
                      transform: `translateY(-50%) rotate(${crossings[i].horizontal}deg)`,
                    }}
                    aria-hidden="true"
                  />
                </>
              )}
              {i === 3 && renderMode === "volume" && scissorsActive && (
                <svg
                  className="scissors-overlay"
                  aria-label="3D 볼륨 가위 자유곡선 영역"
                  onPointerDown={(e) => {
                    if (e.button !== 0) return;
                    const rect = e.currentTarget.getBoundingClientRect();
                    const startPt: Point = [
                      e.clientX - rect.left,
                      e.clientY - rect.top,
                    ];
                    scissorsPointsRef.current = [startPt];
                    setScissorsLasso([startPt]);
                    e.currentTarget.setPointerCapture(e.pointerId);
                    e.preventDefault();
                    e.stopPropagation();
                  }}
                  onPointerMove={(e) => {
                    const pts = scissorsPointsRef.current;
                    if (!pts) return;
                    const rect = e.currentTarget.getBoundingClientRect();
                    const pt: Point = [
                      e.clientX - rect.left,
                      e.clientY - rect.top,
                    ];
                    const last = pts[pts.length - 1];
                    if (Math.hypot(pt[0] - last[0], pt[1] - last[1]) >= 3) {
                      pts.push(pt);
                      setScissorsLasso([...pts]);
                    }
                    e.stopPropagation();
                  }}
                  onPointerUp={(e) => {
                    const pts = scissorsPointsRef.current;
                    scissorsPointsRef.current = null;
                    setScissorsLasso(null);
                    if (!pts || pts.length < 3) return;
                    const rect = e.currentTarget.getBoundingClientRect();
                    apply3DScissorsLasso(pts, rect.width, rect.height);
                    e.stopPropagation();
                  }}
                  onPointerCancel={() => {
                    scissorsPointsRef.current = null;
                    setScissorsLasso(null);
                  }}
                >
                  {scissorsLasso && scissorsLasso.length >= 2 && (
                    <polygon
                      points={scissorsLasso.map((p) => p.join(",")).join(" ")}
                      fill="rgba(244, 63, 94, 0.22)"
                      stroke="#f43f5e"
                      strokeWidth={2}
                      strokeDasharray="5 3"
                    />
                  )}
                </svg>
              )}
              {i < 3 && (
                <>
                  <span className="mpr-edge-marker edge-t" aria-hidden="true">{planeEdges[i][0]}</span>
                  <span className="mpr-edge-marker edge-b" aria-hidden="true">{planeEdges[i][1]}</span>
                  <span className="mpr-edge-marker edge-l" aria-hidden="true">{planeEdges[i][2]}</span>
                  <span className="mpr-edge-marker edge-r" aria-hidden="true">{planeEdges[i][3]}</span>
                </>
              )}
              {i === 3 && (
                <>
                  <span id={keyboardHelpId} className="sr-only">
                    방향키로 회전, 더하기와 빼기로 확대 및 축소, Home으로 전체 맞춤. 오른쪽 위 방향 큐브의 면을 누르면 해당 방향에서 봅니다.
                  </span>
                  <div className="mpr-3d-controls" role="group" aria-label="3D 시점 조작">
                    <button type="button" onClick={fit3D} title="볼륨 전체가 보이게 맞춤 (R / Home)">전체 맞춤</button>
                  </div>
                  {!fallback && (
                    <OrientationCube
                      camera={views.current[3]?.renderer?.getActiveCamera?.() ?? null}
                      approximate={!bundle || !verifiedVolumeGeometry(bundle.vtk_image_data)}
                      onView={orient3D}
                      onRoll={roll3D}
                    />
                  )}
                  {renderMode === "points" &&
                    bundle?.vtk_surface_points &&
                    bundle.vtk_surface_points.count === 0 && (
                      <div
                        className="mpr-empty-surface-hint"
                        role="status"
                        style={{
                          position: "absolute",
                          inset: "44px 12px 44px 12px",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          textAlign: "center",
                          pointerEvents: "none",
                          zIndex: 12,
                        }}
                      >
                        <span
                          style={{
                            background: "rgba(15, 23, 42, 0.88)",
                            border: "1px solid #f59e0b",
                            color: "#fde68a",
                            borderRadius: 6,
                            padding: "6px 10px",
                            fontSize: 11,
                            lineHeight: 1.45,
                          }}
                        >
                          표면 점 0개 — 입력 임계값({requestThreshold ?? threshold})이
                          볼륨 범위({Math.round(bundle.vtk_image_data.data_range[0])} ~{" "}
                          {Math.round(bundle.vtk_image_data.data_range[1])})를 벗어났습니다.
                        </span>
                      </div>
                    )}
                </>
              )}
              <span className="mpr-label">
                {i < 3
                  ? `${planeNames[i]} (${indices[i].toFixed(1)} mm)`
                  : renderMode === "points"
                    ? "3D Surface (PolyData)"
                    : `3D Volume (${volumePreset === "ct_bone" ? "CT-Bone" : volumePreset === "ct_soft" ? "CT-Soft" : "Full"})`}
              </span>
              <span className="viewer-mouse-hint">
                {i < 3 ? `휠: 슬라이스 이동 / ${pickPoint ? "클릭: 관심점 선택"
                  : activeTool === "pan" ? "드래그: 이동" : activeTool === "zoom" ? "드래그: 확대" : "드래그: 밝기와 대비"}`
                  : scissorsActive ? "드래그: 절단 범위 그리기"
                  : isPan3D ? "드래그: 이동 / 휠: 확대"
                  : isZoom3D ? "상하 드래그: 확대 및 축소 / 휠: 확대"
                  : "드래그: 회전 / Shift+드래그: 이동 / 휠: 확대"}
              </span>
              {i === 3 && !fallback && boxLabel && (
                <span className="mpr-label mpr-box-label">{boxLabel}</span>
              )}
              {i < 3 && bundle && bounds && (
                <input
                  aria-label={`${planeNames[i]} 단면`}
                  type="range"
                  min={bounds[i][0]}
                  max={bounds[i][1]}
                  step={Math.min(...bundle.vtk_image_data.spacing)}
                  value={indices[i]}
                  onChange={(e) => {
                    const nextVal = Number(e.target.value);
                    const v = views.current[i];
                    if (v?.mapper && v?.rw) {
                      v.mapper.setSlice(nextVal);
                      v.rw.getRenderWindow().render();
                    }
                    setIndices((old) =>
                      old.map((val, j) => (j === i ? nextVal : val)),
                    );
                  }}
                />
              )}
            </div>
          ))}
        </div>
      )}
      {showVtkTools && contextMenu && (
        <div
          className="viewport-context-menu"
          role="menu"
          aria-label="3D 및 MPR 우클릭 빠른 도구 메뉴"
          style={{ left: contextMenu.x, top: contextMenu.y }}
          onPointerDown={(e) => e.stopPropagation()}
        >
          <div className="vcm-section">
            <span className="vcm-title">3D 시점 및 프리셋</span>
            <div className="vcm-grid">
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  views.current[3]?.resetView?.();
                  setContextMenu(null);
                }}
              >
                시점 초기화
              </button>
              <button
                type="button"
                role="menuitem"
                className={renderMode === "volume" && volumePreset === "ct_bone" ? "selected" : ""}
                onClick={() => {
                  selectVolumePreset("ct_bone");
                  setContextMenu(null);
                }}
              >
                CT-Bone
              </button>
              <button
                type="button"
                role="menuitem"
                className={renderMode === "volume" && volumePreset === "ct_soft" ? "selected" : ""}
                onClick={() => {
                  selectVolumePreset("ct_soft");
                  setContextMenu(null);
                }}
              >
                CT-Soft
              </button>
              <button
                type="button"
                role="menuitem"
                className={renderMode === "volume" && volumePreset === "default" ? "selected" : ""}
                onClick={() => {
                  selectVolumePreset("default");
                  setContextMenu(null);
                }}
              >
                Full Range
              </button>
            </div>
          </div>
          <div className="vcm-section">
            <span className="vcm-title">표시 및 전환</span>
            <div className="vcm-grid">
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setShowCrosshairs((v) => !v);
                  setContextMenu(null);
                }}
              >
                교차선 {showCrosshairs ? "OFF" : "ON"}
              </button>
              {frames && <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setShow2DOverlays((v) => !v);
                  setContextMenu(null);
                }}
              >
                2D 주석 투영 {show2DOverlays ? "OFF" : "ON"}
              </button>}
              {showVolumeTools && <button
                type="button"
                role="menuitem"
                onClick={() => {
                  if (showCrop) resetClipPlanes();
                  setShowCrop((v) => !v);
                  setContextMenu(null);
                }}
              >
                절단 범위 {showCrop ? "OFF" : "ON"}
              </button>}
              {onBackTo2D && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    onBackTo2D();
                    setContextMenu(null);
                  }}
                >
                  2D 뷰어 복귀
                </button>
              )}
            </div>
          </div>
        </div>
      )}
      <details className="provenance">
        <summary>파생 영상 provenance · 원본 프레임 보고서와 분리</summary>
        <pre>
          {JSON.stringify(
            fallback ? fallbackInfo : bundle?.vtk_image_data.derivation,
            null,
            2,
          )}
        </pre>
      </details>
    </section>
  );
}
