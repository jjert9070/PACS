import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import {
  cameraBasis,
  cubeFaces,
  directionName,
  ringDelta,
  type CameraBasis,
} from "./cubeOrientation";
import type { Vec3 } from "../../shared/lib/geometry3d";

const SIZE = 112;
const CENTER = SIZE / 2;
const CUBE_RADIUS = 22;
const RING_RADIUS = 47;

/**
 * 3D 화면 오른쪽 위의 방향 큐브와 회전 링.
 * 면은 정면 시점, 모서리와 꼭짓점 칸은 대각선 시점으로 바꾸고, 링을 끌면 화면 축을 중심으로 돌린다.
 * 카메라가 바뀔 때마다(마우스 회전, 확대, 링, 큐브 클릭) 다시 그린다.
 */
export function OrientationCube({
  camera,
  approximate = false,
  onView,
  onRoll,
}: {
  camera: any | null;
  approximate?: boolean;
  onView: (direction: Vec3) => void;
  onRoll: (degrees: number) => void;
}) {
  const [basis, setBasis] = useState<CameraBasis | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const ringDrag = useRef<{ pointer: number; last: [number, number] } | null>(null);

  useEffect(() => {
    if (!camera) {
      setBasis(null);
      return;
    }
    let frame = 0;
    const read = () => {
      frame = 0;
      setBasis(cameraBasis(camera.getDirectionOfProjection(), camera.getViewUp()));
    };
    read();
    const subscription = camera.onModified?.(() => {
      if (!frame) frame = requestAnimationFrame(read);
    });
    return () => {
      cancelAnimationFrame(frame);
      subscription?.unsubscribe?.();
    };
  }, [camera]);

  if (!basis) return null;

  const local = (e: PointerEvent): [number, number] => {
    const box = svgRef.current?.getBoundingClientRect();
    if (!box?.width || !box.height) return [CENTER, CENTER];
    return [((e.clientX - box.left) * SIZE) / box.width, ((e.clientY - box.top) * SIZE) / box.height];
  };
  const activate = (direction: Vec3) => (e: KeyboardEvent) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    e.stopPropagation();
    onView(direction);
  };
  const faces = cubeFaces(basis, CUBE_RADIUS);

  return (
    <div
      className={`orientation-cube ${approximate ? "approximate" : ""}`}
      title={approximate
        ? "참고용 좌표: 시리즈 방향 정보가 확인되지 않아 방향 글자는 추정값입니다."
        : "면: 정면 보기 · 모서리/꼭짓점: 대각선 보기 · 바깥 링 끌기: 화면 축 회전"}
      onPointerDown={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
      onWheel={(e) => e.stopPropagation()}
    >
      <svg
        ref={svgRef}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        role="group"
        aria-label="3D 방향 큐브와 회전 링"
        data-camera-right={basis.right.map((v) => v.toFixed(3)).join(",")}
        data-camera-up={basis.up.map((v) => v.toFixed(3)).join(",")}
      >
        <circle
          className="orientation-ring"
          cx={CENTER}
          cy={CENTER}
          r={RING_RADIUS}
          role="slider"
          aria-label="3D 화면 축 회전 링"
          aria-valuetext="끌어서 회전"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
            e.preventDefault();
            e.stopPropagation();
            onRoll(e.key === "ArrowRight" ? 15 : -15);
          }}
          onPointerDown={(e) => {
            if (e.button !== 0) return;
            ringDrag.current = { pointer: e.pointerId, last: local(e) };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            const drag = ringDrag.current;
            if (!drag || drag.pointer !== e.pointerId) return;
            const next = local(e);
            const delta = ringDelta([CENTER, CENTER], drag.last, next);
            drag.last = next;
            if (Math.abs(delta) > 0.01) onRoll(delta);
          }}
          onPointerUp={() => {
            ringDrag.current = null;
          }}
          onLostPointerCapture={() => {
            ringDrag.current = null;
          }}
        />
        <g transform={`translate(${CENTER} ${CENTER})`}>
          {faces.map((face) => (
            <g key={face.label} className="orientation-face" data-face={face.label}>
              {face.cells.map((cell) => {
                const name = directionName(cell.direction);
                return (
                  <polygon
                    key={cell.key}
                    className={`cube-cell cube-${cell.kind}`}
                    points={cell.points.map((p) => p.join(",")).join(" ")}
                    role="button"
                    tabIndex={cell.kind === "face" ? 0 : -1}
                    aria-label={`${name}에서 보기`}
                    onClick={() => onView(cell.direction)}
                    onKeyDown={activate(cell.direction)}
                  >
                    <title>{`${name}에서 보기`}</title>
                  </polygon>
                );
              })}
              {face.facing > 0.3 && (
                <text
                  className="orientation-label"
                  data-label={face.label}
                  x={face.center[0]}
                  y={face.center[1]}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={8 + 6 * face.facing}
                >
                  {face.label}
                </text>
              )}
            </g>
          ))}
        </g>
      </svg>
    </div>
  );
}
