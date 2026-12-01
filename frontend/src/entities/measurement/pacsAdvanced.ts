import type { ColorLut, DrawingOverlay, Point, RoiPixelStats } from "./types";

export const COLOR_LUT_PRESETS: {
  id: ColorLut;
  label: string;
  r: string;
  g: string;
  b: string;
}[] = [
  { id: "grayscale", label: "Grayscale (기본)", r: "0 1", g: "0 1", b: "0 1" },
  {
    id: "pet",
    label: "PET (핵의학)",
    r: "0 0 0.15 0.65 0.95 1 1",
    g: "0 0 0.05 0.15 0.55 0.9 1",
    b: "0 0.45 0.8 0.55 0.1 0.15 1",
  },
  {
    id: "hot_iron",
    label: "Hot Iron",
    r: "0 0.35 0.78 1 1 1",
    g: "0 0 0.18 0.55 0.85 1",
    b: "0 0 0 0.05 0.35 1",
  },
  {
    id: "rainbow",
    label: "Rainbow",
    r: "0 0 0 0.5 1 1",
    g: "0 0.4 1 1 0.5 0",
    b: "0.5 1 0.5 0 0 0",
  },
  {
    id: "bone",
    label: "Bone",
    r: "0 0.22 0.46 0.74 0.9 1",
    g: "0 0.24 0.5 0.78 0.92 1",
    b: "0 0.31 0.58 0.82 0.94 1",
  },
  {
    id: "viridis",
    label: "Viridis",
    r: "0.26 0.23 0.13 0.21 0.56 0.99",
    g: "0.01 0.32 0.56 0.72 0.84 0.91",
    b: "0.33 0.55 0.55 0.47 0.27 0.14",
  },
];

export const SPINE_SEQUENCE = [
  "C1",
  "C2",
  "C3",
  "C4",
  "C5",
  "C6",
  "C7",
  "T1",
  "T2",
  "T3",
  "T4",
  "T5",
  "T6",
  "T7",
  "T8",
  "T9",
  "T10",
  "T11",
  "T12",
  "L1",
  "L2",
  "L3",
  "L4",
  "L5",
  "S1",
] as const;

export function nextStampLabel(
  drawings: DrawingOverlay[],
  sequenceKind: "spine" | "lesion",
): string {
  const existing = drawings.filter(
    (d): d is Extract<DrawingOverlay, { kind: "stamp" }> =>
      d.kind === "stamp" && d.sequenceKind === sequenceKind,
  );
  if (sequenceKind === "spine") {
    const used = new Set(existing.map((d) => d.text));
    const next = SPINE_SEQUENCE.find((code) => !used.has(code));
    return next || `S${existing.length + 1}`;
  }
  return `#${existing.length + 1}`;
}

export function computeCursorAnchoredZoom(
  currentZoom: number,
  currentPan: Point,
  factor: number,
  cursorOffsetX: number,
  cursorOffsetY: number,
): { zoom: number; pan: Point } {
  const nextZoom = Math.max(0.1, Math.min(12, currentZoom * factor));
  const actualRatio = nextZoom / currentZoom;
  const nextPanX =
    cursorOffsetX - (cursorOffsetX - currentPan[0]) * actualRatio;
  const nextPanY =
    cursorOffsetY - (cursorOffsetY - currentPan[1]) * actualRatio;
  return {
    zoom: Math.round(nextZoom * 1000) / 1000,
    pan: [Math.round(nextPanX * 10) / 10, Math.round(nextPanY * 10) / 10],
  };
}

export function computeBoxZoomView(
  a: Point,
  b: Point,
  imgW: number,
  imgH: number,
  viewW: number,
  viewH: number,
): { zoom: number; pan: Point } | null {
  const bw = Math.abs(b[0] - a[0]);
  const bh = Math.abs(b[1] - a[1]);
  if (bw < 6 || bh < 6 || imgW <= 0 || imgH <= 0 || viewW <= 0 || viewH <= 0) {
    return null;
  }
  const zoom = Math.max(
    0.2,
    Math.min(12, Math.min(imgW / bw, imgH / bh) * 0.92),
  );
  const fitScale = Math.min(viewW / imgW, viewH / imgH);
  const cx = (a[0] + b[0]) / 2;
  const cy = (a[1] + b[1]) / 2;
  const panX = -(cx - imgW / 2) * fitScale * zoom;
  const panY = -(cy - imgH / 2) * fitScale * zoom;
  return {
    zoom: Math.round(zoom * 1000) / 1000,
    pan: [Math.round(panX * 10) / 10, Math.round(panY * 10) / 10],
  };
}

