import { describe, expect, it } from "vitest";
import {
  MPR_VIEWS,
  mprCross,
  mprScreenOffset,
  mprViewUp,
  cutVolumeScalars,
  decodeVolume,
  obliqueNormalFromDegrees,
  projectFrameOverlaysTo3D,
  robustWindow,
  volumePresetTransfer,
  verifiedVolumeGeometry,
  volumeContainsPoint,
  volumeEntryPoint,
  volumeSourceFrame,
  volumeAxisSpacing,
  vtkIndexToWorld,
} from "../features/viewer-3d/volume";
import { computeAngleDegrees, newFrame } from "../entities/report";
import { readVolumeResponse } from "../features/viewer-3d/volumeStream";
import type { SourceRef, VtkBundle, VtkImagePayload } from "../entities";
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

it("publishes previews before binary voxels and rejects an interrupted stream", async () => {
  const data = payload();
  const preview = ["sagittal", "coronal", "axial"].map((plane) => ({ plane }));
  const metadata = new TextEncoder().encode(JSON.stringify({
    bundle: { series_uid: "series", vtk_image_data: { ...data, scalars_b64: null } }, preview,
  }));
  const header = new Uint8Array(4 + metadata.length);
  new DataView(header.buffer).setUint32(0, metadata.length, true);
  header.set(metadata, 4);
  let writer!: ReadableStreamDefaultController<Uint8Array>;
  const response = new Response(new ReadableStream({ start: (controller) => { writer = controller; } }),
    { headers: { "Content-Type": "application/octet-stream" } });
  let review!: () => void;
  const ready = new Promise<void>((resolve) => { review = resolve; });
  const result = readVolumeResponse(response, "series", (parts) => {
    expect(parts.map(({ plane }) => plane)).toEqual(["sagittal", "coronal", "axial"]);
    review();
  }, () => {});
  writer.enqueue(header.slice(0, 2));
  writer.enqueue(header.slice(2));
  await ready;
  writer.enqueue(Uint8Array.from(atob(data.scalars_b64!), (c) => c.charCodeAt(0)));
  writer.close();
  expect([...(await result).scalars]).toEqual(values);
  await expect(readVolumeResponse(new Response(header, {
    headers: { "Content-Type": "application/octet-stream" },
  }), "series", () => {}, () => {})).rejects.toThrow("도중에 끊겼습니다");
});

it("round trips a view centre to the correct native frame even when frame order is reversed", () => {
  const bundle: VtkBundle = {
    series_uid: "series",
    slice_count: 2,
    source_frames: [["sop", 1], ["sop", 0]],
    vtk_surface_points: null,
    vtk_image_data: {
      ...payload(),
      direction: [0, 1, 0, 0, 0, 1, 1, 0, 0],
    },
  };
  const point = volumeEntryPoint(bundle, "sop", 0, [1, 0]);
  expect(point).toEqual([-7.5, -19.2, 10]);
  expect(volumeSourceFrame(bundle, point!)).toEqual({ frame: ["sop", 0], pixel: [1, 0] });
  expect(volumeEntryPoint(bundle, "unrelated", 0, [1, 0])).toBeNull();
  expect(volumeAxisSpacing(bundle.vtk_image_data, 0)).toBe(2.5);
  bundle.source_pixel_step = [2.5, 2];
  const reducedPoint = volumeEntryPoint(bundle, "sop", 0, [2, 0]);
  expect(reducedPoint![1]).toBeCloseTo(-19.36);
  expect(volumeSourceFrame(bundle, reducedPoint!)).toEqual({ frame: ["sop", 0], pixel: [2, 0] });
});

it("rejects a reduced stream or oversized GPU texture when original resolution was requested", async () => {
  function headerOnly(sourcePixelStep?: [number, number]) {
    const metadata = new TextEncoder().encode(JSON.stringify({
      bundle: { series_uid: "series", vtk_image_data: payload(), source_pixel_step: sourcePixelStep },
    }));
    const header = new Uint8Array(4 + metadata.length);
    new DataView(header.buffer).setUint32(0, metadata.length, true);
    header.set(metadata, 4);
    return new Response(header, { headers: { "Content-Type": "application/octet-stream" } });
  }
  const ignore = () => {};
  await expect(readVolumeResponse(headerOnly([2, 2]), "series", ignore, ignore, 2048))
    .rejects.toThrow("축소 해상도");
  await expect(readVolumeResponse(headerOnly(), "series", ignore, ignore, 1))
    .rejects.toThrow("3D 텍스처 한도");
});

