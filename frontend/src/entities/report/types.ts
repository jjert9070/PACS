import type {
  Annotation,
  DrawingOverlay,
  FrameContext,
  ProcessingCompatibility,
  ProcessingMetadata,
  RoiEvaluation,
  View,
} from "../measurement/types";
import type { DicomSource, SaveRequest, SourceRef } from "../study/types";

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
