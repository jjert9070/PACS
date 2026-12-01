import type { Instance, Series } from "../../entities";

export const presets = [
  ["Brain", 40, 80],
  ["Bone", 400, 1800],
  ["Lung", -600, 1500],
  ["Soft", 40, 400],
] as const;

export type Guard = {
  title: string;
  message: string;
  run: () => void;
  discard?: boolean;
  confirmLabel?: string;
  cancelLabel?: string;
};

export type SeriesData = {
  series: Series;
  instances: Instance[];
  next: string;
  error: string;
  busy: boolean;
};
