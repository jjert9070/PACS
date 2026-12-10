import { describe, expect, it } from "vitest";
import {
  cameraBasis,
  cubeFaces,
  directionName,
  projectToScreen,
  ringDelta,
  viewForDirection,
} from "../features/viewer-3d/cubeOrientation";

// LPS 월드: +X 왼쪽, +Y 뒤, +Z 위. 카메라 위치 = 초점 + from, 투영 방향 = −from.
const basisFrom = (direction: number[]) => {
  const { from, up } = viewForDirection(direction);
  return cameraBasis(from.map((v) => -v), up);
};
const labelSide = (basis: ReturnType<typeof cameraBasis>, label: string) => {
  const face = cubeFaces(basis, 10).find((f) => f.label === label);
  return face ? face.center : null;
};

describe("방향 큐브", () => {
  it("앞(A)에서 보면 환자 왼쪽(L)이 화면 오른쪽, 위(S)가 화면 위에 온다", () => {
    const basis = basisFrom([0, -1, 0]);
    const front = cubeFaces(basis, 10);
    expect(front.map((f) => f.label)).toEqual(["A"]);
    expect(projectToScreen([1, 0, 0], basis)[0]).toBeGreaterThan(0.99);
    expect(projectToScreen([0, 0, 1], basis)[1]).toBeLessThan(-0.99);
  });

  it("뒤(P)에서 보면 환자 왼쪽(L)이 화면 왼쪽에 온다", () => {
    const basis = basisFrom([0, 1, 0]);
    expect(projectToScreen([1, 0, 0], basis)[0]).toBeLessThan(-0.99);
  });

  it("위(S)에서 내려다보면 앞(A)이 화면 위, 왼쪽(L)이 화면 왼쪽이다", () => {
    // 머리 위에서 발 쪽으로 내려다보는 실제 시점이다. 발 쪽에서 올려다보는 영상의학 Axial 표기와는 좌우가 반대다.
    const basis = basisFrom([0, 0, 1]);
    expect(projectToScreen([0, -1, 0], basis)[1]).toBeLessThan(-0.99);
    expect(projectToScreen([1, 0, 0], basis)[0]).toBeLessThan(-0.99);
    // 아래(I)에서 올려다보면 Axial 단면 표기처럼 왼쪽(L)이 화면 오른쪽이다.
    const below = basisFrom([0, 0, -1]);
    expect(projectToScreen([1, 0, 0], below)[0]).toBeGreaterThan(0.99);
  });

  it("모서리와 꼭짓점 칸은 대각선 시점을 주고, 세 면이 보인다", () => {
    const basis = basisFrom([-1, -1, 1]);
    const faces = cubeFaces(basis, 10);
    expect(faces.map((f) => f.label).sort()).toEqual(["A", "R", "S"]);
    const corner = faces.flatMap((f) => f.cells).find((c) => c.kind === "corner" && c.direction.join() === "-1,-1,1");
    expect(corner).toBeTruthy();
    expect(directionName([-1, -1, 0])).toBe("앞(A)·오른쪽(R)");
    expect(directionName([1, 0, 1])).toBe("위(S)·왼쪽(L)");
    // R은 화면 왼쪽, A는 아래쪽 앞, S는 위쪽에 놓인다.
    expect(labelSide(basis, "R")![0]).toBeLessThan(0);
    expect(labelSide(basis, "S")![1]).toBeLessThan(0);
  });

  it("링 회전각은 시계 방향이 양수이고 ±180° 경계를 넘지 않는다", () => {
    expect(ringDelta([0, 0], [1, 0], [0, 1])).toBeCloseTo(90);
    expect(ringDelta([0, 0], [-1, 0.01], [-1, -0.01])).toBeCloseTo(1.15, 1);
  });
});
