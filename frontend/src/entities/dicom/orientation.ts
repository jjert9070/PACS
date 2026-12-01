import type { Point } from "../measurement/types";

// Screen basis comes from the renderer, so rotation/flip/camera are included.
export function orientationLabels(
  raw: string,
  origin: Point,
  x: Point,
  y: Point,
): { right: string; left: string; top: string; bottom: string } | null {
  const direction = raw.split("\\").map(Number);
  if (direction.length !== 6 || !direction.every(Number.isFinite)) return null;
  const row = direction.slice(0, 3),
    column = direction.slice(3),
    dot = (a: number[], b: number[]) => a.reduce((s, n, i) => s + n * b[i], 0);
  if (
    Math.abs(dot(row, row) - 1) > 1e-4 ||
    Math.abs(dot(column, column) - 1) > 1e-4 ||
    Math.abs(dot(row, column)) > 1e-4
  )
    return null;
  const a = x[0] - origin[0],
    c = x[1] - origin[1],
    b = y[0] - origin[0],
    d = y[1] - origin[1],
    det = a * d - b * c;
  if (!Number.isFinite(det) || Math.abs(det) < 1e-9) return null;
  const world = (dx: number, dy: number) =>
    row.map(
      (v, i) =>
        (v * (d * dx - b * dy)) / det + (column[i] * (-c * dx + a * dy)) / det,
    );
  const label = (v: number[]) =>
    v
      .map((n, i) => ({
        n: Math.abs(n),
        text: (n > 0 ? ["L", "P", "S"] : ["R", "A", "I"])[i],
      }))
      .sort((a, b) => b.n - a.n)
      .filter((p) => p.n > Math.max(...v.map(Math.abs)) * 1e-3)
      .map((p) => p.text)
      .join("");
  return {
    right: label(world(1, 0)),
    left: label(world(-1, 0)),
    top: label(world(0, -1)),
    bottom: label(world(0, 1)),
  };
}
