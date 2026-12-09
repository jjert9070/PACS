import { describe, expect, it } from "vitest";
import {
  isAutoDismissNotice,
  isHelpShortcut,
  resolveShortcutKey,
  resolveVolumeShortcut,
  SHORTCUT_2D_TOOLS,
  sliceShortcutTarget,
  VOLUME_PANE_LABELS,
} from "./shortcuts";

describe("workstation shortcut helpers", () => {
  it("resolves Korean IME physical key codes to canonical lowercase shortcuts", () => {
    expect(resolveShortcutKey({ code: "KeyQ", key: "ㅂ" })).toBe("q");
    expect(resolveShortcutKey({ code: "KeyW", key: "ㅈ" })).toBe("w");
    expect(resolveShortcutKey({ code: "KeyE", key: "ㄷ" })).toBe("e");
    expect(resolveShortcutKey({ code: "KeyR", key: "ㄱ" })).toBe("r");
    expect(resolveShortcutKey({ code: "KeyZ", key: "ㅋ" })).toBe("z");
    expect(resolveShortcutKey({ code: "KeyY", key: "ㅛ" })).toBe("y");
    expect(resolveShortcutKey({ code: "Digit3", key: "3" })).toBe("3");
    expect(resolveShortcutKey({ code: "Escape", key: "Escape" })).toBe("escape");
  });

  it("maps 2D QWER shortcuts consistently with the primary toolbar buttons", () => {
    expect(SHORTCUT_2D_TOOLS.q).toBe("select");
    expect(SHORTCUT_2D_TOOLS.w).toBe("window");
    expect(SHORTCUT_2D_TOOLS.e).toBe("zoom");
    expect(SHORTCUT_2D_TOOLS.r).toBe("pan");
    expect(SHORTCUT_2D_TOOLS.o).toBe("rotate");
  });

  it.each([
    ["PageDown", "PageDown", 11],
    ["]", "BracketRight", 11],
    ["PageUp", "PageUp", 9],
    ["[", "BracketLeft", 9],
    ["Home", "Home", 0],
    ["End", "End", 39],
  ])("resolves %s for an ordered slice stack", (key, code, target) => {
    expect(sliceShortcutTarget({ key, code }, 10, 40)).toBe(target);
  });

  it("ignores slice keys without a navigable stack", () => {
    const key = { key: "End", code: "End" };
    expect(sliceShortcutTarget(key, -1, 40)).toBeNull();
    expect(sliceShortcutTarget(key, 0, 1)).toBeNull();
  });

  it("resolves 3D Volume and MPR shortcuts cleanly by active pane", () => {
    expect(VOLUME_PANE_LABELS).toEqual(["Sagittal", "Coronal", "Axial", "3D Volume"]);
    expect(resolveVolumeShortcut("1", 3)).toEqual({ type: "selectPane", pane: 0 });
    expect(resolveVolumeShortcut("4", 0)).toEqual({ type: "selectPane", pane: 3 });

    expect(resolveVolumeShortcut("q", 3)).toEqual({ type: "setVolumeTool3D", tool: "rotate" });
    expect(resolveVolumeShortcut("w", 3)).toEqual({ type: "setVolumeTool3D", tool: "zoom" });
    expect(resolveVolumeShortcut("e", 3)).toEqual({ type: "setVolumeTool3D", tool: "pan" });
    expect(resolveVolumeShortcut("r", 3)).toEqual({ type: "command3D", command: "fit3d" });
    expect(resolveVolumeShortcut("0", 3)).toEqual({ type: "command3D", command: "reset3d" });

    expect(resolveVolumeShortcut("q", 0)).toEqual({ type: "setMprTool", tool: "window" });
    expect(resolveVolumeShortcut("w", 1)).toEqual({ type: "setMprTool", tool: "zoom" });
    expect(resolveVolumeShortcut("e", 2)).toEqual({ type: "setMprTool", tool: "pan" });
    expect(resolveVolumeShortcut("r", 1)).toEqual({ type: "resetMpr" });
    expect(resolveVolumeShortcut("0", 2)).toEqual({ type: "resetMpr" });
    expect(resolveVolumeShortcut("x", 3)).toBeNull();
  });

  it("detects ? help shortcut only without modifier conflicts", () => {
    expect(
      isHelpShortcut({
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        shiftKey: true,
        key: "?",
        code: "Slash",
      }),
    ).toBe(true);
    expect(
      isHelpShortcut({
        ctrlKey: true,
        metaKey: false,
        altKey: false,
        shiftKey: true,
        key: "?",
        code: "Slash",
      }),
    ).toBe(false);
  });

  it("auto-dismisses routine notices but keeps critical error and conflict notices persistent", () => {
    expect(isAutoDismissNotice("")).toBe(false);
    expect(isAutoDismissNotice("CT Bone 프리셋을 적용했습니다.")).toBe(true);
    expect(isAutoDismissNotice("현재 프레임을 대표 이미지로 지정했습니다.")).toBe(true);
    expect(isAutoDismissNotice("보고서 저장 실패: 네트워크 오류")).toBe(false);
    expect(isAutoDismissNotice("세션이 만료되었습니다.")).toBe(false);
    expect(isAutoDismissNotice("동시 편집 충돌이 발생했습니다.")).toBe(false);
    expect(isAutoDismissNotice("접근 권한이 거절되었습니다.")).toBe(false);
  });
});
