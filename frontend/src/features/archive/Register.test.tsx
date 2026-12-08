import { readFileSync } from "node:fs";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, expect, it, vi } from "vitest";
import { Register } from "./Register";
import { ApiClient, ApiError } from "../../shared/api";
import dicomParser from "dicom-parser";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});

function originals(count: number) {
  const bytes = Uint8Array.from(readFileSync("../samples/dicom/ct_phantom.dcm"));
  const field = dicomParser.parseDicom(bytes).elements.x00080018;
  return Array.from({ length: count }, (_, index) => {
    const original = bytes.slice();
    const suffix = String(index + 1000);
    const end = field.dataOffset + field.length - Number(bytes[field.dataOffset + field.length - 1] === 0);
    original.set(new TextEncoder().encode(suffix), end - suffix.length);
    const file = new File([original], `${index + 1}.dcm`, { type: "application/dicom" });
    Object.defineProperty(file, "arrayBuffer", { value: async () => original.buffer });
    return { file, uid: dicomParser.parseDicom(original).string("x00080018")! };
  });
}

it("automatically retries only the rate-limited file after the requested wait", async () => {
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "synthetic@example.com", id_token: "memory" });
  const uploaded: string[] = [];
  const files = originals(3);
  const received: string[] = [];
  let registrations = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (path) => {
    if (String(path).includes("/import-manifest")) return Response.json({ total: 3, received });
    registrations++;
    return Response.json({});
  });
  let updateTransfer!: (percent: number) => void;
  let finishUpload!: () => void;
  vi.spyOn(api, "upload").mockImplementation(async (_path, form, progress) => {
    const file = form.get("file") as File;
    uploaded.push(file.name);
    if (uploaded.length === 1) {
      updateTransfer = progress!;
      await new Promise<void>((resolve) => { finishUpload = resolve; });
    }
    if (uploaded.length === 2) throw new ApiError(429, null, "1");
    received.push(files.find((item) => item.file.name === file.name)!.uid);
    return { completed: true } as never;
  });
  render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} windowSize={1} />);
  const user = userEvent.setup();
  await user.upload(screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)"), files.map(({ file }) => file));
  await screen.findByText("3개 DICOM 파일이 선택되었습니다.");
  await user.click(screen.getByRole("button", { name: "검사 및 선택한 원본 등록" }));
  expect(screen.getByRole("button", { name: "대화 상자 닫기" })).toBeDisabled();
  act(() => updateTransfer(36));
  expect(screen.getByRole("progressbar")).toHaveValue(36);
  expect(screen.getByText(/파일 1\/3.*전송 중 36%/)).toBeVisible();
  act(() => updateTransfer(100));
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(screen.getByText(/서버에서 DICOM을 검증하고 저장하는 중/)).toBeVisible();
  act(finishUpload);
  expect(await screen.findByText(/1초 뒤 이 파일부터 자동으로 이어서 등록합니다/)).toBeVisible();
  expect(screen.getByRole("button", { name: "대화 상자 닫기" })).toBeDisabled();
  expect(await screen.findByText("환자·검사와 원본 3장 일괄 등록 완료", {}, { timeout: 3000 })).toBeVisible();
  expect(uploaded).toEqual(["1.dcm", "2.dcm", "2.dcm", "3.dcm"]);
  expect(registrations).toBe(2);
});

