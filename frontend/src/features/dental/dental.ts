import { ApiError } from "../../shared/api";

export type Vec3 = [number, number, number];
export type PluginStatus = {
  id: string;
  enabled: boolean;
  api_version: number | null;
  reason: string;
};
export type PluginList = { plugins: PluginStatus[]; ai_mode: string };
export type DentalSource = {
  request_id: string;
  series_uid: string;
  frame_of_reference_uid: string;
  source_snapshot_id: string;
  shape: Vec3;
  spacing_mm: Vec3;
  center_lps: Vec3;
  z_spacing_verified?: boolean;
};
export type Send = <T extends { source?: DentalSource; request_id?: string; series_uid?: string }>(
  path: string,
  body?: object,
) => Promise<T>;
export type SpatialFinding = {
  finding_id: string;
  series_uid: string;
  frame_of_reference_uid: string;
  source_snapshot_id: string;
  center_mm: Vec3;
  size_mm: Vec3;
  axes_lps: [Vec3, Vec3, Vec3];
  source: "expert_label" | "manual" | "ai_prediction";
  region: string | null;
  model_version: string | null;
  detector_score: number | null;
  schema_version: number;
  coordinate_system: string;
};
export type DentalCard = {
  finding: SpatialFinding;
  measurement: {
    axis_lengths_mm: Vec3;
    volume_mm3: number;
    error_mm: Vec3 | null;
    reliability: string;
  };
  placement: "inside" | "partial";
  simulated: boolean;
  corners_lps: Vec3[];
};
export type ArchSpec = {
  control_points: Vec3[];
  above_mm: number;
  below_mm: number;
  step_mm: number;
  thickness_mm: number;
  mode: "single" | "mean" | "max";
  up?: Vec3;
};
export type Guide = {
  source: DentalSource;
  png_b64: string;
  width: number;
  height: number;
  index: number;
  slice_count: number;
  origin_lps: Vec3;
  row_step_lps: Vec3;
  column_step_lps: Vec3;
  up: Vec3;
};
export type AutoCurveResult = {
  source: DentalSource;
  status: "ok" | "unavailable";
  method: string;
  index: number;
  control_points: Vec3[];
  pixel_points: [number, number][];
  metrics: {
    bin_coverage: number;
    arch_length_mm: number;
    angular_span_deg: number;
    foreground_pixels: number;
  } | null;
  fallback: { code: string; message: string; use: "manual" } | null;
};
export type OverlayMark =
  | { finding_id: string; visible: false; reason: string }
  | {
      finding_id: string;
      visible: true;
      center: [number, number];
      depth_mm: number;
      in_slab: boolean;
      bounds: [number, number, number, number];
    };
export type PanoramaResult = {
  source: DentalSource;
  artifact_id: string;
  sampling_id: string;
  spec: ArchSpec;
  png_b64: string;
  width: number;
  height: number;
  valid_fraction: number;
  sampled_thickness_mm: number;
  overlay: OverlayMark[];
};
export type LocateResult = {
  request_id: string;
  artifact_id: string;
  series_uid: string;
  sampling_id: string;
  point_lps: Vec3;
  row: number;
  col: number;
  depth_mm: number;
  depth_source: "given" | "curve" | "max_sample";
  in_slab: boolean;
  cross_section: { center_mm: Vec3; normal: Vec3; up: Vec3 };
};
export type StoredFindings = {
  source: DentalSource;
  findings: SpatialFinding[];
  arch: ArchSpec | null;
  cards: DentalCard[];
  revision: number;
  version_token: string | null;
  reason: string;
};
/** Unsaved work of one series. It lives in App so closing the panel does not lose it. */
export type DentalDraft = {
  source: DentalSource;
  cards: DentalCard[];
  arch: ArchSpec | null;
  version: string | null;
  revision: number;
  dirty: boolean;
  pending: { operation_id: string; body: string } | null;
};

export class WrongSource extends Error {
  constructor() {
    super("다른 원본의 결과라서 표시하지 않았습니다.");
    this.name = "WrongSource";
  }
}

