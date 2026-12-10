// 3D 방향 큐브 계산. 월드 좌표는 DICOM 환자 좌표(LPS)다: +X 왼쪽(L), +Y 뒤(P), +Z 위(S).
// 볼륨은 ImageOrientationPatient로 이 좌표에 놓이므로 큐브 라벨은 시리즈 방향과 무관하게 해부학 방향을 따른다.
import type { Vec3 } from "../../shared/lib/geometry3d";

export const CUBE_FACES = [
  { normal: [1, 0, 0], label: "L", name: "왼쪽" },
  { normal: [-1, 0, 0], label: "R", name: "오른쪽" },
  { normal: [0, 1, 0], label: "P", name: "뒤" },
  { normal: [0, -1, 0], label: "A", name: "앞" },
  { normal: [0, 0, 1], label: "S", name: "위" },
  { normal: [0, 0, -1], label: "I", name: "아래" },
] as const;

const dot = (a: readonly number[], b: readonly number[]) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: readonly number[], b: readonly number[]): Vec3 => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
const scale = (a: readonly number[], s: number): Vec3 => [a[0] * s, a[1] * s, a[2] * s];
const add = (a: readonly number[], b: readonly number[]): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const normalize = (a: readonly number[]): Vec3 => {
  const n = Math.hypot(a[0], a[1], a[2]);
  return n > 1e-9 ? scale(a, 1 / n) : [0, 0, 0];
};

export type CameraBasis = { right: Vec3; up: Vec3; forward: Vec3 };

/** 카메라 투영 방향과 위쪽 벡터로 화면 오른쪽/위/안쪽 축을 만든다. */
export function cameraBasis(directionOfProjection: readonly number[], viewUp: readonly number[]): CameraBasis {
  const forward = normalize(directionOfProjection);
  const up = normalize(add(viewUp, scale(forward, -dot(viewUp, forward))));
  return { right: cross(forward, up), up, forward };
}

/** 월드 벡터를 화면 좌표로 옮긴다. SVG처럼 y는 아래로 증가한다. */
export function projectToScreen(v: readonly number[], basis: CameraBasis): [number, number] {
  return [dot(v, basis.right), -dot(v, basis.up)];
}

/** 큐브의 면, 모서리, 꼭짓점 방향에서 볼 때의 카메라 위치 방향과 위쪽 벡터. */
export function viewForDirection(direction: readonly number[]): { from: Vec3; up: Vec3 } {
  const from = normalize(direction);
  // 위·아래에서 볼 때는 기존 해부학 방향 메뉴와 같이 앞(A)을 화면 위로 둔다.
  const reference: Vec3 = Math.abs(from[2]) > 0.9 ? [0, -1, 0] : [0, 0, 1];
  const up = normalize(add(reference, scale(from, -dot(reference, from))));
  return { from, up };
}

const AXIS_WORDS: [string, string][] = [
  ["오른쪽(R)", "왼쪽(L)"],
  ["앞(A)", "뒤(P)"],
  ["아래(I)", "위(S)"],
];

/** 방향 벡터의 해부학 이름. 예: [−1, −1, 0] → "오른쪽(R)·앞(A)". */
export function directionName(direction: readonly number[]): string {
  return [2, 1, 0]
    .filter((axis) => Math.abs(direction[axis]) > 1e-6)
    .map((axis) => AXIS_WORDS[axis][direction[axis] > 0 ? 1 : 0])
    .join("·");
}

export type CubeCell = {
  key: string;
  direction: Vec3;
  points: [number, number][];
  kind: "face" | "edge" | "corner";
};

export type CubeFace = {
  label: string;
  name: string;
  normal: Vec3;
  center: [number, number];
  facing: number;
  cells: CubeCell[];
};

const BANDS: [number, number, number][] = [
  [-1, -0.56, -1],
  [-0.56, 0.56, 0],
  [0.56, 1, 1],
];

/**
 * 화면을 향한 큐브 면을 3×3 칸으로 나눈다. 가운데 칸은 면 방향, 가장자리 칸은 모서리(대각선) 방향,
 * 귀퉁이 칸은 꼭짓점 방향이다. 볼록한 큐브라 보이는 면끼리 겹치지 않는다.
 */
export function cubeFaces(basis: CameraBasis, radius: number): CubeFace[] {
  const faces: CubeFace[] = [];
  for (const face of CUBE_FACES) {
    const normal: Vec3 = [face.normal[0], face.normal[1], face.normal[2]];
    const facing = -dot(normal, basis.forward);
    if (facing <= 0.02) continue;
    const axis = normal.findIndex((value) => value !== 0);
    const [t1, t2] = [0, 1, 2]
      .filter((other) => other !== axis)
      .map((other) => {
        const t: Vec3 = [0, 0, 0];
        t[other] = 1;
        return t;
      });
    const at = (u: number, v: number): [number, number] => {
      const [x, y] = projectToScreen(add(add(normal, scale(t1, u)), scale(t2, v)), basis);
      return [x * radius, y * radius];
    };
    const cells: CubeCell[] = [];
    for (const [u0, u1, su] of BANDS) {
      for (const [v0, v1, sv] of BANDS) {
        const direction = add(add(normal, scale(t1, su)), scale(t2, sv));
        const zeros = Number(su === 0) + Number(sv === 0);
        cells.push({
          key: `${face.label}:${su}:${sv}`,
          direction,
          points: [at(u0, v0), at(u1, v0), at(u1, v1), at(u0, v1)],
          kind: zeros === 2 ? "face" : zeros === 1 ? "edge" : "corner",
        });
      }
    }
    const [cx, cy] = projectToScreen(normal, basis);
    faces.push({ label: face.label, name: face.name, normal, center: [cx * radius, cy * radius], facing, cells });
  }
  return faces.sort((a, b) => a.facing - b.facing);
}

/** 링 위 두 포인터 위치 사이의 화면 회전각(도). 시계 방향이 양수. */
export function ringDelta(center: [number, number], from: [number, number], to: [number, number]): number {
  const a0 = Math.atan2(from[1] - center[1], from[0] - center[0]);
  const a1 = Math.atan2(to[1] - center[1], to[0] - center[0]);
  let delta = ((a1 - a0) * 180) / Math.PI;
  if (delta > 180) delta -= 360;
  if (delta < -180) delta += 360;
  return delta;
}