it("continues a 510-file import after remount and skips the first 27 confirmed originals", async () => {
  const files = originals(510);
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "synthetic@example.com", id_token: "memory" });
  let saved: string[] = [];
  vi.spyOn(api, "post").mockImplementation(async (path) => (
    path.endsWith("/import-manifest") ? { total: 510, received: saved } : {}
  ) as never);
  vi.spyOn(api, "get").mockImplementation(async () => ({ total: 510, received: saved }) as never);
  const sent: string[] = [];
  let disconnected = false;
  vi.spyOn(api, "upload").mockImplementation(async (_path, form) => {
    const name = (form.get("file") as File).name;
    sent.push(name);
    saved = [...saved, files[Number(name.split(".")[0]) - 1].uid];
    if (saved.length === 27 && !disconnected) {
      disconnected = true;
      throw new ApiError(0);
    }
    return { completed: true } as never;
  });
  const user = userEvent.setup();
  async function selectAndStart() {
    await user.upload(screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)"), files.map(({ file }) => file));
    await screen.findByText("510개 DICOM 파일이 선택되었습니다.", {}, { timeout: 8000 });
    await user.click(screen.getByRole("button", { name: "검사 및 선택한 원본 등록" }));
  }
  const first = render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} windowSize={1} />);
  await selectAndStart();
  expect(await screen.findByText(/연결 상태를 확인하고 다시 시도/)).toBeVisible();
  expect(saved).toHaveLength(27);
  first.unmount();
  render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} windowSize={1} />);
  await selectAndStart();
  expect(await screen.findByText("510/510개 원본 저장")).toBeVisible();
  expect(sent).toEqual(files.map(({ file }) => file.name));
}, 20000);

it("rejects files from different studies before saving a manifest", async () => {
  const api = new ApiClient();
  const post = vi.spyOn(api, "post");
  render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} />);
  const bytes = Uint8Array.from(readFileSync("../samples/dicom/mr_phantom.dcm"));
  const mr = new File([bytes], "mr.dcm", { type: "application/dicom" });
  Object.defineProperty(mr, "arrayBuffer", { value: async () => bytes.buffer });
  await userEvent.setup().upload(screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)"), [originals(1)[0].file, mr]);
  expect(await screen.findByText(/같은 환자, 검사, 시리즈/)).toBeVisible();
  expect(screen.getByRole("button", { name: "검사 및 선택한 원본 등록" })).toBeDisabled();
  expect(post).not.toHaveBeenCalled();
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

it("uploads multiple DICOM slices concurrently with adaptive Selective Repeat (initial W=4) and retransmits only the failed slice", async () => {
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "synthetic@example.com", id_token: "memory" });
  const files = originals(6);
  const received: string[] = [];
  vi.spyOn(api, "post").mockImplementation(async (path) => (
    path.endsWith("/import-manifest") ? { total: 6, received } : {}
  ) as never);
  vi.spyOn(api, "get").mockImplementation(async () => ({ total: 6, received }) as never);

  let active = 0;
  let maxActive = 0;
  const attempts: Record<string, number> = {};
  vi.spyOn(api, "upload").mockImplementation(async (_path, form) => {
    const file = form.get("file") as File;
    active++;
    maxActive = Math.max(maxActive, active);
    attempts[file.name] = (attempts[file.name] ?? 0) + 1;
    await new Promise((r) => setTimeout(r, 15));
    active--;
    if (file.name === "2.dcm" && attempts[file.name] === 1) {
      throw new ApiError(503);
    }
    const match = files.find((item) => item.file.name === file.name)!;
    received.push(match.uid);
    return { completed: true } as never;
  });

  render(<Register api={api} onClose={vi.fn()} onDone={vi.fn()} />);
  const user = userEvent.setup();
  await user.upload(
    screen.getByLabelText("DICOM 원본 (.dcm, 최대 20 MB)"),
    files.map(({ file }) => file),
  );
  await screen.findByText("6개 DICOM 파일이 선택되었습니다.");
  await user.click(screen.getByRole("button", { name: "검사 및 선택한 원본 등록" }));
  expect(await screen.findByText("환자·검사와 원본 6장 일괄 등록 완료", {}, { timeout: 5000 })).toBeVisible();
  expect(maxActive).toBe(4);
  expect(attempts).toEqual({
    "1.dcm": 1,
    "2.dcm": 2,
    "3.dcm": 1,
    "4.dcm": 1,
    "5.dcm": 1,
    "6.dcm": 1,
  });
});
