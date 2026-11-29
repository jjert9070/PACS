export type Study = { study_id: string; issuer: string; patient_id: string };
export type Series = {
  study_id: string;
  series_id: string;
  modality: string;
  body_region: string;
};
export type Instance = {
  sop_uid: string;
  sop_class_uid: string;
  frame_count: number;
  modality: string;
  body_region: string;
  original_key: string;
};
export type Session = { uid: string; email: string; id_token: string };
export type SourceRef = {
  schema: "pacs_source_ref_v1";
  owner_uid: string;
  project_id: string;
  patient_issuer: string;
  patient_id: string;
  study_id: string;
  series_id: string;
  object_id: string;
  source_id: string;
  file_format: "DICOM";
  frame_index: number;
  width: number;
  height: number;
  coordinate_space: "exif_transposed_original_pixels_v1";
};
export type Point = [number, number];
export type Geometry =
  | { kind: "line"; points: [Point, Point] }
  | { kind: "rectangle"; bounds: [number, number, number, number] };
export type Measurement = {
  pixel_value: number;
  pixel_unit: string;
  physical_value: number | null;
  physical_unit: string | null;
  calibration_status: string;
  calibration_reason: string;
  method_version: string;
};
export type Annotation = Geometry & {
  schema: "pacs_annotation_v1";
  annotation_id: string;
  source_ref: SourceRef;
  label: string;
  calibration: Record<string, unknown>;
  measurement: Measurement;
};
export type RoiPixelStats = {
  count: number;
  mean: number;
  std: number;
  min: number;
  max: number;
};
export type DrawingOverlay =
  | {
      id: string;
      kind: "pen";
      points: Point[];
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "ellipse";
      bounds: [number, number, number, number];
      areaPx?: number;
      perimeterPx?: number;
      areaMm2?: number | null;
      perimeterMm?: number | null;
      stats?: RoiPixelStats | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "angle";
      points: [Point, Point, Point];
      degrees: number;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "note";
      point: Point;
      text: string;
      meaning?: string;
      color: string;
    }
  | {
      id: string;
      kind: "arrow";
      points: [Point, Point];
      text: string;
      meaning?: string;
      color: string;
    }
  | {
      id: string;
      kind: "cobb";
      points: [Point, Point, Point, Point];
      degrees: number;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "ctr";
      points: [Point, Point, Point, Point];
      heartPx: number;
      thoraxPx: number;
      ratio: number;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "probe";
      point: Point;
      value: number | null;
      unit: string;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "bidirectional";
      longAxis: [Point, Point];
      shortAxis: [Point, Point];
      longPx: number;
      shortPx: number;
      longMm: number | null;
      shortMm: number | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "polygon";
      points: Point[];
      areaPx: number;
      perimeterPx: number;
      areaMm2: number | null;
      perimeterMm: number | null;
      stats?: RoiPixelStats | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "freehand_roi";
      points: Point[];
      areaPx: number;
      perimeterPx: number;
      areaMm2: number | null;
      perimeterMm: number | null;
      stats?: RoiPixelStats | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "polyline";
      points: Point[];
      lengthPx: number;
      lengthMm: number | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "stamp";
      point: Point;
      text: string;
      sequenceKind: "spine" | "lesion";
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "ref_line";
      orientation: "horizontal" | "vertical";
      points: [Point, Point];
      deltaPx: number;
      deltaMm: number | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "circle3";
      points: [Point, Point, Point];
      center: Point;
      radiusPx: number;
      radiusMm: number | null;
      color: string;
      label: string;
    }
  | {
      id: string;
      kind: "magic_wand";
      seed: Point;
      tolerance: number;
      points: Point[];
      areaPx: number;
      areaMm2: number | null;
      stats?: RoiPixelStats | null;
      color: string;
      label: string;
    };
export type ColorLut =
  "grayscale" | "pet" | "hot_iron" | "rainbow" | "bone" | "viridis";
