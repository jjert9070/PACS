import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { PaneSourcePicker } from "../SourcePicker";
import { ApiClient } from "../api";
const study = { study_id: "s1", issuer: "H1", patient_id: "synthetic" };
const series = (id: string) => ({
  study_id: "s1",
  series_id: id,
  modality: "CT",
  body_region: "HEAD",
});
const instance = (id: string) => ({
  sop_uid: id,
  frame_count: 4,
  sop_class_uid: "ct",
  modality: "CT",
  body_region: "HEAD",
  original_key: "a".repeat(64) + ".dcm",
});
const json = (value: unknown) => new Response(JSON.stringify(value));
function mount() {
  const api = new ApiClient();
  api.setSession({
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "memory",
  });
  const onOpen = vi.fn();
  render(
    <PaneSourcePicker api={api} study={study} index={1} onOpen={onOpen} />,
  );
  return { onOpen, user: userEvent.setup() };
}
it("resets paging when changing series and opens only the selected instance", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path.includes("/a/instances"))
      return json({
        instances: [instance(path.includes("page_token") ? "a2" : "a1")],
        next_page_token: path.includes("page_token") ? "" : "a-next",
      });
    if (path.includes("/b/instances"))
      return json({ instances: [instance("b1")], next_page_token: "" });
    return json({ series: [series("a"), series("b")], next_page_token: "" });
  });
  const { onOpen, user } = mount();
  await screen.findByRole("option", { name: "CT · HEAD · …a" });
  await user.selectOptions(screen.getByLabelText("영상 2 시리즈"), "a");
  await screen.findByRole("option", { name: "1 · …a1 · 4프레임" });
  await user.click(
    screen.getByRole("button", { name: "영상 2 다음 원본 페이지" }),
  );
  await screen.findByRole("option", { name: "51 · …a2 · 4프레임" });
  await user.selectOptions(screen.getByLabelText("영상 2 시리즈"), "b");
  await screen.findByRole("option", { name: "1 · …b1 · 4프레임" });
  await user.selectOptions(screen.getByLabelText("영상 2 원본"), "b1");
  expect(onOpen).toHaveBeenCalledWith(series("b"), instance("b1"));
  expect(
    paths
      .filter((x) => x.includes("/b/instances"))
      .every((x) => !x.includes("a-next")),
  ).toBe(true);
});
it("ignores the old series response after switching to another series", async () => {
  let finish!: (response: Response) => void;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/a/instances"))
      return new Promise((resolve) => {
        finish = resolve;
      });
    if (path.includes("/b/instances"))
      return json({ instances: [instance("b1")] });
    return json({ series: [series("a"), series("b")] });
  });
  const { user } = mount();
  await screen.findByRole("option", { name: "CT · HEAD · …a" });
  await user.selectOptions(screen.getByLabelText("영상 2 시리즈"), "a");
  await waitFor(() => expect(finish).toBeTypeOf("function"));
  await user.selectOptions(screen.getByLabelText("영상 2 시리즈"), "b");
  await screen.findByRole("option", { name: "1 · …b1 · 4프레임" });
  await act(async () => {
    finish(json({ instances: [instance("obsolete")] }));
  });
  expect(screen.queryByRole("option", { name: /obsolete/ })).toBeNull();
  expect(
    screen.getByRole("option", { name: "1 · …b1 · 4프레임" }),
  ).toBeVisible();
});
