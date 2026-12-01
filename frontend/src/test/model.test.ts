import { describe, expect, it } from "vitest";
import {
  acceptReport,
  defaultView,
  DraftStore,
  frameDirty,
  geometryFor,
  makeRef,
  newFrame,
  newReport,
  refKey,
  reportDirty,
  reportRequest,
  samePatient,
  splitNote,
} from "../entities/report";
import type { DicomSource, ReportSnapshot, SourceRef } from "../entities";
const source = {
  hash: "a".repeat(64),
  columns: 17,
  rows: 11,
  frameCount: 4,
  study: { issuer: "HOSP-A", patient_id: "same-id", study_id: "study1" },
  series: { series_id: "series1" },
  instance: { sop_uid: "sop1" },
} as DicomSource;
const ref = makeRef(source, "owner", "project", 0);
describe("original identity and coordinates", () => {
  it("keeps zero-based frames and rejects missing or out of range frames", () => {
    expect(ref.frame_index).toBe(0);
    expect(makeRef(source, "owner", "project", 3).frame_index).toBe(3);
    for (const n of [-1, 4, NaN, 1.5])
      expect(() => makeRef(source, "owner", "project", n)).toThrow();
  });
  it.each(["owner_uid", "project_id", "patient_issuer", "patient_id"])(
    "rejects comparison across %s",
    (field) => {
      expect(samePatient(ref, { ...ref, [field]: "other" })).toBe(false);
    },
  );
  it("accepts different studies only with the same full patient identity", () => {
    expect(samePatient(ref, { ...ref, study_id: "study2" })).toBe(true);
  });
  it("represents the final pixel in a one-pixel rectangle with exclusive bounds", () => {
    const one = { ...ref, width: 1, height: 1 };
    expect(geometryFor("rectangle", [0, 0], [0, 0], one)).toEqual({
      kind: "rectangle",
      bounds: [0, 0, 1, 1],
    });
    expect(geometryFor("rectangle", [16, 10], [15, 9], ref)).toEqual({
      kind: "rectangle",
      bounds: [15, 9, 17, 11],
    });
  });
  it.each([
    [-1, 0],
    [17, 0],
    [0, 11],
    [0.5, 1],
  ])("rejects outside and noninteger coordinates %s", (...point) => {
    expect(() =>
      geometryFor("line", [0, 0], point as [number, number], ref),
    ).toThrow();
  });
});
describe("immutable report saves and draft scopes", () => {
  it("freezes a failed request, preserving later typing after success", () => {
    const frame = newFrame(ref);
    frame.report.findings = "first";
    const request = reportRequest(frame);
    frame.report.findings = "later";
    expect(request.draft.note).toContain("first");
    expect(request.draft.note).not.toContain("later");
    const snapshot = {
      ...request.draft,
      revision: 1,
      version_token: "v1",
      saved_at: "now",
    } satisfies ReportSnapshot;
    const result = acceptReport(
      { ...frame.report, pending: request },
      {
        status: "saved",
        code: "ok",
        snapshot,
        current_version: "v1",
        operation_id: request.operation_id,
      },
      request,
    );
    expect(result.findings).toBe("later");
    expect(result.pending).toBeNull();
    expect(reportDirty(result)).toBe(true);
    expect(result.saved?.note).toContain("first");
  });
  it("cleans an unchanged draft on reused success and rejects a mismatched operation", () => {
    const frame = newFrame(ref),
      request = reportRequest(frame),
      snapshot = {
        ...request.draft,
        revision: 1,
        version_token: "v1",
        saved_at: "now",
      };
    const result = {
      status: "reused" as const,
      code: "ok",
      snapshot,
      current_version: "v1",
      operation_id: request.operation_id,
    };
    expect(reportDirty(acceptReport(frame.report, result, request))).toBe(
      false,
    );
    expect(() =>
      acceptReport(frame.report, { ...result, operation_id: "wrong" }, request),
    ).toThrow();
  });
  it("keeps the draft on conflict, failure and rejection", () => {
    for (const status of ["conflict", "failed", "rejected"] as const) {
      const report = newReport();
      report.findings = "keep";
      expect(
        acceptReport(
          report,
          {
            status,
            code: "x",
            snapshot: null,
            current_version: null,
            operation_id: "x",
          },
          reportRequest({ ...newFrame(ref), report }),
        ),
      ).toBe(report);
    }
  });
  it("separates view reset from annotation and report changes", () => {
    const frame = newFrame(ref);
    frame.report.findings = "unsaved";
    frame.view = { ...defaultView(), zoom: 2, turns: 3, flipH: true };
    frame.view = defaultView();
    expect(frameDirty(frame)).toBe(true);
    expect(frame.report.findings).toBe("unsaved");
  });
  it("roundtrips note fields and enforces the actual server size", () => {
    expect(splitNote("소견\nabc\n\n결론\nxyz")).toEqual(["abc", "xyz"]);
    const frame = newFrame(ref);
    frame.report.findings = "x".repeat(8000);
    expect(() => reportRequest(frame)).toThrow();
  });
  it("isolates every owner/project/study/source/frame and clears only explicit logout owner", () => {
    const store = new DraftStore();
    const report = newReport();
    report.findings = "private";
    store.save(ref, report);
    for (const field of [
      "owner_uid",
      "project_id",
      "patient_issuer",
      "patient_id",
      "study_id",
      "series_id",
      "object_id",
      "source_id",
      "frame_index",
    ] as const) {
      const other = {
        ...ref,
        [field]: field === "frame_index" ? 1 : "other",
      } as SourceRef;
      expect(store.load(other)).toBeNull();
    }
    const other = { ...ref, owner_uid: "other" };
    store.save(other, report);
    store.clearOwner("project", "owner");
    expect(store.load(ref)).toBeNull();
    expect(store.load(other)?.findings).toBe("private");
  });
  it("does not restore a corrupt or differently scoped pending request", () => {
    const store = new DraftStore();
    localStorage.setItem(store.key(ref), "{broken");
    expect(store.load(ref)).toBeNull();
    const report = newReport();
    report.pending = reportRequest(newFrame({ ...ref, patient_id: "other" }));
    store.save(ref, report);
    expect(store.load(ref)).toBeNull();
  });
  it("restores only this frame's hidden IDs without removing annotations or drawings", () => {
    const store = new DraftStore();
    const frame = newFrame(ref);
    frame.drawings = [
      { id: "n1", kind: "note", point: [1, 1], text: "QA", color: "#fff" },
    ];
    frame.hiddenObjectIds = ["n1", "foreign"];
    store.save(ref, frame.report, frame.annotations, frame.baseline, frame);
    const restored = store.restoreFrame(newFrame(ref));
    expect(restored.hiddenObjectIds).toEqual(["n1"]);
    expect(restored.drawings).toEqual(frame.drawings);
    expect(restored.annotations).toEqual(frame.annotations);
    expect(frameDirty(frame)).toBe(false);
  });
});
