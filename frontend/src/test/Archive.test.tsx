import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, expect, it, vi } from "vitest";
import { Archive, DicomwebStatus } from "../StorageDialogs";
import { PendingQueue } from "../features/worklist/Worklist";
import { ApiClient } from "../api";
import { readSource } from "../features/dicom/dicom";
vi.mock("../features/dicom/dicom", () => ({
  readSource: vi.fn(async (blob, study, series, instance) => ({
    blob,
    study,
    series,
    instance,
    hash: "a".repeat(64),
  })),
}));
beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
function client() {
  const api = new ApiClient();
  api.setSession({
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "memory",
  });
  return api;
}
async function archiveFlow(mismatch = false, conflictOn?: string) {
  const calls: { path: string; init?: RequestInit }[] = [];
  const digest = "a".repeat(64),
    onOpen = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push({ path, init });
    if (conflictOn && path.includes(conflictOn))
      return json({ detail: "synthetic conflict" }, 409);
    if (path.endsWith("/dicomweb/status"))
      return json({ tcp: { ok: true }, service: { ok: true }, ready: true });
    if (path.endsWith("/raw"))
      return new Response("DICOM", {
        headers: { "X-PACS-Source-SHA256": mismatch ? "b".repeat(64) : digest },
      });
    if (path.includes("/import?"))
      return json({
        completed: true,
        status: "saved",
        original_key: digest + ".dcm",
        sha256: digest,
      });
    if (init?.method === "POST") return json({ status: "saved" });
    if (path.includes("/instances"))
      return json({
        instances: [
          {
            sop_uid: "sop1",
            sop_class_uid: "class1",
            number_of_frames: "1",
          },
        ],
      });
    if (path.includes("/series"))
      return json({ series: [{ series_uid: "series1", modality: "CT" }] });
    return json({
      studies: [
        {
          study_uid: "study1",
          patient_id: "synthetic1",
          study_date: "",
          modalities: "CT",
        },
      ],
    });
  });
  render(
    <Archive
      api={client()}
      onClose={vi.fn()}
      onImported={vi.fn()}
      onOpen={onOpen}
    />,
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "하위 목록 열기" }),
  );
  await user.type(screen.getByLabelText("가져올 환자 ID 발급 주체"), "ISSUER1");
  await user.click(
    await screen.findByRole("button", { name: "하위 목록 열기" }),
  );
  await user.click(
    await screen.findByRole("button", {
      name: "내 저장소로 가져와 WADO 원본 열기",
    }),
  );
  return { calls, onOpen };
}
it("imports with explicit patient identity and opens authenticated, hash-matched WADO bytes", async () => {
  const { calls, onOpen } = await archiveFlow();
  await waitFor(() => expect(onOpen).toHaveBeenCalledOnce());
  const imported = calls.find((x) => x.path.includes("/import?"))!;
  expect(imported.path).toContain("issuer=ISSUER1");
  expect(imported.path).toContain("patient_id=synthetic1");
  const raw = calls.find((x) => x.path.endsWith("/raw"))!;
  expect(new Headers(raw.init?.headers).get("Authorization")).toBe(
    "Bearer memory",
  );
  expect(readSource).toHaveBeenCalledWith(
    expect.any(Blob),
    { issuer: "ISSUER1", patient_id: "synthetic1", study_id: "study1" },
    expect.objectContaining({ series_id: "series1" }),
    expect.objectContaining({ sop_uid: "sop1" }),
    "a".repeat(64),
  );
});
it("rejects a WADO hash different from the imported C original", async () => {
  const { onOpen } = await archiveFlow(true);
  expect(await screen.findByRole("alert")).toHaveTextContent("해시가 다릅니다");
  expect(onOpen).not.toHaveBeenCalled();
});
it.each([
  ["/api/v1/patients", "환자 등록"],
  ["/api/v1/studies", "검사 연결"],
  ["/import?", "원본 가져오기"],
  ["/raw", "WADO 원본 열기"],
])("identifies the archive step when %s returns 409", async (path, step) => {
  const { onOpen } = await archiveFlow(false, path);
  expect(await screen.findByRole("alert")).toHaveTextContent(`${step} 단계`);
  expect(onOpen).not.toHaveBeenCalled();
});

it("never presents a failed pending queue query as zero holds", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    json({ detail: "unavailable" }, 503),
  );
  render(<PendingQueue api={client()} onOpen={vi.fn()} />);
  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: "보류 큐 새로고침" }));
  await screen.findByRole("alert");
  expect(screen.queryByText("미해결 보류 0건")).toBeNull();
});

it("distinguishes successful TCP connection from failed QIDO service", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    json({ tcp: { ok: true }, service: { ok: false }, ready: false }),
  );
  render(<DicomwebStatus api={client()} />);
  expect(
    await screen.findByText(/TCP 연결: 정상 · QIDO 서비스: 실패/),
  ).toHaveTextContent("연결 확인 필요");
});
