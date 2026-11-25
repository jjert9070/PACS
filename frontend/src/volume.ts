import type { VtkImagePayload } from "./types";

// Decode B's little-endian, x-fastest scalars without reordering LPS geometry.
export function decodeVolume(data: VtkImagePayload): Float32Array | Int16Array {
  if (
    !data.dimensions?.every((n) => Number.isInteger(n) && n > 0) ||
    data.dimensions.length !== 3
  )
    throw new Error("볼륨 크기가 올바르지 않습니다.");
  const count = data.dimensions.reduce((a, b) => a * b, 1);
  if (count > 100_000_000 || count !== data.scalars_length)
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
    !stride ||
    typeof data.scalars_b64 !== "string" ||
    data.scalars_b64.length > Math.ceil((count * stride) / 3) * 4
  )
    throw new Error("지원하지 않는 스칼라 규격입니다.");
  const raw = atob(data.scalars_b64);
  if (raw.length !== count * stride)
    throw new Error("볼륨 바이트 수가 다릅니다.");
  const bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0)),
    view = new DataView(bytes.buffer);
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

export type VolumePreset = "default" | "ct_bone" | "ct_soft";

export function volumePresetTransfer(
  preset: VolumePreset,
  range: [number, number],
): {
  colorPoints: [number, number, number, number][];
  opacityPoints: [number, number][];
  shade: boolean;
} {
  const [lo, hi] = range;
  const span = Math.max(1, hi - lo);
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
        [hi, 1, 1, 1],
      ],
      opacityPoints: [
        [lo, 0],
        [t0, 0],
        [t1, 0.28],
        [t2, 0.72],
        [hi, 0.92],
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
        [hi, 1, 1, 1],
      ],
      opacityPoints: [
        [lo, 0],
        [t0, 0.04],
        [t1, 0.32],
        [t2, 0.58],
        [hi, 0.78],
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

export function crosshairRatios(
  bounds: [number, number][],
  indices: number[],
): [number, number, number] {
  return [0, 1, 2].map((axis) => {
    const [lo, hi] = bounds[axis] ?? [0, 1];
    const span = hi - lo;
    if (!Number.isFinite(span) || span <= 0) return 0.5;
    const raw = (indices[axis] - lo) / span;
    return Math.max(0.02, Math.min(0.98, raw));
  }) as [number, number, number];
}
