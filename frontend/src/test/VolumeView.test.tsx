import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../shared/api";
import type { DicomSource } from "../entities";
import { VolumeView } from "../features/viewer-3d/VolumeView";

const source = {
  hash: "synthetic-volume",
  study: { study_id: "1.2.3", issuer: "SYNTHETIC", patient_id: "P1" },
  series: { series_id: "1.2.4" },
} as DicomSource;

it("keeps the server 2D view available and shows the actual volume error", async () => {
  const api = new ApiClient();
  vi.spyOn(api, "get").mockResolvedValue({ instances: [] });
  const post = vi.spyOn(api, "post").mockImplementation(async (path) => {
    if (path.endsWith("/vtk-bundle")) {
      throw new ApiError(422, "볼륨 값이 float32 범위를 벗어납니다.");
    }
    return { png_b64: "AA==", derivation: {} };
  });
  render(<VolumeView source={source} api={api} onError={vi.fn()} />);

  expect(await screen.findByRole("alert")).toHaveTextContent("float32 범위");
  expect(screen.getByRole("alert")).not.toHaveTextContent("2장 이상");
  await screen.findByRole("img", { name: /axial orthogonal/ });

  await userEvent.setup().click(screen.getByRole("button", { name: "WebGL 2 다시 시도" }));
  await waitFor(() => expect(post.mock.calls.filter(([path]) => path.endsWith("/vtk-bundle"))).toHaveLength(2));
  await screen.findByRole("img", { name: /axial orthogonal/ });
});

it("reports a server 2D error separately and clears it on a successful retry", async () => {
  const api = new ApiClient();
  vi.spyOn(api, "get").mockResolvedValue({ instances: [] });
  let fallbackCalls = 0;
  vi.spyOn(api, "post").mockImplementation(async (path) => {
    if (path.endsWith("/vtk-bundle")) throw new ApiError(503);
    if (++fallbackCalls === 1) throw new ApiError(422, "단면 인덱스가 범위를 벗어납니다.");
    return { png_b64: "AA==", derivation: {} };
  });
  render(<VolumeView source={source} api={api} onError={vi.fn()} />);

  await screen.findByText(/2D MPR: 단면 인덱스/);
  await userEvent.setup().click(screen.getByRole("button", { name: "단면 다시 요청" }));
  await screen.findByRole("img", { name: /axial orthogonal/ });
  expect(screen.queryByText(/2D MPR: 단면 인덱스/)).not.toBeInTheDocument();
});
