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
