import { useState } from "react";
import { geometryFor } from "../../entities/report";
import type { Geometry, SourceRef } from "../../entities";

export function GeometryEntry({
  source,
  onGeometry,
}: {
  source: SourceRef;
  onGeometry: (geometry: Geometry, profile: boolean) => void;
}) {
  const [kind, setKind] = useState<"line" | "rectangle" | "profile">("line"),
    [points, setPoints] = useState([
      0,
      0,
      Math.min(1, source.width - 1),
      Math.min(1, source.height - 1),
    ]),
    [error, setError] = useState("");
  return (
    <details>
      <summary>키보드로 원본 좌표 입력</summary>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          try {
            onGeometry(
              geometryFor(
                kind,
                [points[0], points[1]],
                [points[2], points[3]],
                source,
              ),
              kind === "profile",
            );
            setError("");
          } catch (error) {
            setError((error as Error).message);
          }
        }}
      >
        <label>
          계측 종류
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value as typeof kind)}
          >
            <option value="line">길이</option>
            <option value="rectangle">사각형 ROI</option>
            <option value="profile">선 프로파일</option>
          </select>
        </label>
        <div className="coordinate-inputs">
          {["시작 X", "시작 Y", "끝 X", "끝 Y"].map((label, index) => (
            <label key={label}>
              {label}
              <input
                type="number"
                required
                step={1}
                min={0}
                max={index % 2 ? source.height - 1 : source.width - 1}
                value={points[index]}
                onChange={(e) =>
                  setPoints((old) =>
                    old.map((v, i) =>
                      i === index ? Number(e.target.value) : v,
                    ),
                  )
                }
              />
            </label>
          ))}
        </div>
        <p className="hint">
          0부터 시작하는 원본 픽셀 좌표입니다. 사각형은 마지막 픽셀까지
          포함합니다.
        </p>
        <button>서버에서 계측 / 프로파일 계산</button>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </form>
    </details>
  );
}
