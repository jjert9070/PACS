import { readFileSync } from "node:fs";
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

it("resumes a DICOM upload at the failed file without sending completed originals again", async () => {
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "synthetic@example.com", id_token: "memory" });
  const uploaded: string[] = [];
  let registrations = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (!String(input).endsWith("/instances")) {
      registrations++;
      return Response.json({});
    }
    const file = (init?.body as FormData).get("file") as File;
    uploaded.push(file.name);
    if (uploaded.length === 2) {
      return Response.json({ detail: "synthetic limit" }, { status: 429 });
    }
    return Response.json({ completed: true });
  });
  render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} />);
  const fixture = Uint8Array.from(readFileSync("../samples/dicom/ct_phantom.dcm"));
  const files = ["first.dcm", "second.dcm", "third.dcm"].map((name) => {
    const file = new File([fixture], name, { type: "application/dicom" });
    Object.defineProperty(file, "arrayBuffer", { value: async () => fixture.buffer });
    return file;
  });
  const user = userEvent.setup();
  await user.upload(screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)"), files);
  await screen.findByText("3개 DICOM 파일이 선택되었습니다.");
  await user.click(screen.getByRole("button", { name: "검사 및 선택한 원본 등록" }));
  await user.click(await screen.findByRole("button", { name: "실패한 파일부터 이어서 등록" }));
  expect(await screen.findByText("환자·검사와 원본 3장 일괄 등록 완료")).toBeVisible();
  expect(uploaded).toEqual(["first.dcm", "second.dcm", "second.dcm", "third.dcm"]);
  expect(registrations).toBe(2);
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

it("reports a missing DICOM issuer before writing patient or study records", async () => {
  const fetch = vi.spyOn(globalThis, "fetch");
  render(<Register api={new ApiClient()} onClose={vi.fn()} onDone={vi.fn()} />);
  const fixture = Uint8Array.from(readFileSync("../samples/dicom/missing_issuer.dcm"));
  const file = new File([fixture], "missing-issuer.dcm", { type: "application/dicom" });
  Object.defineProperty(file, "arrayBuffer", { value: async () => fixture.buffer });
  await userEvent.setup().upload(screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)"), file);
  expect(await screen.findByText(/DICOM 헤더에 환자 ID 또는 발급 주체가 없습니다/)).toBeVisible();
  expect(screen.getByRole("button", { name: "검사 및 선택한 원본 등록" })).toBeDisabled();
  expect(fetch).not.toHaveBeenCalled();
});
