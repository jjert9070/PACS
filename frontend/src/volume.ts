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
