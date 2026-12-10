import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, expect, it, vi } from "vitest";
import { Administration } from "../features/admin/Administration";
import { ApiClient } from "../shared/api";
beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});
const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status });
function mount(tab: string, onResolved = vi.fn()) {
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "qa@example.com", id_token: "memory" });
  render(
    <Administration
      api={api}
      tab={tab}
      onClose={vi.fn()}
      onResolved={onResolved}
    />,
  );
  return userEvent.setup();
}
it("loads server roles, requires a reason and sends no client-claimed actor role", async () => {
  let changed: any;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/auth/me")) return json({ uid: "owner", role: "admin" });
    if (init?.method === "POST") {
      changed = JSON.parse(String(init.body));
      return json({ new_role: changed.new_role });
    }
    return json({
      caller_uid: "owner",
      caller_role: "admin",
      roles: [],
      valid_roles: ["admin", "reviewer", "viewer"],
    });
  });
  const user = mount("roles");
  const target = await screen.findByLabelText("대상 사용자 UID");
  await waitFor(() => expect(target).toBeEnabled());
  await user.type(target, "synthetic-target");
  await user.selectOptions(screen.getByLabelText("변경할 역할"), "reviewer");
  expect(
    screen.getByRole("button", { name: "변경 대상과 사유 검토" }),
  ).toBeDisabled();
  await user.type(screen.getByLabelText("변경 사유"), "synthetic test reason");
  await user.click(
    screen.getByRole("button", { name: "변경 대상과 사유 검토" }),
  );
  expect(changed).toBeUndefined();
  await user.click(
    screen.getByRole("button", { name: "검토한 역할 변경 요청" }),
  );
  await waitFor(() =>
    expect(changed).toEqual({
      target_uid: "synthetic-target",
      new_role: "reviewer",
      reason: "synthetic test reason",
    }),
  );
  expect(changed).not.toHaveProperty("actor_role");
});
it("keeps a viewer non-admin when protected role lookup is denied", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input).endsWith("/auth/me")
      ? json({ uid: "owner", role: "viewer" })
      : json({ detail: "permission denied" }, 403),
  );
  mount("roles");
  await screen.findByRole("alert");
  expect(screen.getByLabelText("대상 사용자 UID")).toBeDisabled();
  expect(screen.getByText(/서버가 관리자 역할을 확인한 계정/)).toBeVisible();
});
it("separates pending holds from history and never marks an incomplete retry as resolved", async () => {
  const resolved = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (init?.method === "POST")
      return json({
        completed: false,
        status: "failed",
        stage: "link",
        error_code: "permission_denied",
        message: "not linked",
      });
    return json({
      pending_holds: [
        {
          sop_uid: "pending-sop",
          study_id: "s1",
          issuer: "H1",
          patient_id: "synthetic",
          series_uid: "se1",
          original_key: "a".repeat(64) + ".dcm",
          state: "permission_denied",
          before_status: "on_hold",
        },
      ],
      resolutions: [
        {
          resolution_id: "old-resolution",
          sop_uid: "resolved-sop",
          action: "approve",
        },
      ],
    });
  });
  const user = mount("holds", resolved);
  await screen.findByText("Study s1", { exact: false });
  expect(
    screen.getByRole("heading", { name: "미해결 보류 / 충돌 · 현재 1건" }),
  ).toBeVisible();
  expect(
    screen.getByRole("heading", { name: "해결 완료 이력 · 현재 1건" }),
  ).toBeVisible();
  await user.click(screen.getByRole("button", { name: "원본 재연결 재시도" }));
  await screen.findByText(/재시도 미완료/);
  expect(resolved).not.toHaveBeenCalled();
});
