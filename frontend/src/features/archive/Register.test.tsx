import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, expect, it, vi } from "vitest";
import { Register } from "./Register";
import { ApiClient } from "../../shared/api";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});

it("blocks an oversized DICOM before parsing or any patient/study write and allows clearing the rejected selection", async () => {
  const fetch = vi.spyOn(globalThis, "fetch");
  const api = new ApiClient();
  api.setSession({
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "memory",
  });
  render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("환자 ID 발급 주체"), "SYNTHETIC");
  await user.type(screen.getByLabelText("환자 ID"), "SYN-001");
  await user.type(screen.getByLabelText("검사 UID / 식별자"), "2.25.1");
  const input = screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)");
  const file = new File(
    [new Uint8Array(20 * 1024 * 1024 + 1)],
    "oversized.dcm",
    { type: "application/dicom" },
  );
  await user.upload(input, file);
  expect(
    await screen.findByText("20 MB를 초과하는 파일은 업로드할 수 없습니다."),
  ).toBeVisible();
  expect(
    screen.getByRole("button", { name: "검사 및 선택한 원본 등록" }),
  ).toBeDisabled();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { files: [] } });
  expect(
    screen.getByRole("button", { name: "검사 및 선택한 원본 등록" }),
  ).toBeEnabled();
});
