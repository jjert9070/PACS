import { describe, expect, it } from "vitest";
import {
  computeAutoWindowLevel,
  computeBoxZoomView,
  computeCircumcircle,
  computeCursorAnchoredZoom,
  computeRegionGrowRoi,
  computeSegmentationMetrics,
  computeThickSlabImage,
  nextStampLabel,
  paintSegmentationBrush,
} from "../entities/measurement";
import type { DrawingOverlay } from "../entities";

describe("pacsAdvanced clinical PACS algorithms (#1-#15)", () => {
  it("computes cursor-anchored zoom and box zoom", () => {
    const anchored = computeCursorAnchoredZoom(1, [0, 0], 2, 100, -50);
    expect(anchored.zoom).toBe(2);
    expect(anchored.pan).toEqual([-100, 50]);

    const box = computeBoxZoomView([100, 100], [200, 200], 512, 512, 512, 512);
    expect(box).not.toBeNull();
    expect(box!.zoom).toBeGreaterThan(4);
  });

  it("computes robust auto window/level from ROI pixels", () => {
    const scalars = new Int16Array(100 * 100);
    for (let y = 0; y < 100; y++) {
      for (let x = 0; x < 100; x++) {
        scalars[y * 100 + x] = x >= 20 && x <= 60 && y >= 20 && y <= 60 ? 100 + x : -1000;
      }
    }
    const wl = computeAutoWindowLevel(scalars, 100, 100, [20, 20, 60, 60]);
    expect(wl).not.toBeNull();
    expect(wl!.center).toBeGreaterThanOrEqual(120);
    expect(wl!.center).toBeLessThanOrEqual(160);
    expect(wl!.width).toBeGreaterThan(20);
  });

  it("generates sequential spine and lesion stamp labels", () => {
    const existing: DrawingOverlay[] = [
      {
        id: "s1",
        kind: "stamp",
        point: [10, 10],
        text: "C1",
        sequenceKind: "spine",
        color: "#f43f5e",
        label: "척추 C1",
      },
      {
        id: "l1",
        kind: "stamp",
        point: [20, 20],
        text: "#1",
        sequenceKind: "lesion",
        color: "#f43f5e",
        label: "병변 #1",
      },
    ];
    expect(nextStampLabel(existing, "spine")).toBe("C2");
    expect(nextStampLabel(existing, "lesion")).toBe("#2");
  });

  it("fits 3-point circumcircle accurately", () => {
    const fit = computeCircumcircle([10, 0], [0, 10], [-10, 0], 0.5, 0.5);
    expect(fit).not.toBeNull();
    expect(fit!.center).toEqual([0, 0]);
    expect(fit!.radiusPx).toBe(10);
    expect(fit!.radiusMm).toBe(5);
  });

  it("performs 4-connected HU region growing (magic wand)", () => {
    const scalars = new Int16Array(50 * 50).fill(0);
    for (let y = 15; y <= 25; y++) {
      for (let x = 15; x <= 25; x++) {
        scalars[y * 50 + x] = 300;
      }
    }
    const res = computeRegionGrowRoi(scalars, 50, 50, [20, 20], 30, 0.5, 0.5);
    expect(res).not.toBeNull();
    expect(res!.areaPx).toBe(121);
    expect(res!.stats.mean).toBe(300);
    expect(res!.areaMm2).toBe(30.3);
  });

  it("paints threshold-constrained segmentation brush and computes 3D volume in mL", () => {
    const mask = new Uint8Array(40 * 40);
    const scalars = new Int16Array(40 * 40).fill(0);
    for (let y = 10; y <= 20; y++) {
      for (let x = 10; x <= 20; x++) {
        scalars[y * 40 + x] = 500;
      }
    }
    const painted = paintSegmentationBrush(
      mask,
      40,
      40,
      [15, 15],
      4,
      false,
      scalars,
      [200, 1000],
    );
    expect(painted).toBeGreaterThan(20);
    const metrics = computeSegmentationMetrics({ 0: mask, 1: mask }, 1, 1, 2);
    expect(metrics.sliceCount).toBe(2);
    expect(metrics.volumeMl).toBeGreaterThan(0);
  });

  it("computes Thick-Slab MIP, MinIP, and AIP projections", () => {
    const dims: [number, number, number] = [2, 2, 3];
    const src = new Float32Array([
      10, 10, 10, 10,
      50, 50, 50, 50,
      90, 90, 90, 90,
    ]);
    const mip = computeThickSlabImage(src, dims, 2, 1, 3, "mip");
    const minip = computeThickSlabImage(src, dims, 2, 1, 3, "minip");
    const aip = computeThickSlabImage(src, dims, 2, 1, 3, "aip");
    expect(mip[4]).toBe(90);
    expect(minip[4]).toBe(10);
    expect(aip[4]).toBe(50);
  });
});
