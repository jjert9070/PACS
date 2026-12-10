import type { Tool } from "../../entities";

export const isViewTool = (tool: Tool) =>
  ["window", "zoom", "pan", "rotate", "loupe", "box_zoom", "auto_wl", "shutter"].includes(tool);

let initialization: Promise<any> | null = null;
let library: any = null;

export function clearViewerMemory() {
  if (!library) return;
  library.core.cache.purgeCache();
  library.loader.wadouri.dataSetCacheManager.purge();
  library.core.getWebWorkerManager().terminate("dicomImageLoader");
}

export async function cornerstone(progress: (text: string) => void) {
  if (!initialization)
    initialization = (async () => {
      progress("GPU 코어 준비 중…");
      const core = await import("@cornerstonejs/core");
      progress("DICOM 코덱 준비 중…");
      const loader = await import("@cornerstonejs/dicom-image-loader");
      progress("뷰어 도구 준비 중…");
      const tools = await import("@cornerstonejs/tools");
      await core.init({ rendering: { webGlContextCount: 1 } } as any);
      // Part 10 blobs use wadouri's dataset metadata provider, not the WADO-RS registry.
      const workers =
        typeof navigator !== "undefined" && navigator.hardwareConcurrency
          ? Math.min(4, Math.max(2, Math.floor(navigator.hardwareConcurrency / 2)))
          : 2;
      loader.init({ maxWebWorkers: workers, useLegacyMetadataProvider: true });
      await tools.init();
      library = { core, loader, tools };
      // 1 GiB allows full 255-510 frame CBCT stacks to stay decoded without stalling at ~91 frames (256 MiB).
      core.cache.setMaxCacheSize(1024 * 1024 * 1024);
      return library;
    })();
  return initialization;
}

export type MouseProfile = "pacs" | "ohif_slicer" | "sectra_radiant";

export function hexToRgba(color: string, alpha: number): string {
  if (!color || typeof color !== "string") return `rgba(244, 63, 94, ${alpha})`;
  if (color.startsWith("#")) {
    const h = color.slice(1);
    if (h.length === 3) {
      const r = parseInt(h[0] + h[0], 16);
      const g = parseInt(h[1] + h[1], 16);
      const b = parseInt(h[2] + h[2], 16);
      return `rgba(${r}, ${g}, ${b}, ${alpha})`;
    }
    if (h.length === 6) {
      const r = parseInt(h.slice(0, 2), 16);
      const g = parseInt(h.slice(2, 4), 16);
      const b = parseInt(h.slice(4, 6), 16);
      return `rgba(${r}, ${g}, ${b}, ${alpha})`;
    }
  }
  return color;
}

export const DRAW_COLOR_PRESETS = [
  { color: "#f43f5e", label: "빨강 (병변/주의)" },
  { color: "#fde047", label: "노랑 (일반/메모)" },
  { color: "#38bdf8", label: "하늘 (참고/구조)" },
  { color: "#34d399", label: "초록 (비교/정상)" },
  { color: "#c084fc", label: "보라 (특수 표시)" },
] as const;

export const CALLOUT_MEANING_PRESETS = [
  { meaning: "병변 의심", color: "#f43f5e" },
  { meaning: "결절", color: "#fb923c" },
  { meaning: "출혈", color: "#ef4444" },
  { meaning: "골절", color: "#fde047" },
  { meaning: "해부학 구조", color: "#38bdf8" },
  { meaning: "정상 대조", color: "#34d399" },
  { meaning: "추적 관찰", color: "#c084fc" },
] as const;
