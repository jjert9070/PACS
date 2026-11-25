import { expect, it } from "vitest";
import {
  crosshairRatios,
  decodeVolume,
  obliqueNormalFromDegrees,
  volumePresetTransfer,
} from "../volume";
import type { VtkImagePayload } from "../types";
const values = [-1024, -1, 0, 1, 256, 1000, 2048, 7];
function payload(): VtkImagePayload {
  const buffer = new ArrayBuffer(32),
    data = new DataView(buffer);
  values.forEach((value, i) => data.setFloat32(i * 4, value, true));
  return {
    dimensions: [2, 2, 2],
    spacing: [0.8, 0.5, 2.5],
    origin: [-10, -20, 10],
    direction: [1, 0, 0, 0, 1, 0, 0, 0, 1],
    data_range: [-1024, 2048],
    scalars_dtype: "float32",
    scalars_length: 8,
    scalars_b64: btoa(String.fromCharCode(...new Uint8Array(buffer))),
    derivation: { source: "B" },
  };
}
it("decodes little endian data without transposing the x-fastest B handoff", () => {
  expect([...decodeVolume(payload())]).toEqual(values);
});
it("rejects truncated, nonfinite, incompatible geometry and overlarge payloads before allocation", () => {
  const source = payload();
  for (const patch of [
    { scalars_length: 7 },
    { scalars_b64: source.scalars_b64.slice(4) },
    { spacing: [0, 0.5, 2.5] },
    { direction: [1, 0, 0, 1, 0, 0, 0, 0, 1] },
    { dimensions: [1024, 1024, 1024], scalars_length: 1024 ** 3 },
  ])
    expect(() =>
      decodeVolume({ ...source, ...patch } as VtkImagePayload),
    ).toThrow();
  const raw = new ArrayBuffer(32);
  new DataView(raw).setFloat32(0, NaN, true);
  expect(() =>
    decodeVolume({
      ...source,
      scalars_b64: btoa(String.fromCharCode(...new Uint8Array(raw))),
    }),
  ).toThrow();
});
it("builds shaded CT-Bone and CT-Soft transfer functions and unit oblique normals", () => {
  const bone = volumePresetTransfer("ct_bone", [-1000, 2000]);
  const soft = volumePresetTransfer("ct_soft", [-1000, 2000]);
  expect(bone.shade).toBe(true);
  expect(soft.shade).toBe(true);
  expect(bone.colorPoints.length).toBeGreaterThanOrEqual(4);
  const [nx, ny, nz] = obliqueNormalFromDegrees(30);
  expect(ny).toBe(0);
  expect(Math.hypot(nx, ny, nz)).toBeCloseTo(1, 6);
  const clamped = obliqueNormalFromDegrees(120);
  expect(clamped[0]).toBeCloseTo(Math.sin((85 * Math.PI) / 180), 6);
  const ratios = crosshairRatios(
    [
      [-10, 10],
      [0, 20],
      [10, 30],
    ],
    [0, 10, 20],
  );
  expect(ratios).toEqual([0.5, 0.5, 0.5]);
});
