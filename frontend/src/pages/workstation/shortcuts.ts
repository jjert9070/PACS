import type { Tool } from "../../entities";

export type VolumePaneIndex = 0 | 1 | 2 | 3;
export type VolumeTool3D = "rotate" | "pan" | "zoom";
export type MprTool = "window" | "zoom" | "pan";

/** Matches VolumeView LPS axis order: 0=X(Sagittal), 1=Y(Coronal), 2=Z(Axial), 3=3D Volume. */
export const VOLUME_PANE_LABELS: readonly [string, string, string, string] = [
  "Sagittal",
  "Coronal",
  "Axial",
  "3D Volume",
];

export type VolumeShortcutAction =
  | { type: "selectPane"; pane: VolumePaneIndex }
  | { type: "setVolumeTool3D"; tool: VolumeTool3D }
  | { type: "command3D"; command: "fit3d" | "reset3d" }
  | { type: "setMprTool"; tool: MprTool }
  | { type: "resetMpr" };

export const SHORTCUT_CODE_MAP: Record<string, string> = {
  KeyQ: "q",
  KeyW: "w",
  KeyE: "e",
  KeyR: "r",
  KeyS: "s",
  KeyZ: "z",
  KeyY: "y",
  KeyH: "h",
  KeyV: "v",
  KeyP: "p",
  KeyO: "o",
  Digit0: "0",
  Digit1: "1",
  Digit2: "2",
  Digit3: "3",
  Digit4: "4",
};

export const SHORTCUT_2D_TOOLS: Record<string, Tool> = {
  q: "select",
  v: "select",
  w: "window",
  e: "zoom",
  z: "zoom",
  r: "pan",
  p: "pan",
  o: "rotate",
  m: "loupe",
  l: "line",
  b: "bidirectional",
  u: "probe",
  y: "polygon",
  d: "freehand_roi",
  n: "polyline",
  a: "angle",
  c: "cobb",
  k: "ctr",
  g: "arrow",
  f: "pen",
  t: "note",
  x: "eraser",
  h: "profile",
};

const CRITICAL_NOTICE_RE =
  /실패|오류|거절|차단|충돌|만료|다릅니다|초과|불일치|없습니다|권한/;

export function resolveShortcutKey(event: Pick<KeyboardEvent, "code" | "key">): string {
  return SHORTCUT_CODE_MAP[event.code] ?? event.key.toLowerCase();
}

export function sliceShortcutTarget(
  event: Pick<KeyboardEvent, "code" | "key">,
  current: number,
  count: number,
): number | null {
  if (current < 0 || count < 2) return null;
  if (event.key === "PageDown" || event.code === "BracketRight") return current + 1;
  if (event.key === "PageUp" || event.code === "BracketLeft") return current - 1;
  if (event.key === "Home") return 0;
  if (event.key === "End") return count - 1;
  return null;
}

export function isHelpShortcut(
  event: Pick<KeyboardEvent, "ctrlKey" | "metaKey" | "altKey" | "shiftKey" | "key" | "code">,
): boolean {
  if (event.ctrlKey || event.metaKey || event.altKey) return false;
  return event.key === "?" || (event.shiftKey && event.code === "Slash");
}

export function isAutoDismissNotice(notice: string): boolean {
  if (!notice.trim()) return false;
  return !CRITICAL_NOTICE_RE.test(notice);
}

export function resolveVolumeShortcut(
  key: string,
  volumePane: VolumePaneIndex,
): VolumeShortcutAction | null {
  if (key === "1" || key === "2" || key === "3" || key === "4") {
    return { type: "selectPane", pane: (Number(key) - 1) as VolumePaneIndex };
  }
  if (volumePane === 3) {
    if (key === "q") return { type: "setVolumeTool3D", tool: "rotate" };
    if (key === "w") return { type: "setVolumeTool3D", tool: "zoom" };
    if (key === "e") return { type: "setVolumeTool3D", tool: "pan" };
    if (key === "r") return { type: "command3D", command: "fit3d" };
    if (key === "0") return { type: "command3D", command: "reset3d" };
    return null;
  }
  if (key === "q") return { type: "setMprTool", tool: "window" };
  if (key === "w") return { type: "setMprTool", tool: "zoom" };
  if (key === "e") return { type: "setMprTool", tool: "pan" };
  if (key === "r" || key === "0") return { type: "resetMpr" };
  return null;
}