export function computeAutoWindowLevel(
  scalars: ArrayLike<number>,
  width: number,
  height: number,
  bounds: [number, number, number, number],
): { center: number; width: number } | null {
  const minX = Math.max(0, Math.floor(bounds[0]));
  const maxX = Math.min(width - 1, Math.ceil(bounds[2]));
  const minY = Math.max(0, Math.floor(bounds[1]));
  const maxY = Math.min(height - 1, Math.ceil(bounds[3]));
  const values: number[] = [];
  const stepX = Math.max(1, Math.floor((maxX - minX) / 128));
  const stepY = Math.max(1, Math.floor((maxY - minY) / 128));
  for (let y = minY; y <= maxY; y += stepY) {
    const rowOff = y * width;
    for (let x = minX; x <= maxX; x += stepX) {
      const idx = rowOff + x;
      if (idx < 0 || idx >= scalars.length) continue;
      const v = Number(scalars[idx]);
      if (Number.isFinite(v)) values.push(v);
    }
  }
  if (values.length < 4) return null;
  values.sort((u, v) => u - v);
  const lo = values[Math.floor(values.length * 0.02)];
  const hi = values[Math.min(values.length - 1, Math.floor(values.length * 0.98))];
  const ww = Math.max(1, Math.round(hi - lo));
  const wc = Math.round((lo + hi) / 2);
  return { center: wc, width: ww };
}

export function computeCircumcircle(
  p1: Point,
  p2: Point,
  p3: Point,
  colSpacingMm?: number | null,
  rowSpacingMm?: number | null,
): { center: Point; radiusPx: number; radiusMm: number | null } | null {
  const [x1, y1] = p1;
  const [x2, y2] = p2;
  const [x3, y3] = p3;
  const d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2));
  if (Math.abs(d) < 1e-6) return null;
  const ux =
    ((x1 * x1 + y1 * y1) * (y2 - y3) +
      (x2 * x2 + y2 * y2) * (y3 - y1) +
      (x3 * x3 + y3 * y3) * (y1 - y2)) /
    d;
  const uy =
    ((x1 * x1 + y1 * y1) * (x3 - x2) +
      (x2 * x2 + y2 * y2) * (x1 - x3) +
      (x3 * x3 + y3 * y3) * (x2 - x1)) /
    d;
  const rPx = Math.hypot(x1 - ux, y1 - uy);
  if (!Number.isFinite(rPx) || rPx > 50000) return null;
  const avgMm =
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0
      ? (colSpacingMm + rowSpacingMm) / 2
      : null;
  return {
    center: [Math.round(ux * 10) / 10, Math.round(uy * 10) / 10],
    radiusPx: Math.round(rPx * 10) / 10,
    radiusMm: avgMm ? Math.round(rPx * avgMm * 10) / 10 : null,
  };
}

