import { useEffect, useRef, useState } from "react";
import { ApiClient, seriesPath } from "./api";
import { decodeVolume, volumeBounds } from "./volume";
import type { DicomSource, VtkBundle } from "./types";

async function vtk() {
  await Promise.all([
    import("@kitware/vtk.js/Rendering/Profiles/Geometry"),
    import("@kitware/vtk.js/Rendering/Profiles/Volume"),
  ]);
  const modules = await Promise.all([
    import("@kitware/vtk.js/Rendering/Misc/GenericRenderWindow"),
    import("@kitware/vtk.js/Common/DataModel/ImageData"),
    import("@kitware/vtk.js/Common/Core/DataArray"),
    import("@kitware/vtk.js/Rendering/Core/ImageMapper"),
    import("@kitware/vtk.js/Rendering/Core/ImageSlice"),
    import("@kitware/vtk.js/Rendering/Core/VolumeMapper"),
    import("@kitware/vtk.js/Rendering/Core/Volume"),
    import("@kitware/vtk.js/Rendering/Core/ColorTransferFunction"),
    import("@kitware/vtk.js/Common/DataModel/PiecewiseFunction"),
    import("@kitware/vtk.js/Common/DataModel/PolyData"),
    import("@kitware/vtk.js/Rendering/Core/Mapper"),
    import("@kitware/vtk.js/Rendering/Core/Actor"),
  ]);
  return modules.map((m) => m.default) as any[];
}
const planeNames = ["Sagittal · LPS X", "Coronal · LPS Y", "Axial · LPS Z"];
export function VolumeView({
  source,
  api,
  onError,
}: {
  source: DicomSource;
  api: ApiClient;
  onError: (error: Error) => void;
}) {
  const hosts = useRef<(HTMLDivElement | null)[]>([]),
    views = useRef<any[]>([]);
  const [bundle, setBundle] = useState<VtkBundle | null>(null),
    [loading, setLoading] = useState(true),
    [fallback, setFallback] = useState(false),
    [failed, setFailed] = useState(""),
    [retry, setRetry] = useState(0),
    [indices, setIndices] = useState([0, 0, 0]),
    [threshold, setThreshold] = useState(""),
    [requestThreshold, setRequestThreshold] = useState<number | undefined>(),
    [renderMode, setRenderMode] = useState("volume");
  const [png, setPng] = useState(""),
    [fallbackPlane, setFallbackPlane] = useState("axial"),
    [fallbackIndex, setFallbackIndex] = useState(0),
    [fallbackMode, setFallbackMode] = useState("orthogonal"),
    [fallbackInfo, setFallbackInfo] = useState<unknown>(null);
  const path = seriesPath(source.study.study_id, source.series.series_id),
    identity = {
      issuer: source.study.issuer,
      patient_id: source.study.patient_id,
    };
  useEffect(() => {
    let cancelled = false;
    setBundle(null);
    setLoading(true);
    setFailed("");
    api
      .post<VtkBundle>(path + "/vtk-bundle", {
        ...identity,
        dtype: "float32",
        include_scalars: true,
        ...(requestThreshold === undefined
          ? {}
          : { threshold: requestThreshold }),
      })
      .then((result) => {
        if (!cancelled) {
          decodeVolume(result.vtk_image_data);
          if (result.series_uid !== source.series.series_id)
            throw new Error("볼륨 시리즈 식별 정보가 다릅니다.");
          setBundle(result);
          setIndices(
            volumeBounds(result.vtk_image_data).map(
              ([lo, hi]) => (lo + hi) / 2,
            ),
          );
          setFallback(!document.createElement("canvas").getContext("webgl2"));
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setFailed(error.message);
          setFallback(true);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [source.hash, retry, requestThreshold]);
  useEffect(() => {
    if (!bundle || fallback) return;
    let disposed = false;
    const cleanups: (() => void)[] = [];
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
          Mapper,
          Actor,
        ] = await vtk();
        if (disposed) return;
        const p = bundle.vtk_image_data,
          image = Image.newInstance();
        image.setDimensions(...p.dimensions);
        image.setSpacing(...p.spacing);
        image.setOrigin(...p.origin);
        image.setDirection(...p.direction);
        image.getPointData().setScalars(
          ArrayType.newInstance({
            name: "B verified scalars",
            values: decodeVolume(p),
            numberOfComponents: 1,
          }),
        );
        cleanups.push(() => image.delete());
        for (let i = 0; i < 4; i++) {
          const element = hosts.current[i];
          if (!element) continue;
          const rw = Window.newInstance({ background: [0, 0, 0] });
          rw.setContainer(element);
          const renderer = rw.getRenderer();
          if (i < 3) {
            const mapper = ImageMapper.newInstance();
            mapper.setInputData(image);
            mapper.setSlicingMode(i + 3);
            const bounds = volumeBounds(p);
            mapper.setSlice((bounds[i][0] + bounds[i][1]) / 2);
            const actor = Slice.newInstance();
            actor.setMapper(mapper);
            actor
              .getProperty()
              .setColorWindow(Math.max(1, p.data_range[1] - p.data_range[0]));
            actor
              .getProperty()
              .setColorLevel((p.data_range[1] + p.data_range[0]) / 2);
            renderer.addActor(actor);
            renderer.getActiveCamera().setParallelProjection(true);
            const normal = [0, 0, 0];
            normal[i] = 1;
            const center = image.getCenter();
            renderer.getActiveCamera().setFocalPoint(...center);
            renderer
              .getActiveCamera()
              .setPosition(
                ...center.map((n: number, j: number) => n + normal[j] * 1000),
              );
            const up = i === 2 ? [0, -1, 0] : [0, 0, 1];
            renderer.getActiveCamera().setViewUp(...up);
            views.current[i] = { mapper, rw };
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
            mapper.setInputData(image);
            mapper.setSampleDistance(Math.min(...p.spacing) / 2);
            const actor = Volume.newInstance();
            actor.setMapper(mapper);
            const color = Color.newInstance(),
              opacity = Opacity.newInstance();
            const [lo, hi] = p.data_range;
            color.addRGBPoint(lo, 0, 0, 0);
            color.addRGBPoint(hi, 1, 1, 1);
            opacity.addPoint(lo, 0);
            opacity.addPoint(hi, 0.7);
            actor.getProperty().setRGBTransferFunction(0, color);
            actor.getProperty().setScalarOpacity(0, opacity);
            actor.getProperty().setShade(false);
            renderer.addVolume(actor);
            cleanups.push(() => {
              actor.delete();
              mapper.delete();
              color.delete();
              opacity.delete();
            });
          }
          renderer.resetCamera();
          rw.resize();
          rw.getRenderWindow().render();
          const observer = new ResizeObserver(() => {
            if (!disposed) rw.resize();
          });
          observer.observe(element);
          cleanups.push(() => {
            observer.disconnect();
            rw.setContainer(null);
            rw.delete();
          });
        }
      } catch (error) {
        if (!disposed) {
          setFailed((error as Error).message);
          setFallback(true);
        }
      }
    })();
    return () => {
      disposed = true;
      views.current = [];
      cleanups.reverse().forEach((fn) => {
        try {
          fn();
        } catch {
          /* GPU context already lost */
        }
      });
    };
  }, [bundle, fallback, renderMode]);
  useEffect(() => {
    indices.forEach((value, index) => {
      const v = views.current[index];
      if (v) {
        v.mapper.setSlice(value);
        v.rw.getRenderWindow().render();
      }
    });
  }, [indices]);
  useEffect(() => {
    if (!fallback) return;
    let cancelled = false;
    setPng("");
    const body: any = {
      ...identity,
      mode: fallbackMode,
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
      body.normal = [Math.SQRT1_2, 0, Math.SQRT1_2];
      body.up = [0, 1, 0];
      body.size = [256, 256];
      body.step_mm = Math.min(...p.spacing);
    }
    const timer = setTimeout(() => {
      api
        .post<any>(path + "/mpr-fallback", body)
        .then((result) => {
          if (!cancelled) {
            setPng("data:image/png;base64," + result.png_b64);
            setFallbackInfo(result.derivation);
          }
        })
        .catch((error) => {
          if (!cancelled) {
            setFailed(error.message);
            onError(error);
          }
        });
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [fallback, fallbackPlane, fallbackIndex, fallbackMode, bundle]);
  return (
    <section className="volume-view" aria-label="MPR 및 3D 파생 영상">
      <div className="volume-toolbar">
        <strong>MPR / 3D</strong>
        <span className="badge">LPS · B 검증 좌표</span>
        <button onClick={() => setFallback((n) => !n)}>
          {fallback ? "WebGL 2 다시 시도" : "서버 2D 표시"}
        </button>
        <select
          aria-label="3D 표시 방식"
          value={renderMode}
          onChange={(e) => setRenderMode(e.target.value)}
        >
          <option value="volume">볼륨 렌더링</option>
          <option value="points" disabled={!bundle?.vtk_surface_points}>
            임계값 표면 점 (PolyData)
          </option>
        </select>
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
      </div>
      {loading ? (
        <div className="empty" role="status">
          시리즈 전체 페이지와 볼륨을 준비하는 중…
        </div>
      ) : fallback ? (
        <div className="fallback-volume">
          <p className="warning">
            {failed || "WebGL 2 미사용"} · 서버 2D 파생 영상으로 표시합니다.
          </p>
          <div className="actions">
            <select
              aria-label="2D 파생 영상 종류"
              value={fallbackMode}
              onChange={(e) => setFallbackMode(e.target.value)}
            >
              <option value="orthogonal">직교 MPR</option>
              <option value="mip">MIP</option>
              <option value="oblique" disabled={!bundle}>
                사선 MPR · LPS 중심 45°
              </option>
            </select>
            <select
              aria-label="MPR 평면"
              value={fallbackPlane}
              onChange={(e) => {
                setFallbackIndex(0);
                setFallbackPlane(e.target.value);
              }}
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
                onChange={(e) =>
                  setFallbackIndex(Math.max(0, Number(e.target.value)))
                }
              />
            </label>
            <button onClick={() => setRetry((n) => n + 1)}>
              볼륨 다시 조회
            </button>
          </div>
          {png ? (
            <img
              src={png}
              onError={() => {
                setPng("");
                setFailed(
                  "B의 파생 PNG를 읽지 못했습니다. 요청 조건을 확인하고 재시도하세요.",
                );
              }}
              alt={`${fallbackPlane} ${fallbackMode} 파생 영상, 단면 ${fallbackIndex}`}
            />
          ) : (
            <p role="status">
              파생 영상 요청 중 또는 실패 · 위 안내를 확인하세요.
            </p>
          )}
        </div>
      ) : (
        <div className="mpr-grid">
          {[0, 1, 2, 3].map((i) => (
            <div className="mpr-cell" key={i}>
              <div
                ref={(node) => {
                  hosts.current[i] = node;
                }}
                className="vtk-host"
              />
              <span className="mpr-label">
                {i < 3
                  ? planeNames[i]
                  : renderMode === "points"
                    ? "3D · 표면 점"
                    : "3D · 볼륨"}
              </span>
              {i < 3 && bundle && (
                <input
                  aria-label={`${planeNames[i]} 단면`}
                  type="range"
                  min={volumeBounds(bundle.vtk_image_data)[i][0]}
                  max={volumeBounds(bundle.vtk_image_data)[i][1]}
                  step={Math.min(...bundle.vtk_image_data.spacing)}
                  value={indices[i]}
                  onChange={(e) =>
                    setIndices((old) =>
                      old.map((v, j) => (j === i ? Number(e.target.value) : v)),
                    )
                  }
                />
              )}
            </div>
          ))}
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