export type View = {
  zoom: number;
  pan: Point;
  turns: number;
  angle?: number;
  flipH: boolean;
  flipV: boolean;
  invert: boolean;
  center: number | null;
  width: number | null;
  lut?: ColorLut;
  shutter?: [number, number, number, number] | null;
};
export type DicomSource = {
  blob: Blob;
  hash: string;
  rows: number;
  columns: number;
  frameCount: number;
  metadata: Record<string, string>;
  modality: string;
  series: Series;
  study: Study;
  instance: Instance;
};
export type ReviewSnapshot = {
  schema: string;
  review_id: string;
  source_ref: SourceRef;
  annotations: Annotation[];
  roi: number[] | null;
  roi_statistics: unknown;
  processing: unknown;
  display_mapping: unknown;
  version_token: string;
  revision: number;
  saved_at: string;
};
export type ReportDraft = {
  schema: "pacs_report_v1";
  report_id: string;
  study_id: string;
  author_uid: string;
  source_ref: SourceRef;
  note: string;
  annotations: Annotation[];
  source_review_id: string | null;
  source_review_revision: number | null;
};
export type ReportSnapshot = ReportDraft & {
  version_token: string;
  revision: number;
  saved_at: string;
};
export type SaveRequest<T> = {
  draft: T;
  expected_version: string | null;
  operation_id: string;
  wire_display_mapping?: string;
};
export type SaveResult<T> = {
  status: "saved" | "reused" | "conflict" | "failed" | "rejected";
  code: string;
  snapshot: T | null;
  current_version: string | null;
  operation_id: string;
  file_saved?: boolean;
  stage?: string;
  retryable?: boolean;
};
export type FrameDraft = {
  hiddenObjectIds?: string[];
  ref: SourceRef;
  annotations: Annotation[];
  drawings?: DrawingOverlay[];
  keyImage?: boolean;
  reviewId: string;
  version: string | null;
  revision: number;
  baseline: string;
  report: ReportState;
  view: View;
  context?: FrameContext | null;
  evaluation?: RoiEvaluation | null;
  reviewBaseline?: string;
  pendingReview?: SaveRequest<ReviewDraft> | null;
  reviewSaved?: ReviewSnapshot | null;
  reviewLatest?: ReviewSnapshot | null;
  processingCompatibility?: ProcessingCompatibility | null;
  processingAsSaved?: boolean;
};
export type FrameContext = {
  source_ref: SourceRef;
  display_mapping: Record<string, unknown>;
  display_mapping_json?: string;
  calibration: Record<string, unknown>;
  frame_count: number;
  frame_index: number;
  window_center: number | null;
  window_width: number | null;
  modality: string;
};
export type ProcessingMetadata = {
  source_id: string;
  algorithm_id: string;
  algorithm_version: string;
  parameters: Record<string, number>;
  roi: number[] | null;
  statistics: unknown;
  environment: Record<string, unknown>;
  coordinate_space?: string;
};
export type RoiEvaluation = {
  source_ref: SourceRef;
  display_mapping: unknown;
  roi: number[] | null;
  roi_statistics: any;
  processing: ProcessingMetadata | null;
  result_png_base64: string | null;
};
export type ReviewDraft = {
  schema: "pacs_review_v1";
  review_id: string;
  source_ref: SourceRef;
  annotations: Annotation[];
  roi: number[] | null;
  roi_statistics: unknown;
  processing: ProcessingMetadata | null;
  display_mapping: unknown;
};
export type ProcessingCompatibility = {
  status: string;
  reasons: string[];
  environment_status: string;
  environment_notes: string[];
};
export type ReportState = {
  findings: string;
  impression: string;
  reportId: string;
  version: string | null;
  revision: number;
  baseline: string;
  pending: SaveRequest<ReportDraft> | null;
  saved: ReportSnapshot | null;
  latest: ReportSnapshot | null;
};
export type Pane = {
  id: string;
  source: DicomSource;
  frame: number;
  frames: Record<number, FrameDraft>;
  selected: string | null;
  error: string | null;
  viewRevision: number;
  generation: number;
  displaymode?: "original" | "processed" | "compare";
};
export type Tool =
  | "select"
  | "window"
  | "zoom"
  | "box_zoom"
  | "auto_wl"
  | "pan"
  | "rotate"
  | "loupe"
  | "line"
  | "rectangle"
  | "ellipse"
  | "angle"
  | "cobb"
  | "ctr"
  | "probe"
  | "bidirectional"
  | "polygon"
  | "freehand_roi"
  | "polyline"
  | "stamp"
  | "shutter"
  | "ref_line"
  | "circle3"
  | "calibrate"
  | "magic_wand"
  | "seg_brush"
  | "arrow"
  | "pen"
  | "note"
  | "eraser"
  | "profile"
  | "crosshair";
export type VtkImagePayload = {
  dimensions: [number, number, number];
  spacing: [number, number, number];
  origin: [number, number, number];
  direction: number[];
  data_range: [number, number];
  scalars_dtype: "float32" | "int16";
  scalars_length: number;
  scalars_b64: string;
  derivation: unknown;
};
export type VtkSurfacePayload = {
  points_b64: string;
  count: number;
  derivation: unknown;
};
export type VtkBundle = {
  series_uid: string;
  slice_count: number;
  vtk_image_data: VtkImagePayload;
  vtk_surface_points: VtkSurfacePayload | null;
};
declare global {
  const __PACS_PROJECT_ID__: string;
}