it("cuts the voxel displayed inside a rotated lasso and preserves the MPR source", () => {
  const rotated = {
    ...payload(),
    origin: [10, 20, 30],
    spacing: [1, 1, 1],
    direction: [0, 1, 0, -1, 0, 0, 0, 0, 1],
  } satisfies VtkImagePayload;
  const source = Float32Array.from(values);
  const result = cutVolumeScalars(
    rotated, source, null,
    [[9.5, 20.5], [10.5, 20.5], [10.5, 21.5], [9.5, 21.5]],
    true, ([x, y]) => [x, y],
  );
  expect(result && [...result]).toEqual([-1024, -1024, 0, 1, 256, -1024, 2048, 7]);
  expect([...source]).toEqual(values);
});
it("rejects truncated, nonfinite, incompatible geometry and overlarge payloads before allocation", () => {
  const source = payload();
  for (const patch of [
    { scalars_length: 7 },
    { scalars_b64: source.scalars_b64!.slice(4) },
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
});

it("clamps extreme CBCT metal-artifact upper range so CT-Bone renders jaw anatomy instead of only metal specks", () => {
  const cbctBone = volumePresetTransfer("ct_bone", [-1000, 18000]);
  // t0 must remain in physiological bone threshold (< 1000 HU), not pushed to +3750 HU.
  expect(cbctBone.opacityPoints[1][0]).toBeLessThan(1000);
  expect(cbctBone.opacityPoints[cbctBone.opacityPoints.length - 1][0]).toBe(3500);
});

it("projects 2D (x, y, frame) annotations and drawings to exact 3D LPS world coordinates", () => {
  const p = payload();
  expect(vtkIndexToWorld(p, 1, 1, 1)).toEqual([-9.2, -19.5, 12.5]);
  const ref: SourceRef = {
    schema: "pacs_source_ref_v1",
    owner_uid: "u",
    project_id: "p",
    patient_issuer: "H",
    patient_id: "P1",
    study_id: "S1",
    series_id: "SER1",
    object_id: "SOP1",
    source_id: "h",
    file_format: "DICOM",
    frame_index: 1,
    width: 2,
    height: 2,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const f = newFrame(ref);
  f.drawings = [
    { id: "d1", kind: "note", point: [1, 1], text: "병변", color: "#fde047" },
    {
      id: "d2",
      kind: "angle",
      points: [
        [1, 0],
        [0, 0],
        [0, 1],
      ],
      degrees: computeAngleDegrees([1, 0], [0, 0], [0, 1]),
      color: "#34d399",
      label: "각도 90°",
    },
  ];
  expect(f.drawings[1].kind === "angle" && f.drawings[1].degrees).toBe(90);
  const projected = projectFrameOverlaysTo3D(p, { 1: f });
  expect(projected.overlayCount).toBe(2);
  expect(projected.pointCoords.length).toBe(6);
  expect(projected.pointCoords[0]).toBeCloseTo(-9.2, 5);
  expect(projected.pointCoords[1]).toBeCloseTo(-19.5, 5);
  expect(projected.pointCoords[2]).toBeCloseTo(12.5, 5);
  expect(projected.lineCoords.length).toBe(9);
  f.hiddenObjectIds = ["d1"];
  const visible = projectFrameOverlaysTo3D(p, { 1: f });
  expect(visible.overlayCount).toBe(1);
  expect(visible.lineCoords.length).toBe(9);
  expect(f.drawings).toHaveLength(2);
  f.hiddenObjectIds = ["d1", "d2"];
  expect(projectFrameOverlaysTo3D(p, { 1: f }).overlayCount).toBe(0);
});

import { computeCobbDegrees, computeCtrRatio } from "../entities/report";
import { hangingProtocolFor } from "../features/viewer-2d/clinicalTools";

it("computes Cobb angle, cardiothoracic ratio (CTR), and Hanging Protocol rules", () => {
  expect(computeCobbDegrees([0, 0], [10, 0], [0, 0], [0, 10])).toBe(90);
  expect(computeCobbDegrees([0, 0], [10, 0], [0, 5], [10, 5])).toBe(0);
  const ctr = computeCtrRatio([100, 200], [220, 200], [50, 200], [300, 200]);
  expect(ctr.heartPx).toBe(120);
  expect(ctr.thoraxPx).toBe(250);
  expect(ctr.ratio).toBe(0.48);
  const hpCt = hangingProtocolFor("CT", true);
  expect(hpCt.layout).toBe("1x2");
  expect(hpCt.presetIndex).toBe(0);
  const hpCr = hangingProtocolFor("CR", false);
  expect(hpCr.layout).toBe("1x1");
  expect(hpCr.presetIndex).toBe(1);
});

import { safeRandomHex32, sha256PureJsHex } from "../shared/lib/cryptoCompat";

it("computes exact FIPS 180-4 SHA-256 and 32-hex IDs without crypto.subtle", () => {
  const enc = new TextEncoder();
  expect(sha256PureJsHex(enc.encode("").buffer)).toBe(
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  );
  expect(sha256PureJsHex(enc.encode("abc").buffer)).toBe(
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
  expect(safeRandomHex32()).toMatch(/^[0-9a-f]{32}$/);
});

it("keeps the MPR edge letters on the side the camera really shows", () => {
  const letter = (v: number[]) =>
    ["R", "A", "I", "L", "P", "S"][v.findIndex((n) => n !== 0) + (v.some((n) => n > 0) ? 3 : 0)];
  for (const { from, up, edges } of MPR_VIEWS) {
    const d = from.map((n) => -n);
    const right = [
      d[1] * up[2] - d[2] * up[1],
      d[2] * up[0] - d[0] * up[2],
      d[0] * up[1] - d[1] * up[0],
    ];
    const opposite = (v: readonly number[]) => v.map((n) => -n);
    expect([letter([...up]), letter(opposite(up)), letter(opposite(right)), letter(right)]).toEqual(edges);
  }
});

const mprCamera = (pane: number, degrees = 0) => ({
  focalPoint: [10, 20, 30] as const,
  direction: MPR_VIEWS[pane].from.map((n) => -n) as unknown as readonly [number, number, number],
  viewUp: mprViewUp(pane, degrees),
  parallelScale: 50,
});
const pane400 = { width: 600, height: 400 }; // 4 px per mm

it("puts the MPR crosshair on the point the camera shows", () => {
  const point = [15, 22, 37] as const; // 5 mm left, 2 mm back and 7 mm up of the centre
  expect(mprCross(0, mprCamera(0), pane400, point)).toEqual({ x: 308, y: 172, vertical: 0, horizontal: 0 });
  expect(mprCross(1, mprCamera(1), pane400, point)).toEqual({ x: 320, y: 172, vertical: 0, horizontal: 0 });
  expect(mprCross(2, mprCamera(2), pane400, point)).toEqual({ x: 320, y: 208, vertical: 0, horizontal: 0 });
  const zoomed = mprCross(1, { ...mprCamera(1), parallelScale: 25 }, pane400, point);
  expect([zoomed?.x, zoomed?.y]).toEqual([340, 144]);
  const panned = mprCross(1, { ...mprCamera(1), focalPoint: [15, 0, 37] }, pane400, point);
  expect([panned?.x, panned?.y]).toEqual([300, 200]);
  expect(mprCross(1, mprCamera(1), { width: 0, height: 0 }, point)).toBeNull();
});

it.each([0, 1, 2])("turns image and crosshair the same way in pane %i", (pane) => {
  for (const degrees of [-45, -30, 15, 45]) {
    const camera = mprCamera(pane, degrees);
    const rest = mprCross(pane, mprCamera(pane), pane400, [15, 22, 37])!;
    const turned = mprCross(pane, camera, pane400, [15, 22, 37])!;
    expect(turned.vertical).toBeCloseTo(degrees, 6);
    expect(turned.horizontal).toBeCloseTo(degrees, 6);
    const clockwise =
      Math.atan2(turned.y - 200, turned.x - 300) - Math.atan2(rest.y - 200, rest.x - 300);
    expect(Math.cos(clockwise - (degrees * Math.PI) / 180)).toBeCloseTo(1, 9);
  }
});

it.each([0, 1, 2])("resolves a rotated, panned and zoomed MPR click back to the same LPS point in pane %i", (pane) => {
  const point = [15, 22, 37] as const;
  const camera = { ...mprCamera(pane, 31), focalPoint: [21, -8, 29] as const, parallelScale: 23 };
  const shown = mprCross(pane, camera, pane400, point)!;
  const offset = mprScreenOffset(camera, pane400, shown.x - 300, shown.y - 200)!;
  point.forEach((expected, axis) => {
    if (axis !== pane) expect(camera.focalPoint[axis] + offset[axis]).toBeCloseTo(expected);
  });
  expect(offset[pane]).toBeCloseTo(0);
});

it("requires verified geometry for 3D links and checks oblique volume limits in voxel space", () => {
  const diagonal = Math.SQRT1_2;
  const data = {
    ...payload(),
    direction: [diagonal, diagonal, 0, -diagonal, diagonal, 0, 0, 0, 1],
  };
  expect(verifiedVolumeGeometry(data)).toBe(false);
  expect(verifiedVolumeGeometry({ ...data, derivation: { z_spacing_verified: true } })).toBe(true);
  expect(verifiedVolumeGeometry({ ...data, dimensions: [2, 2, 1], derivation: { z_spacing_verified: true } })).toBe(false);
  expect(volumeContainsPoint(data, vtkIndexToWorld(data, 1, 1, 1))).toBe(true);
  expect(volumeContainsPoint(data, vtkIndexToWorld(data, 1.6, 1.6, 1))).toBe(false);
  expect(volumeContainsPoint(data, [NaN, 0, 0])).toBe(false);
});

describe("robustWindow", () => {
  it("keeps anatomy visible when a few metal voxels stretch the data range", () => {
    const values = new Float32Array(100_000).fill(-2000);
    for (let i = 0; i < 20_000; i++) values[i] = (i % 2000) + 10;
    for (let i = 20_000; i < 20_050; i++) values[i] = 30516;
    const { center, width } = robustWindow(values, [-2000, 30516]);
    expect(center - width / 2).toBe(-2000);
    expect(center + width / 2).toBeLessThan(2100);
    expect(center + width / 2).toBeGreaterThan(1900);
  });

  it("falls back to the full range for a flat volume", () => {
    expect(robustWindow(new Float32Array(10).fill(5), [5, 5])).toEqual({ center: 5, width: 1 });
  });
});
