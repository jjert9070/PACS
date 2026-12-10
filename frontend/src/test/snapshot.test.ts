import { expect, it, vi } from "vitest";
import { drawSnapshotLabel } from "../entities/measurement/snapshot";

it("exports the DOM font, wrapped lines and exact text origin without a fixed-width clip", () => {
  const label = document.createElement("div");
  label.style.cssText = "font: 10px monospace; color: rgb(226,232,240)";
  label.appendChild(document.createTextNode("SHA-256 확인"));
  const strong = document.createElement("strong");
  strong.style.fontSize = "12px";
  strong.textContent = "CT";
  label.appendChild(strong);
  document.body.appendChild(label);
  let node: Node,
    start = 0;
  vi.spyOn(document, "createRange").mockReturnValue({
    setStart: (n: Node, i: number) => {
      node = n;
      start = i;
    },
    setEnd: () => {},
    getBoundingClientRect: () => ({
      left: 100 + (start % 7) * 6,
      top: node === strong.firstChild ? 70 : 40 + Math.floor(start / 7) * 16,
      width: 6,
      height: 12,
    }),
  } as unknown as Range);
  const drawn: { text: string; x: number; y: number; font: string }[] = [];
  const ctx = {
    save: vi.fn(),
    restore: vi.fn(),
    clip: vi.fn(),
    font: "",
    fillText(text: string, x: number, y: number) {
      drawn.push({ text, x, y, font: this.font });
    },
  };
  drawSnapshotLabel(ctx as unknown as CanvasRenderingContext2D, label, {
    left: 20,
    top: 10,
  });
  expect(drawn.map((d) => d.text)).toEqual(["SHA-256", " 확인", "CT"]);
  expect(drawn[0]).toMatchObject({ x: 80, y: 30 });
  expect(drawn[0].font).toContain("10px");
  expect(drawn[2].font).toContain("12px");
  expect(ctx.clip).not.toHaveBeenCalled();
  label.remove();
});
