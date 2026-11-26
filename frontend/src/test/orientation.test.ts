import { expect, it } from "vitest";
import { orientationLabels } from "../orientation";
const cases = [
  [0, false, false, "L", "P"],
  [0, true, false, "R", "P"],
  [0, false, true, "L", "A"],
  [0, true, true, "R", "A"],
  [1, false, false, "A", "L"],
  [1, true, false, "P", "L"],
  [1, false, true, "A", "R"],
  [1, true, true, "P", "R"],
  [2, false, false, "R", "A"],
  [2, true, false, "L", "A"],
  [2, false, true, "R", "P"],
  [2, true, true, "L", "P"],
  [3, false, false, "P", "R"],
  [3, true, false, "A", "R"],
  [3, false, true, "P", "L"],
  [3, true, true, "A", "L"],
] as const;
it.each(cases)(
  "keeps LPS labels correct at %i quarter turns, H=%s, V=%s",
  (turns, h, v, right, bottom) => {
    const angle = (turns * Math.PI) / 2,
      fx = h ? -1 : 1,
      fy = v ? -1 : 1;
    const labels = orientationLabels(
      "1\\0\\0\\0\\1\\0",
      [10, 20],
      [10 + Math.cos(angle) * fx * 3, 20 + Math.sin(angle) * fy * 3],
      [10 - Math.sin(angle) * fx * 2, 20 + Math.cos(angle) * fy * 2],
    );
    expect(labels?.right).toBe(right);
    expect(labels?.bottom).toBe(bottom);
  },
);
it("does not label missing, malformed, nonorthogonal or degenerate coordinates", () => {
  for (const raw of [
    "",
    "1\\0\\0\\1\\0\\0",
    "1\\0\\0\\0\\2\\0",
    "NaN\\0\\0\\0\\1\\0",
  ])
    expect(orientationLabels(raw, [0, 0], [1, 0], [0, 1])).toBeNull();
  expect(
    orientationLabels("1\\0\\0\\0\\1\\0", [0, 0], [0, 0], [0, 0]),
  ).toBeNull();
});
