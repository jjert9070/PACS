import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { Worklist } from "./Worklist";
import { ApiClient } from "../../shared/api";
const row = { issuer: "HOSP-A", patient_id: "SYN-1", study_id: "study-new" };
function mount() {
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "qa@example.com", id_token: "memory" });
  render(
    <Worklist
      api={api}
      onStudy={vi.fn()}
      onUpload={vi.fn()}
      onArchive={vi.fn()}
      onAdmin={vi.fn()}
    />,
  );
  return userEvent.setup();
}
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });
it("distinguishes a failed query from an empty page with more results", async () => {
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValue(json({ detail: "unavailable" }, 503));
  const user = mount();
  await screen.findByRole("heading", { name: "목록 조회 실패" });
  expect(
    screen.queryByRole("heading", { name: "현재 페이지 검색 결과 0건" }),
  ).toBeNull();
  fetch.mockResolvedValue(json({ studies: [], next_page_token: "next" }));
  await user.click(screen.getByRole("button", { name: "다시 시도" }));
  await screen.findByRole("heading", { name: "현재 페이지 검색 결과 0건" });
  expect(screen.getByRole("button", { name: "다음 페이지" })).toBeEnabled();
});
it("ignores a previous search response after filters change", async () => {
  let complete!: (r: Response) => void;
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockImplementationOnce(
      () => new Promise((resolve) => (complete = resolve)),
    );
  const user = mount();
  fetch.mockResolvedValue(json({ studies: [row], next_page_token: "" }));
  await user.type(screen.getByLabelText("검사 ID", { exact: true }), "new");
  await user.click(screen.getByRole("button", { name: "검색" }));
  await screen.findByText("study-new");
  await act(async () => {
    complete(
      json({
        studies: [{ ...row, study_id: "old-response" }],
        next_page_token: "old-cursor",
      }),
    );
  });
  expect(screen.queryByText("old-response")).toBeNull();
  expect(screen.getByRole("button", { name: "다음 페이지" })).toBeDisabled();
});
it("binds selected patients to exact issuer and ID even when server search returns partial matches", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input).includes("/patients")
      ? json({
          patients: [{ issuer: "HOSP-A", patient_id: "SYN-1" }],
          next_page_token: "",
        })
      : json({
          studies: [
            row,
            { ...row, issuer: "HOSP-B", study_id: "other-issuer" },
            { ...row, patient_id: "SYN-10", study_id: "partial-id" },
          ],
          next_page_token: "",
        }),
  );
  const user = mount();
  await screen.findByText("partial-id");
  await user.click(screen.getByText("가상 환자 목록에서 선택"));
  await user.click(
    await screen.findByRole("button", { name: "SYN-1 · HOSP-A" }),
  );
  await screen.findByText("study-new");
  expect(screen.queryByText("partial-id")).toBeNull();
  expect(screen.queryByText("other-issuer")).toBeNull();
});
