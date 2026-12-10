import { expect, it, vi } from "vitest";
import { navigateFrames, sameDicomSource } from "../features/viewer-2d/frameNavigation";
import { frameFor, makeRef, newFrame } from "../entities/report";
import type { DicomSource, Pane } from "../entities";

function pane(hash: string): Pane {
  const source = {
    hash: hash.repeat(64),
    columns: 17,
    rows: 11,
    frameCount: 4,
    study: { issuer: "QA", patient_id: "SYNTHETIC", study_id: "study" },
    series: { series_id: hash },
    instance: { sop_uid: hash },
  } as DicomSource;
  const first = newFrame(makeRef(source, "owner", "project", 0));
  first.view = {
    ...first.view,
    zoom: 1.82,
    pan: [17, -9],
    center: 100,
    width: 800,
  };
  return {
    id: hash,
    source,
    frame: 0,
    frames: { 0: first },
    selected: "old",
    error: null,
    viewRevision: 0,
    generation: 1,
  };
}
const restore = (p: Pane, n: number) => frameFor(p, n, "owner", "project");

it("keeps prior studies independent even if their input hash is identical", () => {
  const current = pane("a");
  const prior = pane("a");
  prior.source.study.study_id = "prior-study";
  expect(sameDicomSource(current.source, prior.source)).toBe(false);
  const result = navigateFrames([current, prior], 0, 2, true, restore);
  expect(result.map((p) => p?.frame)).toEqual([2, 0]);
});

it("keeps four different sources independent even when the pane link is enabled", () => {
  const panes = [pane("a"), pane("b"), pane("c"), pane("d")];
  for (const linked of [false, true]) {
    const result = navigateFrames(panes, 1, 1, linked, restore);
    expect(result.map((p) => p?.frame)).toEqual([0, 1, 0, 0]);
    expect(result[0]).toBe(panes[0]);
    expect(result[2]).toBe(panes[2]);
    expect(result[3]).toBe(panes[3]);
    expect(result[1]?.frames[1].view).toEqual(panes[1].frames[0].view);
    expect(result[1]?.frames[1].ref.source_id).toBe("b".repeat(64));
  }
});

it("links matching source frames and retains each stack view without mixing frame drafts", () => {
  const first = pane("a"),
    second = pane("a");
  const saved = restore(first, 1);
  saved.report.findings = "frame two report";
  saved.keyImage = true;
  first.frames[1] = saved;
  first.frames[0].report.findings = "frame one report";
  const result = navigateFrames([first, second], 0, 1, true, restore);
  expect(result.map((p) => p?.frame)).toEqual([1, 1]);
  expect(result[0]?.frames[1].report.findings).toBe("frame two report");
  expect(result[0]?.frames[1].keyImage).toBe(true);
  expect(result[0]?.frames[1].view).toEqual(first.frames[0].view);
  expect(result[0]?.selected).toBeNull();
  expect(first.frames[1].view.zoom).toBe(1);
  const back = navigateFrames(result, 0, 0, false, restore);
  expect(back[0]?.frames[0].report.findings).toBe("frame one report");
  expect(back[0]?.frames[0].view.zoom).toBe(1.82);
  expect(back[1]?.frame).toBe(1);
});

it("rejects invalid indexes without loading drafts or changing any pane", () => {
  const panes = [pane("a")],
    load = vi.fn(restore);
  for (const target of [-1, 4, NaN, 1.5])
    expect(navigateFrames(panes, 0, target, true, load)).toBe(panes);
  expect(load).not.toHaveBeenCalled();
});