/** Reject an answer for another request, another series, or other originals than the draft was made from. */
export function assertCurrent(
  source: DentalSource,
  expected: { requestId: string; seriesUid: string; snapshot?: string },
) {
  if (
    source.request_id !== expected.requestId ||
    source.series_uid !== expected.seriesUid ||
    (expected.snapshot !== undefined && source.source_snapshot_id !== expected.snapshot)
  )
    throw new WrongSource();
}

/** Text for the 3D pane, so an exported picture also says what each box is. */
export function boxSummary(cards: DentalCard[]): string {
  const count = new Map<string, number>();
  for (const card of cards) count.set(sourceLabel(card), (count.get(sourceLabel(card)) ?? 0) + 1);
  return count.size ? `상자: ${[...count].map(([name, n]) => `${name} ${n}개`).join(" · ")}` : "";
}

export function sourceLabel(card: DentalCard): string {
  if (card.simulated) return "모의값 (모델 결과 아님)";
  return {
    expert_label: "전문가 ROI",
    manual: "수동",
    ai_prediction: "AI 예측",
  }[card.finding.source];
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (typeof error.payload?.message === "string") return error.payload.message;
    if (typeof error.payload === "string") return error.payload;
  }
  return error instanceof Error ? error.message : "요청에 실패했습니다.";
}

/** Corners come in (±,±,±) binary order, so an edge joins two indices that differ in one bit. */
export const BOX_EDGES: [number, number][] = [0, 1, 2, 3, 4, 5, 6, 7].flatMap((a) =>
  [1, 2, 4].filter((bit) => !(a & bit)).map((bit): [number, number] => [a, a | bit]),
);

export function boxLines(boxes: Vec3[][]): {
  points: Float32Array;
  lines: Uint32Array;
} {
  return {
    points: new Float32Array(boxes.flat(2)),
    lines: new Uint32Array(
      boxes.flatMap((_, n) => BOX_EDGES.flatMap(([a, b]) => [2, n * 8 + a, n * 8 + b])),
    ),
  };
}

/** Box axes turned about the patient's head-foot axis. */
export function axesAboutZ(degrees: number): [Vec3, Vec3, Vec3] {
  const c = Math.cos((degrees * Math.PI) / 180),
    s = Math.sin((degrees * Math.PI) / 180);
  return [
    [c, s, 0],
    [-s, c, 0],
    [0, 0, 1],
  ];
}

const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const minus = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];

export function guideToLps(guide: Guide, row: number, col: number): Vec3 {
  return guide.origin_lps.map(
    (o, n) => o + row * guide.row_step_lps[n] + col * guide.column_step_lps[n],
  ) as Vec3;
}

export function lpsToGuide(guide: Guide, point: Vec3): [number, number] {
  const d = minus(point, guide.origin_lps);
  return [
    dot(d, guide.row_step_lps) / dot(guide.row_step_lps, guide.row_step_lps),
    dot(d, guide.column_step_lps) / dot(guide.column_step_lps, guide.column_step_lps),
  ];
}

/** Slice index of the plane a saved curve lies in. `up` may point against increasing slice index. */
export function guideIndexOf(guide: Guide, point: Vec3): number {
  const r = guide.row_step_lps,
    c = guide.column_step_lps;
  const normal: Vec3 = [
    c[1] * r[2] - c[2] * r[1],
    c[2] * r[0] - c[0] * r[2],
    c[0] * r[1] - c[1] * r[0],
  ];
  const length = Math.sqrt(dot(normal, normal)) || 1;
  const height = dot(minus(point, guide.origin_lps), normal) / length;
  return Math.round(guide.index + height / guide.source.spacing_mm[0]);
}

export function depthText(place: LocateResult): string {
  const origin = {
    given: "지정한 깊이",
    curve: "곡선 위 대표 깊이",
    max_sample: "가장 밝은 표본의 깊이",
  }[place.depth_source];
  return `${place.depth_mm.toFixed(1)} mm (${origin})`;
}
