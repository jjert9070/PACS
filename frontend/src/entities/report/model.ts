import type {
  Annotation,
  DrawingOverlay,
  FrameContext,
  Geometry,
  Point,
  RoiEvaluation,
  RoiPixelStats,
  View,
} from "../measurement/types";
import type { DicomSource, SaveRequest, SaveResult, SourceRef } from "../study/types";
import type {
  FrameDraft,
  Pane,
  ReportDraft,
  ReportSnapshot,
  ReportState,
  ReviewDraft,
  ReviewSnapshot,
} from "./types";

import { safeRandomHex32 } from "../../shared/lib/cryptoCompat";
export const id = () => safeRandomHex32();
export const defaultView = (): View => ({
  zoom: 1,
  pan: [0, 0],
  turns: 0,
  angle: 0,
  flipH: false,
  flipV: false,
  invert: false,
  center: null,
  width: null,
});
export function computeAngleDegrees(a: Point, vertex: Point, b: Point): number {
  const v1x = a[0] - vertex[0];
  const v1y = a[1] - vertex[1];
  const v2x = b[0] - vertex[0];
  const v2y = b[1] - vertex[1];
  const m1 = Math.hypot(v1x, v1y);
  const m2 = Math.hypot(v2x, v2y);
  if (m1 === 0 || m2 === 0) return 0;
  const cos = Math.max(-1, Math.min(1, (v1x * v2x + v1y * v2y) / (m1 * m2)));
  return Math.round(((Math.acos(cos) * 180) / Math.PI) * 10) / 10;
}
export function computeCobbDegrees(
  p1: Point,
  p2: Point,
  p3: Point,
  p4: Point,
): number {
  const v1x = p2[0] - p1[0];
  const v1y = p2[1] - p1[1];
  const v2x = p4[0] - p3[0];
  const v2y = p4[1] - p3[1];
  const m1 = Math.hypot(v1x, v1y);
  const m2 = Math.hypot(v2x, v2y);
  if (m1 === 0 || m2 === 0) return 0;
  const cos = Math.max(
    -1,
    Math.min(1, Math.abs(v1x * v2x + v1y * v2y) / (m1 * m2)),
  );
  return Math.round(((Math.acos(cos) * 180) / Math.PI) * 10) / 10;
}
export function computeCtrRatio(
  h1: Point,
  h2: Point,
  t1: Point,
  t2: Point,
): { heartPx: number; thoraxPx: number; ratio: number } {
  const heartPx =
    Math.round(Math.hypot(h2[0] - h1[0], h2[1] - h1[1]) * 10) / 10;
  const thoraxPx =
    Math.round(Math.hypot(t2[0] - t1[0], t2[1] - t1[1]) * 10) / 10;
  const ratio =
    thoraxPx > 0 ? Math.round((heartPx / thoraxPx) * 1000) / 1000 : 0;
  return { heartPx, thoraxPx, ratio };
}
export function computeSegmentLength(
  a: Point,
  b: Point,
  colSpacingMm?: number | null,
  rowSpacingMm?: number | null,
): { px: number; mm: number | null } {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const px = Math.round(Math.hypot(dx, dy) * 10) / 10;
  const mm =
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0
      ? Math.round(Math.hypot(dx * colSpacingMm, dy * rowSpacingMm) * 10) / 10
      : null;
  return { px, mm };
}
export function buildSmoothBezierPath(points: Point[]): string {
  if (points.length === 0) return "";
  if (points.length === 1) return `M ${points[0][0]},${points[0][1]}`;
  if (points.length === 2) {
    return `M ${points[0][0]},${points[0][1]} L ${points[1][0]},${points[1][1]}`;
  }
  let d = `M ${points[0][0]},${points[0][1]}`;
  const n = points.length;
  for (let i = 0; i < n - 1; i++) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(n - 1, i + 2)];
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${cp1x.toFixed(2)},${cp1y.toFixed(2)} ${cp2x.toFixed(2)},${cp2y.toFixed(2)} ${p2[0]},${p2[1]}`;
  }
  return d;
}

export function sampleBezierCurvePoints(
  points: Point[],
  segmentsPerSpan = 16,
): Point[] {
  if (points.length <= 2) return points;
  const sampled: Point[] = [points[0]];
  const n = points.length;
  const steps = Math.max(4, segmentsPerSpan);
  for (let i = 0; i < n - 1; i++) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(n - 1, i + 2)];
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    for (let s = 1; s <= steps; s++) {
      const t = s / steps;
      const u = 1 - t;
      const tt = t * t;
      const uu = u * u;
      const uuu = uu * u;
      const ttt = tt * t;
      const x =
        uuu * p1[0] + 3 * uu * t * cp1x + 3 * u * tt * cp2x + ttt * p2[0];
      const y =
        uuu * p1[1] + 3 * uu * t * cp1y + 3 * u * tt * cp2y + ttt * p2[1];
      sampled.push([x, y]);
    }
  }
  return sampled;
}

export function computePolylineLength(
  points: Point[],
  colSpacingMm?: number | null,
  rowSpacingMm?: number | null,
): { lengthPx: number; lengthMm: number | null } {
  const curvePts =
    points.length >= 3 ? sampleBezierCurvePoints(points, 16) : points;
  let pxSum = 0;
  let mmSum = 0;
  const hasMm = Boolean(
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0,
  );
  for (let i = 1; i < curvePts.length; i++) {
    const dx = curvePts[i][0] - curvePts[i - 1][0];
    const dy = curvePts[i][1] - curvePts[i - 1][1];
    pxSum += Math.hypot(dx, dy);
    if (hasMm) {
      mmSum += Math.hypot(dx * colSpacingMm!, dy * rowSpacingMm!);
    }
  }
  return {
    lengthPx: Math.round(pxSum * 10) / 10,
    lengthMm: hasMm ? Math.round(mmSum * 10) / 10 : null,
  };
}
export function computePolygonMetrics(
  points: Point[],
  colSpacingMm?: number | null,
  rowSpacingMm?: number | null,
): {
  areaPx: number;
  perimeterPx: number;
  areaMm2: number | null;
  perimeterMm: number | null;
} {
  if (points.length < 3) {
    return { areaPx: 0, perimeterPx: 0, areaMm2: null, perimeterMm: null };
  }
  const hasMm = Boolean(
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0,
  );
  let area2 = 0;
  let perimPx = 0;
  let perimMm = 0;
  for (let i = 0; i < points.length; i++) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    area2 += a[0] * b[1] - b[0] * a[1];
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    perimPx += Math.hypot(dx, dy);
    if (hasMm) {
      perimMm += Math.hypot(dx * colSpacingMm!, dy * rowSpacingMm!);
    }
  }
  const areaPxRaw = Math.abs(area2) / 2;
  return {
    areaPx: Math.round(areaPxRaw * 10) / 10,
    perimeterPx: Math.round(perimPx * 10) / 10,
    areaMm2: hasMm
      ? Math.round(areaPxRaw * colSpacingMm! * rowSpacingMm! * 10) / 10
      : null,
    perimeterMm: hasMm ? Math.round(perimMm * 10) / 10 : null,
  };
}
export function computeEllipseMetrics(
  bounds: [number, number, number, number],
  colSpacingMm?: number | null,
  rowSpacingMm?: number | null,
): {
  areaPx: number;
  perimeterPx: number;
  areaMm2: number | null;
  perimeterMm: number | null;
} {
  const rx = Math.max(0.5, (bounds[2] - bounds[0]) / 2);
  const ry = Math.max(0.5, (bounds[3] - bounds[1]) / 2);
  const ramanujan = (a: number, b: number) =>
    Math.PI * (3 * (a + b) - Math.sqrt(Math.max(0, (3 * a + b) * (a + 3 * b))));
  const areaPxRaw = Math.PI * rx * ry;
  const perimPxRaw = ramanujan(rx, ry);
  const hasMm = Boolean(
    colSpacingMm && rowSpacingMm && colSpacingMm > 0 && rowSpacingMm > 0,
  );
  const rxMm = hasMm ? rx * colSpacingMm! : 0;
  const ryMm = hasMm ? ry * rowSpacingMm! : 0;
  return {
    areaPx: Math.round(areaPxRaw * 10) / 10,
    perimeterPx: Math.round(perimPxRaw * 10) / 10,
    areaMm2: hasMm ? Math.round(Math.PI * rxMm * ryMm * 10) / 10 : null,
    perimeterMm: hasMm ? Math.round(ramanujan(rxMm, ryMm) * 10) / 10 : null,
  };
}
export function computePerpendicularShortAxis(
  p1: Point,
  p2: Point,
  halfRatio = 0.25,
): [Point, Point] {
  const mx = (p1[0] + p2[0]) / 2;
  const my = (p1[1] + p2[1]) / 2;
  const dx = p2[0] - p1[0];
  const dy = p2[1] - p1[1];
  const len = Math.hypot(dx, dy);
  if (len < 1e-6) {
    return [
      [mx, my - 4],
      [mx, my + 4],
    ];
  }
  const half = Math.max(4, len * halfRatio);
  const nx = -dy / len;
  const ny = dx / len;
  return [
    [Math.round(mx + nx * half), Math.round(my + ny * half)],
    [Math.round(mx - nx * half), Math.round(my - ny * half)],
  ];
}
export function computeRoiStatsFromScalars(
  scalars: ArrayLike<number>,
  width: number,
  height: number,
  bounds: [number, number, number, number],
  insideTest: (x: number, y: number) => boolean,
): RoiPixelStats | null {
  const minX = Math.max(0, Math.floor(bounds[0]));
  const maxX = Math.min(width - 1, Math.ceil(bounds[2]));
  const minY = Math.max(0, Math.floor(bounds[1]));
  const maxY = Math.min(height - 1, Math.ceil(bounds[3]));
  let count = 0;
  let mean = 0;
  let m2 = 0;
  let min = Infinity;
  let max = -Infinity;
  for (let y = minY; y <= maxY; y++) {
    const rowOff = y * width;
    for (let x = minX; x <= maxX; x++) {
      if (!insideTest(x, y)) continue;
      const idx = rowOff + x;
      if (idx < 0 || idx >= scalars.length) continue;
      const v = Number(scalars[idx]);
      if (!Number.isFinite(v)) continue;
      count++;
      const delta = v - mean;
      mean += delta / count;
      m2 += delta * (v - mean);
      if (v < min) min = v;
      if (v > max) max = v;
    }
  }
  if (count === 0) return null;
  const std = Math.sqrt(m2 / count);
  return {
    count,
    mean: Math.round(mean * 10) / 10,
    std: Math.round(std * 10) / 10,
    min: Math.round(min * 10) / 10,
    max: Math.round(max * 10) / 10,
  };
}
export function formatDrawingLabel(d: DrawingOverlay): string {
  if (d.kind === "arrow") {
    const parts = [d.meaning, d.text].filter(Boolean);
    return parts.length ? parts.join(" · ") : "화살표";
  }
  if (d.kind === "note") {
    const parts = [d.meaning, d.text].filter(Boolean);
    return parts.length ? parts.join(" · ") : "메모";
  }
  return d.label;
}
export function samePatient(a: SourceRef, b: SourceRef) {
  return ["owner_uid", "project_id", "patient_issuer", "patient_id"].every(
    (key) => a[key as keyof SourceRef] === b[key as keyof SourceRef],
  );
}
export function refKey(ref: SourceRef) {
  return JSON.stringify([
    ref.owner_uid,
    ref.project_id,
    ref.patient_issuer,
    ref.patient_id,
    ref.study_id,
    ref.series_id,
    ref.object_id,
    ref.source_id,
    ref.frame_index,
  ]);
}
export function makeRef(
  source: DicomSource,
  owner: string,
  project: string,
  frame: number,
): SourceRef {
  if (!Number.isInteger(frame) || frame < 0 || frame >= source.frameCount)
    throw new Error("지원 범위 밖 프레임입니다.");
  return {
    schema: "pacs_source_ref_v1",
    owner_uid: owner,
    project_id: project,
    patient_issuer: source.study.issuer,
    patient_id: source.study.patient_id,
    study_id: source.study.study_id,
    series_id: source.series.series_id,
    object_id: source.instance.sop_uid,
    source_id: source.hash,
    file_format: "DICOM",
    frame_index: frame,
    width: source.columns,
    height: source.rows,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
}
export function newReport(): ReportState {
  const result: ReportState = {
    findings: "",
    impression: "",
    reportId: id(),
    version: null,
    revision: 0,
    baseline: "",
    pending: null,
    saved: null,
    latest: null,
  };
  result.baseline = reportSignature(result);
  return result;
}
export const reportSignature = (report: ReportState) =>
  JSON.stringify([report.findings, report.impression]);
export const reportDirty = (report: ReportState) =>
  !!report.pending || reportSignature(report) !== report.baseline;
export const annotationSignature = (items: Annotation[]) =>
  JSON.stringify(items);
export const frameDirty = (frame: FrameDraft) =>
  annotationSignature(frame.annotations) !== frame.baseline ||
  reportDirty(frame.report) ||
  reviewDirty(frame);
const normalizedProcessing = (value: any) =>
  value
    ? {
        source_id: value.source_id,
        algorithm_id: value.algorithm_id,
        algorithm_version: value.algorithm_version,
        parameters: value.parameters,
        roi: value.roi,
        statistics: value.statistics,
        environment: value.environment,
      }
    : null;
export const reviewSignature = (frame: FrameDraft) =>
  JSON.stringify([
    frame.evaluation?.roi ?? null,
    frame.evaluation?.roi_statistics ?? null,
    normalizedProcessing(frame.evaluation?.processing),
  ]);
export const reviewDirty = (frame: FrameDraft) =>
  !!frame.pendingReview ||
  reviewSignature(frame) !==
    (frame.reviewBaseline ?? JSON.stringify([null, null, null]));
export function assertFrameContext(expected: SourceRef, context: FrameContext) {
  if (
    !context?.source_ref ||
    Object.keys(expected).some(
      (key) =>
        expected[key as keyof SourceRef] !==
        context.source_ref[key as keyof SourceRef],
    ) ||
    context.frame_index !== expected.frame_index ||
    context.calibration?.source_id !== expected.source_id
  )
    throw new Error(
      "서버 프레임 문맥과 원본 참조가 다릅니다. 저장을 차단했습니다.",
    );
  return context;
}
export function reviewRequest(frame: FrameDraft): SaveRequest<ReviewDraft> {
  if (!frame.context) throw new Error("원본 프레임 문맥을 먼저 확인하세요.");
  assertFrameContext(frame.ref, frame.context);
  if (
    frame.evaluation &&
    refKey(frame.evaluation.source_ref) !== refKey(frame.ref)
  )
    throw new Error("ROI 처리 결과의 원본이 다릅니다.");
  return {
    operation_id: id(),
    expected_version: frame.version,
    wire_display_mapping: frame.context.display_mapping_json,
    draft: {
      schema: "pacs_review_v1",
      review_id: frame.reviewId,
      source_ref: structuredClone(frame.context.source_ref),
      annotations: structuredClone(frame.annotations),
      roi: frame.evaluation?.roi ?? null,
      roi_statistics: structuredClone(frame.evaluation?.roi_statistics ?? null),
      processing: structuredClone(frame.evaluation?.processing ?? null),
      display_mapping: structuredClone(frame.context.display_mapping),
    },
  };
}
export function acceptReview(
  frame: FrameDraft,
  result: SaveResult<ReviewSnapshot>,
  request: SaveRequest<ReviewDraft>,
): FrameDraft {
  if (!["saved", "reused"].includes(result.status) || !result.snapshot)
    return frame;
  const saved = result.snapshot;
  if (
    saved.review_id !== request.draft.review_id ||
    refKey(saved.source_ref) !== refKey(request.draft.source_ref) ||
    result.operation_id !== request.operation_id
  )
    throw new Error("검토 저장 응답과 원래 요청이 다릅니다.");
  if (saved.revision < frame.revision) return frame;
  return {
    ...frame,
    version: saved.version_token,
    revision: saved.revision,
    baseline: annotationSignature(request.draft.annotations),
    reviewBaseline: JSON.stringify([
      request.draft.roi,
      request.draft.roi_statistics,
      normalizedProcessing(request.draft.processing),
    ]),
    pendingReview: null,
    reviewSaved: saved,
  };
}
export const paneDirty = (pane: Pane | null) =>
  !!pane && Object.values(pane.frames).some(frameDirty);
export function newFrame(ref: SourceRef): FrameDraft {
  return {
    ref,
    annotations: [],
    drawings: [],
    reviewId: id(),
    version: null,
    revision: 0,
    baseline: "[]",
    report: newReport(),
    view: defaultView(),
    context: null,
    evaluation: null,
    pendingReview: null,
    reviewBaseline: JSON.stringify([null, null, null]),
  };
}
export function frameFor(
  pane: Pane,
  frame: number,
  owner: string,
  project: string,
): FrameDraft {
  return (
    pane.frames[frame] ?? newFrame(makeRef(pane.source, owner, project, frame))
  );
}
export function reportRequest(frame: FrameDraft): SaveRequest<ReportDraft> {
  const report = frame.report;
  const note = `소견\n${report.findings}\n\n결론\n${report.impression}`;
  if (note.length > 8000)
    throw new Error("소견과 결론을 합쳐 8,000자 이하로 작성하세요.");
  const linked =
    !!frame.version &&
    frame.revision > 0 &&
    !reviewDirty(frame) &&
    annotationSignature(frame.annotations) === frame.baseline;
  return {
    operation_id: id(),
    expected_version: report.version,
    draft: {
      schema: "pacs_report_v1",
      report_id: report.reportId,
      study_id: frame.ref.study_id,
      author_uid: frame.ref.owner_uid,
      source_ref: structuredClone(frame.ref),
      note,
      annotations: structuredClone(frame.annotations),
      source_review_id: linked ? frame.reviewId : null,
      source_review_revision: linked ? frame.revision : null,
    },
  };
}
export function acceptReport(
  report: ReportState,
  result: SaveResult<ReportSnapshot>,
  request: SaveRequest<ReportDraft>,
): ReportState {
  if (!["saved", "reused"].includes(result.status) || !result.snapshot)
    return report;
  const saved = result.snapshot;
  if (
    saved.report_id !== request.draft.report_id ||
    refKey(saved.source_ref) !== refKey(request.draft.source_ref) ||
    result.operation_id !== request.operation_id
  )
    throw new Error("저장 응답과 원래 요청이 다릅니다.");
  if (saved.revision < report.revision) return { ...report, pending: null };
  const [findings, impression] = splitNote(request.draft.note);
  return {
    ...report,
    version: saved.version_token,
    revision: saved.revision,
    baseline: JSON.stringify([findings, impression]),
    pending: null,
    saved,
  };
}
export function splitNote(note: string): [string, string] {
  if (!note.startsWith("소견\n") || !note.includes("\n\n결론\n"))
    return [note, ""];
  const at = note.indexOf("\n\n결론\n");
  return [note.slice(3, at), note.slice(at + 5)];
}
export function pointInImage(
  point: Point,
  width: number,
  height: number,
): boolean {
  return (
    Number.isInteger(point[0]) &&
    Number.isInteger(point[1]) &&
    point[0] >= 0 &&
    point[1] >= 0 &&
    point[0] < width &&
    point[1] < height
  );
}
export function geometryFor(
  kind: "line" | "rectangle" | "profile",
  start: Point,
  end: Point,
  ref: SourceRef,
): Geometry {
  if (
    !pointInImage(start, ref.width, ref.height) ||
    !pointInImage(end, ref.width, ref.height)
  )
    throw new Error("영상 바깥의 조작은 취소했습니다.");
  if (kind !== "rectangle") {
    if (start[0] === end[0] && start[1] === end[1])
      throw new Error("선의 두 점이 같습니다.");
    return { kind: "line", points: [start, end] };
  }
  return {
    kind: "rectangle",
    bounds: [
      Math.min(start[0], end[0]),
      Math.min(start[1], end[1]),
      Math.max(start[0], end[0]) + 1,
      Math.max(start[1], end[1]) + 1,
    ],
  };
}
export function formatMeasurement(annotation: Annotation): string {
  const m = annotation.measurement;
  const units: Record<string, string> = {
    px: "px",
    px2: "px²",
    mm: "mm",
    mm2: "mm²",
  };
  const pixel = `${Number(m.pixel_value.toPrecision(6))} ${units[m.pixel_unit] || m.pixel_unit}`;
  return m.physical_value === null
    ? `${pixel} · 실제 단위 미확인 (${m.calibration_reason})`
    : `${Number(m.physical_value.toPrecision(6))} ${units[m.physical_unit || ""] || m.physical_unit} · ${pixel}`;
}
export class DraftStore {
  constructor(
    private storage: Pick<
      Storage,
      "getItem" | "setItem" | "removeItem" | "key" | "length"
    > = localStorage,
  ) {}
  key(ref: SourceRef) {
    return "pacs.report." + refKey(ref);
  }
  save(
    ref: SourceRef,
    report: ReportState,
    annotations?: Annotation[],
    annotationBaseline?: string,
    reviewFrame?: FrameDraft,
  ) {
    let old: any = null;
    try {
      old = JSON.parse(this.storage.getItem(this.key(ref)) || "null");
    } catch {
      /* Replace corrupt data. */
    }
    const data = {
      findings: report.findings,
      impression: report.impression,
      reportId: report.reportId,
      version: report.version,
      revision: report.revision,
      baseline: report.baseline,
      pending: report.pending,
      annotations: annotations ?? old?.annotations,
      drawings: reviewFrame?.drawings ?? old?.drawings ?? [],
      hiddenObjectIds:
        reviewFrame?.hiddenObjectIds ?? old?.hiddenObjectIds ?? [],
      keyImage: reviewFrame?.keyImage ?? old?.keyImage ?? false,
      annotationBaseline: annotationBaseline ?? old?.annotationBaseline,
      review: reviewFrame
        ? {
            reviewId: reviewFrame.reviewId,
            version: reviewFrame.version,
            revision: reviewFrame.revision,
            pendingReview: reviewFrame.pendingReview,
            reviewBaseline: reviewFrame.reviewBaseline,
            evaluation: reviewFrame.evaluation
              ? { ...reviewFrame.evaluation, result_png_base64: null }
              : null,
          }
        : old?.review,
    };
    try {
      this.storage.setItem(this.key(ref), JSON.stringify(data));
      return true;
    } catch {
      return false;
    }
  }
  load(ref: SourceRef): Partial<ReportState> | null {
    try {
      const parsed = JSON.parse(this.storage.getItem(this.key(ref)) || "null");
      if (
        !parsed ||
        typeof parsed.findings !== "string" ||
        typeof parsed.impression !== "string" ||
        !/^[a-f0-9]{32}$/.test(parsed.reportId) ||
        typeof parsed.baseline !== "string" ||
        !Number.isInteger(parsed.revision) ||
        parsed.revision < 0 ||
        !(parsed.version === null || typeof parsed.version === "string")
      )
        return null;
      const pending = parsed.pending;
      if (
        pending &&
        (!/^[a-f0-9]{32}$/.test(pending.operation_id) ||
          pending.draft?.schema !== "pacs_report_v1" ||
          JSON.stringify(pending.draft.source_ref) !== JSON.stringify(ref) ||
          pending.draft.author_uid !== ref.owner_uid ||
          pending.draft.report_id !== parsed.reportId ||
          typeof pending.draft.note !== "string" ||
          pending.draft.note.length > 8000 ||
          !Array.isArray(pending.draft.annotations))
      )
        return null;
      return {
        findings: parsed.findings,
        impression: parsed.impression,
        reportId: parsed.reportId,
        version: parsed.version,
        revision: parsed.revision,
        baseline: parsed.baseline,
        pending: pending || null,
      };
    } catch {
      return null;
    }
  }
  restoreFrame(frame: FrameDraft): FrameDraft {
    const report = this.load(frame.ref);
    if (!report) return frame;
    try {
      const data = JSON.parse(
        this.storage.getItem(this.key(frame.ref)) || "null",
      );
      const annotations = data.annotations;
      if (!Array.isArray(annotations))
        return { ...frame, report: { ...frame.report, ...report } };
      const valid = annotations.every(
        (a: any) =>
          a.schema === "pacs_annotation_v1" &&
          /^[a-f0-9]{32}$/.test(a.annotation_id) &&
          typeof a.label === "string" &&
          JSON.stringify(a.source_ref) === JSON.stringify(frame.ref) &&
          Number.isFinite(a.measurement?.pixel_value) &&
          typeof a.measurement.pixel_unit === "string" &&
          (a.measurement.physical_value === null ||
            Number.isFinite(a.measurement.physical_value)) &&
          a.calibration &&
          (a.kind === "line"
            ? Array.isArray(a.points) &&
              a.points.length === 2 &&
              a.points.every(
                (p: any) =>
                  Array.isArray(p) &&
                  p.length === 2 &&
                  pointInImage(p as Point, frame.ref.width, frame.ref.height),
              )
            : a.kind === "rectangle" &&
              Array.isArray(a.bounds) &&
              a.bounds.length === 4 &&
              a.bounds.every(Number.isInteger) &&
              a.bounds[0] >= 0 &&
              a.bounds[1] >= 0 &&
              a.bounds[0] < a.bounds[2] &&
              a.bounds[1] < a.bounds[3] &&
              a.bounds[2] <= frame.ref.width &&
              a.bounds[3] <= frame.ref.height),
      );
      if (!valid) return { ...frame, report: { ...frame.report, ...report } };
      const review = data.review;
      const reviewPatch =
        review &&
        /^[a-f0-9]{32}$/.test(review.reviewId) &&
        Number.isInteger(review.revision) &&
        review.revision >= 0 &&
        (!review.pendingReview ||
          JSON.stringify(review.pendingReview.draft?.source_ref) ===
            JSON.stringify(frame.ref)) &&
        (!review.evaluation ||
          JSON.stringify(review.evaluation.source_ref) ===
            JSON.stringify(frame.ref))
          ? review
          : {};
      return {
        ...frame,
        ...reviewPatch,
        annotations,
        drawings: Array.isArray(data.drawings) ? data.drawings : [],
        hiddenObjectIds: Array.isArray(data.hiddenObjectIds)
          ? data.hiddenObjectIds.filter(
              (id: unknown) =>
                typeof id === "string" &&
                (annotations.some((a: Annotation) => a.annotation_id === id) ||
                  (Array.isArray(data.drawings) &&
                    data.drawings.some((d: DrawingOverlay) => d.id === id))),
            )
          : [],
        keyImage: Boolean(data.keyImage),
        baseline:
          typeof data.annotationBaseline === "string"
            ? data.annotationBaseline
            : "[]",
        report: { ...frame.report, ...report },
      };
    } catch {
      return { ...frame, report: { ...frame.report, ...report } };
    }
  }
  clearOwner(project: string, uid: string) {
    const keys: string[] = [];
    for (let i = 0; i < this.storage.length; i++) {
      const key = this.storage.key(i);
      if (!key?.startsWith("pacs.report.")) continue;
      try {
        const scope = JSON.parse(key.slice("pacs.report.".length));
        if (scope[0] === uid && scope[1] === project) keys.push(key);
      } catch {
        /* unrelated data */
      }
    }
    keys.forEach((key) => this.storage.removeItem(key));
  }
}
