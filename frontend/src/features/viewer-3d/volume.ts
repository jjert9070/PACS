import type { FrameDraft, Point, VtkBundle, VtkImagePayload } from "../../entities";
import { pointInPolygon2D } from "../../entities/measurement";
import type { Vec3 } from "../../shared/lib/geometry3d";

// Decode B's little-endian, x-fastest scalars without reordering LPS geometry.
export const MAX_ORIGINAL_VOLUME_VOXELS = 128 * 1024 * 1024;

export function decodeVolume(
  data: VtkImagePayload, binary?: Uint8Array<ArrayBuffer>, maxVoxels = 100_000_000,
): Float32Array | Int16Array {
  if (
    !data.dimensions?.every((n) => Number.isInteger(n) && n > 0) ||
    data.dimensions.length !== 3
  )
    throw new Error("볼륨 크기가 올바르지 않습니다.");
  const count = data.dimensions.reduce((a, b) => a * b, 1);
  if (count > maxVoxels || count !== data.scalars_length)
    throw new Error("볼륨 데이터 길이 또는 메모리 한도를 확인하세요.");
  if (
    data.spacing?.length !== 3 ||
    !data.spacing.every((n) => Number.isFinite(n) && n > 0) ||
    data.origin?.length !== 3 ||
    !data.origin.every(Number.isFinite) ||
    data.direction?.length !== 9 ||
    !data.direction.every(Number.isFinite)
  )
    throw new Error("볼륨 좌표 정보가 올바르지 않습니다.");
  const direction = data.direction;
  for (let i = 0; i < 3; i++)
    for (let j = i; j < 3; j++) {
      let dot = 0;
      for (let k = 0; k < 3; k++)
        dot += direction[i * 3 + k] * direction[j * 3 + k];
      if (Math.abs(dot - (i === j ? 1 : 0)) > 1e-4)
        throw new Error("볼륨 방향 행렬이 직교하지 않습니다.");
    }
  const stride =
    data.scalars_dtype === "float32"
      ? 4
      : data.scalars_dtype === "int16"
        ? 2
        : 0;
  if (
    !stride || (!binary && (
      typeof data.scalars_b64 !== "string" ||
      data.scalars_b64.length > Math.ceil((count * stride) / 3) * 4
    ))
  )
    throw new Error("지원하지 않는 스칼라 규격입니다.");
  const bytes = binary ?? Uint8Array.from(atob(data.scalars_b64!), (c) => c.charCodeAt(0));
  if (bytes.byteLength !== count * stride)
    throw new Error("볼륨 바이트 수가 다릅니다.");
  if (binary && stride === 4 && new Uint8Array(new Uint16Array([1]).buffer)[0] === 1) {
    const output = new Float32Array(bytes.buffer, bytes.byteOffset, count);
    if (output.some((value) => !Number.isFinite(value))) throw new Error("볼륨에 유한하지 않은 값이 있습니다.");
    return output;
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const output =
    data.scalars_dtype === "float32"
      ? new Float32Array(count)
      : new Int16Array(count);
  for (let i = 0; i < count; i++) {
    const v =
      stride === 4
        ? view.getFloat32(i * stride, true)
        : view.getInt16(i * stride, true);
    if (!Number.isFinite(v))
      throw new Error("볼륨에 유한하지 않은 값이 있습니다.");
    output[i] = v;
  }
  return output;
}
export function volumeBounds(data: VtkImagePayload): [number, number][] {
  const corners: number[][] = [];
  for (const i of [0, data.dimensions[0] - 1])
    for (const j of [0, data.dimensions[1] - 1])
      for (const k of [0, data.dimensions[2] - 1])
        corners.push(
          data.origin.map(
            (origin, axis) =>
              origin +
              data.direction[axis] * i * data.spacing[0] +
              data.direction[axis + 3] * j * data.spacing[1] +
              data.direction[axis + 6] * k * data.spacing[2],
          ),
        );
  return [0, 1, 2].map((axis) => [
    Math.min(...corners.map((p) => p[axis])),
    Math.max(...corners.map((p) => p[axis])),
  ]);
}

export function volumeEntryPoint(
  bundle: VtkBundle, sopUid: string, frameIndex: number, pixel: Point | null,
): Vec3 | null {
  const k = bundle.source_frames?.findIndex(([uid, frame]) => uid === sopUid && frame === frameIndex) ?? -1;
  if (k < 0 || k >= bundle.vtk_image_data.dimensions[2]) return null;
  const { dimensions } = bundle.vtk_image_data;
  const [columnStep, rowStep] = bundle.source_pixel_step ?? [1, 1];
  const offset = [
    Math.max(0, Math.min(dimensions[0] - 1, pixel ? pixel[0] / columnStep : (dimensions[0] - 1) / 2)),
    Math.max(0, Math.min(dimensions[1] - 1, pixel ? pixel[1] / rowStep : (dimensions[1] - 1) / 2)),
    k,
  ];
  return vtkIndexToWorld(bundle.vtk_image_data, offset[0], offset[1], offset[2]);
}

export function volumeSourceFrame(bundle: VtkBundle, point: Vec3) {
  const data = bundle.vtk_image_data;
  const index = volumeVoxelIndex(data, point).map((value, axis) =>
    Math.max(0, Math.min(data.dimensions[axis] - 1, value)));
  const [columnStep, rowStep] = bundle.source_pixel_step ?? [1, 1];
  const frame = bundle.source_frames?.[Math.round(index[2])];
  return frame ? { frame, pixel: [Math.round(index[0] * columnStep), Math.round(index[1] * rowStep)] as Point } : null;
}

export function volumeAxisSpacing(data: VtkImagePayload, axis: number) {
  let closest = 0;
  for (const i of [1, 2]) {
    if (Math.abs(data.direction[3 * i + axis]) > Math.abs(data.direction[3 * closest + axis])) closest = i;
  }
  return data.spacing[closest];
}

export type VolumePreset = "default" | "ct_bone" | "ct_soft";

/**
 * Default MPR window when the 2D viewer has no W/L of its own. The full data range is useless for dental
 * CBCT: a few metal or padding voxels (e.g. -2000..30516 with 99.9% below 4120) push every tissue value
 * to the black end. Use the 0.5 percentile as the floor and the 99.5 percentile of the voxels above it as the
 * ceiling, from a strided sample.
 */
export function robustWindow(
  values: ArrayLike<number>,
  range: [number, number],
): { center: number; width: number } {
  const full = { center: (range[0] + range[1]) / 2, width: Math.max(1, range[1] - range[0]) };
  const n = values.length;
  if (!n) return full;
  const step = Math.max(1, Math.floor(n / 262144));
  const sample = new Float64Array(Math.ceil(n / step));
  let count = 0;
  for (let i = 0; i < n; i += step) {
    const v = values[i];
    if (Number.isFinite(v)) sample[count++] = v;
  }
  if (!count) return full;
  const sorted = sample.subarray(0, count).sort();
  const lo = sorted[Math.floor((count - 1) * 0.005)];
  // Air and the area outside the scan cylinder can fill most of the volume, so take the upper bound
  // from the voxels above the background only.
  let first = 0;
  while (first < count && sorted[first] <= lo) first++;
  if (first >= count) return full;
  const hi = sorted[first + Math.ceil((count - 1 - first) * 0.995)];
  if (!(hi - lo >= 1)) return full;
  return { center: (lo + hi) / 2, width: hi - lo };
}

export function volumePresetTransfer(
  preset: VolumePreset,
  range: [number, number],
): {
  colorPoints: [number, number, number, number][];
  opacityPoints: [number, number][];
  shade: boolean;
} {
  const [lo, hi] = range;
  const rawSpan = Math.max(1, hi - lo);
  // Dental CBCT scans with metal restorations/implants can have extreme upper HU spikes
  // (e.g. 10,000-30,000), which otherwise push relative bone/soft thresholds above normal anatomy.
  const effectiveHi = rawSpan > 6000 ? Math.min(hi, lo + 4500) : hi;
  const span = Math.max(1, effectiveHi - lo);
  if (preset === "ct_bone") {
    const t0 = lo + span * 0.25;
    const t1 = lo + span * 0.55;
    const t2 = lo + span * 0.85;
    return {
      colorPoints: [
        [lo, 0, 0, 0],
        [t0, 0.35, 0.24, 0.18],
        [t1, 0.86, 0.78, 0.62],
        [t2, 0.99, 0.96, 0.88],
        [effectiveHi, 1, 1, 1],
      ],
      opacityPoints: [
        [lo, 0],
        [t0, 0],
        [t1, 0.28],
        [t2, 0.72],
        [effectiveHi, 0.92],
      ],
      shade: true,
    };
  }
  if (preset === "ct_soft") {
    const t0 = lo + span * 0.15;
    const t1 = lo + span * 0.45;
    const t2 = lo + span * 0.75;
    return {
      colorPoints: [
        [lo, 0, 0, 0],
        [t0, 0.22, 0.28, 0.36],
        [t1, 0.62, 0.68, 0.74],
        [t2, 0.9, 0.92, 0.95],
        [effectiveHi, 1, 1, 1],
      ],
      opacityPoints: [
        [lo, 0],
        [t0, 0.04],
        [t1, 0.32],
        [t2, 0.58],
        [effectiveHi, 0.78],
      ],
      shade: true,
    };
  }
  return {
    colorPoints: [
      [lo, 0, 0, 0],
      [hi, 1, 1, 1],
    ],
    opacityPoints: [
      [lo, 0],
      [hi, 0.7],
    ],
    shade: false,
  };
}

export function obliqueNormalFromDegrees(
  degrees: number,
): [number, number, number] {
  const clamped = Number.isFinite(degrees)
    ? Math.max(-85, Math.min(85, degrees))
    : 0;
  const rad = (clamped * Math.PI) / 180;
  return [Math.sin(rad), 0, Math.cos(rad)];
}

type Axis3 = readonly [number, number, number];
/**
 * Sagittal, coronal and axial MPR cameras in LPS. `from` is the side the camera stands on and
 * `edges` are the letters drawn at the top, bottom, left and right of the pane.
 * Screen right is viewing direction x up, so coronal is seen from the front and axial from the feet
 * to keep the patient's right on the left of the screen.
 */
export const MPR_VIEWS: readonly {
  from: Axis3;
  up: Axis3;
  edges: readonly [string, string, string, string];
  /** LPS axes of the two crosshair lines, vertical first. Each lies in both crossing slices. */
  lines: readonly [0 | 1 | 2, 0 | 1 | 2];
}[] = [
  { from: [1, 0, 0], up: [0, 0, 1], edges: ["S", "I", "A", "P"], lines: [2, 1] },
  { from: [0, -1, 0], up: [0, 0, 1], edges: ["S", "I", "R", "L"], lines: [2, 0] },
  { from: [0, 0, -1], up: [0, -1, 0], edges: ["A", "P", "R", "L"], lines: [1, 0] },
];

const cross = (a: Axis3, b: Axis3): Axis3 => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
const dot = (a: Axis3, b: Axis3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a: Axis3): Axis3 => {
  const n = Math.hypot(...a) || 1;
  return [a[0] / n, a[1] / n, a[2] / n];
};

type MprCamera = { focalPoint: Axis3; direction: Axis3; viewUp: Axis3; parallelScale: number };
type PaneSize = { width: number; height: number };

function mprScreenBasis(camera: MprCamera, size: PaneSize) {
  if (!(size.width > 0 && size.height > 0 && camera.parallelScale > 0)) return null;
  const direction = unit(camera.direction);
  const right = unit(cross(direction, camera.viewUp));
  return { right, up: cross(right, direction), pixelsPerMm: size.height / (2 * camera.parallelScale) };
}

export function mprScreenOffset(camera: MprCamera, size: PaneSize, dx: number, dy: number): Vec3 | null {
  const basis = mprScreenBasis(camera, size);
  if (!basis) return null;
  const { right, up, pixelsPerMm } = basis;
  return [0, 1, 2].map((axis) => (right[axis] * dx - up[axis] * dy) / pixelsPerMm) as Vec3;
}

export function volumeContainsPoint(data: VtkImagePayload, point: Axis3): boolean {
  if (!point.every(Number.isFinite)) return false;
  return volumeVoxelIndex(data, point).every((index, axis) =>
    index >= -0.5 && index <= data.dimensions[axis] - 0.5);
}

function volumeVoxelIndex(data: VtkImagePayload, point: Axis3) {
  const offset = point.map((value, axis) => value - data.origin[axis]) as Vec3;
  return data.dimensions.map((_, axis) => {
    const [x, y, z] = data.direction.slice(axis * 3, axis * 3 + 3);
    return dot(offset, [x, y, z]) / data.spacing[axis];
  });
}

export function verifiedVolumeGeometry(data: VtkImagePayload): boolean {
  return data.dimensions.every((size) => size > 1) &&
    (data.derivation as { z_spacing_verified?: boolean } | null)?.z_spacing_verified === true;
}

/** View-up of a pane whose image is turned clockwise on screen, the same way in all three panes. */
export function mprViewUp(pane: number, degrees: number): Axis3 {
  const { from, up } = MPR_VIEWS[pane];
  const right = cross([-from[0], -from[1], -from[2]], up);
  const c = Math.cos((degrees * Math.PI) / 180),
    s = Math.sin((degrees * Math.PI) / 180);
  return [0, 1, 2].map((n) => c * up[n] - s * right[n]) as unknown as Axis3;
}

export type MprCross = { x: number; y: number; vertical: number; horizontal: number };
/**
 * Where a parallel camera really shows an LPS point (pixels from the pane's top left) and how many
 * degrees clockwise each crosshair line is turned. Zoom, pan, pane shape and rotation all count.
 */
export function mprCross(
  pane: number,
  camera: MprCamera,
  size: PaneSize,
  point: Axis3,
): MprCross | null {
  const basis = mprScreenBasis(camera, size);
  if (!basis) return null;
  const { right, up, pixelsPerMm } = basis;
  const offset: Axis3 = [0, 1, 2].map((n) => point[n] - camera.focalPoint[n]) as unknown as Axis3;
  const [v, h] = MPR_VIEWS[pane].lines;
  // A line has no head or tail, so each angle is kept within a quarter turn of its rest position.
  const quarter = (degrees: number) => degrees - 180 * Math.round(degrees / 180) + 0;
  const result = {
    x: size.width / 2 + dot(offset, right) * pixelsPerMm,
    y: size.height / 2 - dot(offset, up) * pixelsPerMm,
    vertical: quarter((Math.atan2(right[v], up[v]) * 180) / Math.PI),
    horizontal: quarter((Math.atan2(-up[h], right[h]) * 180) / Math.PI),
  };
  return Object.values(result).every(Number.isFinite) ? result : null;
}

// Exact match with Python vtk_handoff.vtk_index_to_world:
// (i_vtk, j_vtk, k_vtk) = (col x, row y, slice k) -> DICOM LPS (X, Y, Z) mm
export function vtkIndexToWorld(
  data: VtkImagePayload,
  i: number,
  j: number,
  k: number,
  world: Vec3 = [0, 0, 0],
): [number, number, number] {
  const [ox, oy, oz] = data.origin;
  const [sx, sy, sz] = data.spacing;
  const d = data.direction;
  world[0] = ox + d[0] * i * sx + d[3] * j * sy + d[6] * k * sz;
  world[1] = oy + d[1] * i * sx + d[4] * j * sy + d[7] * k * sz;
  world[2] = oz + d[2] * i * sx + d[5] * j * sy + d[8] * k * sz;
  return world;
}

export function cutVolumeScalars(
  payload: VtkImagePayload,
  original: Float32Array,
  edited: Float32Array | null,
  polygon: Point[],
  cutInside: boolean,
  project: (world: Vec3) => ArrayLike<number>,
): Float32Array | null {
  const [nx, ny, nz] = payload.dimensions;
  const background = payload.data_range[0];
  const world: Vec3 = [0, 0, 0];
  let values = edited ?? original;
  let changed = false;
  for (let k = 0; k < nz; k++) {
    for (let j = 0; j < ny; j++) {
      for (let i = 0; i < nx; i++) {
        const index = i + nx * (j + ny * k);
        if (values[index] <= background) continue;
        const screen = project(vtkIndexToWorld(payload, i, j, k, world));
        if (!Number.isFinite(screen[0]) || !Number.isFinite(screen[1])) continue;
        if (pointInPolygon2D([screen[0], screen[1]], polygon) !== cutInside) continue;
        // Copy-on-write keeps the original scalars available to MPR and to Undo.
        if (values === original) values = new Float32Array(original);
        values[index] = background;
        changed = true;
      }
    }
  }
  return changed ? values : null;
}

export type Projected3DOverlays = {
  pointCoords: Float32Array;
  pointVerts: Uint32Array;
  lineCoords: Float32Array;
  lineCells: Uint32Array;
  overlayCount: number;
};

export function projectFrameOverlaysTo3D(
  payload: VtkImagePayload,
  frames?: Record<number, FrameDraft>,
): Projected3DOverlays {
  const pointList: number[] = [];
  const linePoints: number[] = [];
  const lineCells: number[] = [];
  let lineVertexOffset = 0;
  let overlayCount = 0;

  if (!frames) {
    return {
      pointCoords: new Float32Array(0),
      pointVerts: new Uint32Array(0),
      lineCoords: new Float32Array(0),
      lineCells: new Uint32Array(0),
      overlayCount: 0,
    };
  }

  const maxK = Math.max(0, payload.dimensions[2] - 1);
  const pushPolyline = (pts: [number, number][], k: number, closed = false) => {
    if (pts.length < 2) return;
    const count = closed ? pts.length + 1 : pts.length;
    lineCells.push(count);
    for (let idx = 0; idx < pts.length; idx++) {
      const [wx, wy, wz] = vtkIndexToWorld(
        payload,
        pts[idx][0],
        pts[idx][1],
        k,
      );
      linePoints.push(wx, wy, wz);
      lineCells.push(lineVertexOffset + idx);
    }
    if (closed) lineCells.push(lineVertexOffset);
    lineVertexOffset += pts.length;
  };
  const pushMarker = (pt: [number, number], k: number) => {
    const [wx, wy, wz] = vtkIndexToWorld(payload, pt[0], pt[1], k);
    pointList.push(wx, wy, wz);
  };

  const sourceIds: string[] = Array.isArray(
    (payload.derivation as { source_ids?: unknown } | undefined)?.source_ids,
  )
    ? (payload.derivation as { source_ids: unknown[] }).source_ids.filter(
        (s): s is string => typeof s === "string",
      )
    : [];

  for (const [key, f] of Object.entries(frames)) {
    let rawK = Number.isInteger(f.ref?.frame_index)
      ? f.ref.frame_index
      : Number(key);
    const refSourceId = f.ref?.source_id;
    if (refSourceId && sourceIds.length > 1) {
      const matched = sourceIds.findIndex(
        (sid) =>
          sid === refSourceId ||
          sid.endsWith(`/${refSourceId}`) ||
          refSourceId.endsWith(`/${sid}`),
      );
      if (matched >= 0) rawK = matched;
    }
    if (!Number.isFinite(rawK)) continue;
    const k = Math.max(0, Math.min(maxK, rawK));

    const hidden = new Set(f.hiddenObjectIds ?? []);
    for (const a of (f.annotations || []).filter(
      (a) => !hidden.has(a.annotation_id),
    )) {
      overlayCount++;
      if (a.kind === "line") {
        pushPolyline(a.points, k, false);
        pushMarker(a.points[0], k);
        pushMarker(a.points[1], k);
      } else if (a.kind === "rectangle") {
        const [x0, y0, x1, y1] = a.bounds;
        pushPolyline(
          [
            [x0, y0],
            [x1 - 1, y0],
            [x1 - 1, y1 - 1],
            [x0, y1 - 1],
          ],
          k,
          true,
        );
      }
    }

    for (const d of (f.drawings || []).filter((d) => !hidden.has(d.id))) {
      overlayCount++;
      if (d.kind === "pen" && d.points.length >= 2) {
        pushPolyline(d.points, k, false);
      } else if (d.kind === "angle") {
        pushPolyline(d.points, k, false);
        pushMarker(d.points[1], k);
      } else if (d.kind === "note") {
        pushMarker(d.point, k);
      } else if (d.kind === "arrow") {
        pushPolyline(d.points, k, false);
        pushMarker(d.points[1], k);
      } else if (d.kind === "cobb" || d.kind === "ctr") {
        pushPolyline([d.points[0], d.points[1]], k, false);
        pushPolyline([d.points[2], d.points[3]], k, false);
      } else if (d.kind === "probe") {
        pushMarker(d.point, k);
      } else if (d.kind === "bidirectional") {
        pushPolyline(d.longAxis, k, false);
        pushPolyline(d.shortAxis, k, false);
      } else if (d.kind === "polygon" || d.kind === "freehand_roi") {
        if (d.points.length >= 3) pushPolyline(d.points, k, true);
      } else if (d.kind === "polyline") {
        if (d.points.length >= 2) pushPolyline(d.points, k, false);
      } else if (d.kind === "stamp") {
        pushMarker(d.point, k);
      } else if (d.kind === "ref_line") {
        pushPolyline(d.points, k, false);
      } else if (d.kind === "circle3") {
        const segs = 28;
        const ring: [number, number][] = [];
        for (let s = 0; s < segs; s++) {
          const theta = (s / segs) * Math.PI * 2;
          ring.push([
            d.center[0] + Math.cos(theta) * d.radiusPx,
            d.center[1] + Math.sin(theta) * d.radiusPx,
          ]);
        }
        pushPolyline(ring, k, true);
        pushMarker(d.center, k);
      } else if (d.kind === "magic_wand") {
        if (d.points.length >= 3) pushPolyline(d.points, k, true);
        pushMarker(d.seed, k);
      } else if (d.kind === "ellipse") {
        const [x0, y0, x1, y1] = d.bounds;
        const cx = (x0 + x1) / 2;
        const cy = (y0 + y1) / 2;
        const rx = Math.max(1, (x1 - x0) / 2);
        const ry = Math.max(1, (y1 - y0) / 2);
        const segs = 28;
        const ring: [number, number][] = [];
        for (let s = 0; s < segs; s++) {
          const theta = (s / segs) * Math.PI * 2;
          ring.push([cx + Math.cos(theta) * rx, cy + Math.sin(theta) * ry]);
        }
        pushPolyline(ring, k, true);
      }
    }
  }

  const pointCount = pointList.length / 3;
  const pointVerts = new Uint32Array(pointCount * 2);
  for (let i = 0; i < pointCount; i++) {
    pointVerts[i * 2] = 1;
    pointVerts[i * 2 + 1] = i;
  }

  return {
    pointCoords: new Float32Array(pointList),
    pointVerts,
    lineCoords: new Float32Array(linePoints),
    lineCells: new Uint32Array(lineCells),
    overlayCount,
  };
}
