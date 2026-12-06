export type VtkImagePayload = {
  dimensions: [number, number, number];
  spacing: [number, number, number];
  origin: [number, number, number];
  direction: number[];
  data_range: [number, number];
  scalars_dtype: "float32" | "int16";
  scalars_length: number;
  scalars_b64: string | null;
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
  source_frames?: [sopUid: string, frameIndex: number][];
  source_pixel_step?: [number, number];
  vtk_image_data: VtkImagePayload;
  vtk_surface_points: VtkSurfacePayload | null;
};
