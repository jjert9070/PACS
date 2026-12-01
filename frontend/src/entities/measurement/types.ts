import type { SourceRef } from "../study/types";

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
  | "grayscale"
  | "pet"
  | "hot_iron"
  | "rainbow"
  | "bone"
  | "viridis";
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
export type ProcessingCompatibility = {
  status: string;
  reasons: string[];
  environment_status: string;
  environment_notes: string[];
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
