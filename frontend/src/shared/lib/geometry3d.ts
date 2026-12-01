export type Vec3 = [number, number, number];

/** Corners come in (±,±,±) binary order, so an edge joins two indices that differ in one bit. */
export const BOX_EDGES: [number, number][] = [0, 1, 2, 3, 4, 5, 6, 7].flatMap((a) =>
  [1, 2, 4].filter((bit) => !(a & bit)).map((bit): [number, number] => [a, a | bit]),
);

export function boxLines(boxes: Vec3[][]): {
  points: Float32Array;
  lines: Uint32Array;
} {
  return {
    points: new Float32Array(boxes.flat(2)),
    lines: new Uint32Array(
      boxes.flatMap((_, n) => BOX_EDGES.flatMap(([a, b]) => [2, n * 8 + a, n * 8 + b])),
    ),
  };
}