function convexHull(pts: Point[]): Point[] {
  if (pts.length <= 3) return pts;
  const sorted = [...pts].sort((a, b) =>
    a[0] === b[0] ? a[1] - b[1] : a[0] - b[0],
  );
  const cross = (o: Point, a: Point, b: Point) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower: Point[] = [];
  for (const p of sorted) {
    while (
      lower.length >= 2 &&
      cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0
    ) {
      lower.pop();
    }
    lower.push(p);
  }
  const upper: Point[] = [];
  for (let i = sorted.length - 1; i >= 0; i--) {
    const p = sorted[i];
    while (
      upper.length >= 2 &&
      cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0
    ) {
      upper.pop();
    }
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return [...lower, ...upper];
}

export function computeRegionGrowRoi(
  scalars: ArrayLike<number>,
  width: number,
  height: number,
  seed: Point,
  tolerance: number,
  colSpacingMm?: number | null,
  rowSpacingMm?: number | null,
  maxPixels = 25000,
): {
  points: Point[];
  areaPx: number;
  areaMm2: number | null;
  stats: RoiPixelStats;
} | null {
  const sx = Math.floor(seed[0]);
  const sy = Math.floor(seed[1]);
  if (sx < 0 || sx >= width || sy < 0 || sy >= height) return null;
  const seedIdx = sy * width + sx;
  const seedVal = Number(scalars[seedIdx]);
  if (!Number.isFinite(seedVal)) return null;

  const visited = new Uint8Array(width * height);
  const queue = new Int32Array(Math.min(width * height, maxPixels + 1024));
  let head = 0;
  let tail = 0;
  visited[seedIdx] = 1;
  queue[tail++] = seedIdx;

  let count = 0;
  let mean = 0;
  let m2 = 0;
  let min = Infinity;
  let max = -Infinity;
  const boundary: Point[] = [];

  while (head < tail && count < maxPixels) {
    const cur = queue[head++];
    const cx = cur % width;
    const cy = (cur - cx) / width;
    const v = Number(scalars[cur]);
    count++;
    const delta = v - mean;
    mean += delta / count;
    m2 += delta * (v - mean);
    if (v < min) min = v;
    if (v > max) max = v;

    let isEdge = false;
    const neighbors = [
      cx > 0 ? cur - 1 : -1,
      cx + 1 < width ? cur + 1 : -1,
      cy > 0 ? cur - width : -1,
      cy + 1 < height ? cur + width : -1,
    ];
    for (const nb of neighbors) {
      if (nb < 0) {
        isEdge = true;
        continue;
      }
      const nv = Number(scalars[nb]);
      if (!Number.isFinite(nv) || Math.abs(nv - seedVal) > tolerance) {
        isEdge = true;
        continue;
      }
      if (!visited[nb] && tail < queue.length) {
        visited[nb] = 1;
        queue[tail++] = nb;
      }
    }
    if (isEdge) boundary.push([cx, cy]);
  }
  if (count < 3) return null;
  const hull = convexHull(boundary.length >= 3 ? boundary : [[sx, sy], [sx + 1, sy], [sx, sy + 1]]);
  const areaMm2 =
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0
      ? Math.round(count * colSpacingMm * rowSpacingMm * 10) / 10
      : null;
  return {
    points: hull,
    areaPx: count,
    areaMm2,
    stats: {
      count,
      mean: Math.round(mean * 10) / 10,
      std: Math.round(Math.sqrt(m2 / count) * 10) / 10,
      min: Math.round(min * 10) / 10,
      max: Math.round(max * 10) / 10,
    },
  };
}

export function paintSegmentationBrush(
  mask: Uint8Array,
  width: number,
  height: number,
  center: Point,
  radius: number,
  erase: boolean,
  scalars?: ArrayLike<number> | null,
  thresholdRange?: [number, number] | null,
): number {
  const cx = Math.floor(center[0]);
  const cy = Math.floor(center[1]);
  const r = Math.max(1, Math.round(radius));
  const r2 = r * r;
  const minX = Math.max(0, cx - r);
  const maxX = Math.min(width - 1, cx + r);
  const minY = Math.max(0, cy - r);
  const maxY = Math.min(height - 1, cy + r);
  let changed = 0;
  for (let y = minY; y <= maxY; y++) {
    const dy = y - cy;
    const rowOff = y * width;
    for (let x = minX; x <= maxX; x++) {
      const dx = x - cx;
      if (dx * dx + dy * dy > r2) continue;
      const idx = rowOff + x;
      if (erase) {
        if (mask[idx] !== 0) {
          mask[idx] = 0;
          changed++;
        }
      } else {
        if (scalars && thresholdRange) {
          const v = Number(scalars[idx]);
          if (
            !Number.isFinite(v) ||
            v < thresholdRange[0] ||
            v > thresholdRange[1]
          ) {
            continue;
          }
        }
        if (mask[idx] !== 1) {
          mask[idx] = 1;
          changed++;
        }
      }
    }
  }
  return changed;
}

export function computeSegmentationMetrics(
  masksByFrame: Record<number, Uint8Array>,
  colSpacingMm: number | null,
  rowSpacingMm: number | null,
  sliceThicknessMm: number | null,
): {
  totalPixels: number;
  sliceCount: number;
  volumeMl: number | null;
  areaMm2ByFrame: Record<number, number | null>;
} {
  let totalPixels = 0;
  let sliceCount = 0;
  const areaMm2ByFrame: Record<number, number | null> = {};
  const pixelAreaMm2 =
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0
      ? colSpacingMm * rowSpacingMm
      : null;
  for (const [k, mask] of Object.entries(masksByFrame)) {
    let px = 0;
    for (let i = 0; i < mask.length; i++) if (mask[i]) px++;
    if (px > 0) {
      sliceCount++;
      totalPixels += px;
    }
    areaMm2ByFrame[Number(k)] = pixelAreaMm2
      ? Math.round(px * pixelAreaMm2 * 10) / 10
      : null;
  }
  const volumeMl =
    pixelAreaMm2 && sliceThicknessMm && sliceThicknessMm > 0
      ? Math.round(((totalPixels * pixelAreaMm2 * sliceThicknessMm) / 1000) * 100) /
        100
      : null;
  return { totalPixels, sliceCount, volumeMl, areaMm2ByFrame };
}

export type SlabMode = "single" | "mip" | "minip" | "aip";

export function computeThickSlabImage(
  source: ArrayLike<number>,
  dims: [number, number, number],
  axis: 0 | 1 | 2,
  centerIndex: number,
  slabThickness: number,
  mode: SlabMode,
): Float32Array {
  const [nx, ny, nz] = dims;
  const out = new Float32Array(nx * ny * nz);
  for (let i = 0; i < out.length; i++) out[i] = Number(source[i]);
  if (mode === "single" || slabThickness <= 1) return out;
  const half = Math.floor(slabThickness / 2);
  const strideZ = nx * ny;
  if (axis === 2) {
    const z0 = Math.max(0, centerIndex - half);
    const z1 = Math.min(nz - 1, centerIndex + half);
    const zTarget = Math.max(0, Math.min(nz - 1, centerIndex));
    const count = z1 - z0 + 1;
    for (let y = 0; y < ny; y++) {
      const rowOff = y * nx;
      for (let x = 0; x < nx; x++) {
        let acc = mode === "mip" ? -Infinity : mode === "minip" ? Infinity : 0;
        for (let z = z0; z <= z1; z++) {
          const v = Number(source[z * strideZ + rowOff + x]);
          if (mode === "mip") {
            if (v > acc) acc = v;
          } else if (mode === "minip") {
            if (v < acc) acc = v;
          } else {
            acc += v;
          }
        }
        out[zTarget * strideZ + rowOff + x] = mode === "aip" ? acc / count : acc;
      }
    }
  } else if (axis === 1) {
    const y0 = Math.max(0, centerIndex - half);
    const y1 = Math.min(ny - 1, centerIndex + half);
    const yTarget = Math.max(0, Math.min(ny - 1, centerIndex));
    const count = y1 - y0 + 1;
    for (let z = 0; z < nz; z++) {
      const zOff = z * strideZ;
      for (let x = 0; x < nx; x++) {
        let acc = mode === "mip" ? -Infinity : mode === "minip" ? Infinity : 0;
        for (let y = y0; y <= y1; y++) {
          const v = Number(source[zOff + y * nx + x]);
          if (mode === "mip") {
            if (v > acc) acc = v;
          } else if (mode === "minip") {
            if (v < acc) acc = v;
          } else {
            acc += v;
          }
        }
        out[zOff + yTarget * nx + x] = mode === "aip" ? acc / count : acc;
      }
    }
  } else {
    const x0 = Math.max(0, centerIndex - half);
    const x1 = Math.min(nx - 1, centerIndex + half);
    const xTarget = Math.max(0, Math.min(nx - 1, centerIndex));
    const count = x1 - x0 + 1;
    for (let z = 0; z < nz; z++) {
      const zOff = z * strideZ;
      for (let y = 0; y < ny; y++) {
        const rowOff = zOff + y * nx;
        let acc = mode === "mip" ? -Infinity : mode === "minip" ? Infinity : 0;
        for (let x = x0; x <= x1; x++) {
          const v = Number(source[rowOff + x]);
          if (mode === "mip") {
            if (v > acc) acc = v;
          } else if (mode === "minip") {
            if (v < acc) acc = v;
          } else {
            acc += v;
          }
        }
        out[rowOff + xTarget] = mode === "aip" ? acc / count : acc;
      }
    }
  }
  return out;
}

export function pointInPolygon2D(pt: Point, poly: Point[]): boolean {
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
}
