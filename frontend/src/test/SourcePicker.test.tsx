import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { PaneSourcePicker } from "../features/viewer-2d/SourcePicker";
import { ApiClient } from "../shared/api";
import type { DicomSource } from "../entities";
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
  const picker = (source?: DicomSource) => (
    <PaneSourcePicker api={api} study={study} index={1} onOpen={onOpen} source={source} />
  );
  const view = render(picker());
  return { onOpen, showSource: (source: DicomSource) => view.rerender(picker(source)), user: userEvent.setup() };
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
it("keeps the second page and its selected original when it opens", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/a/instances")) {
      const second = path.includes("page_token");
      return json({
        instances: [instance(second ? "a2" : "a1")],
        next_page_token: second ? "" : "a-next",
      });
    }
    return json({ series: [series("a")] });
  });
  const { onOpen, showSource, user } = mount();
  await screen.findByRole("option", { name: "CT · HEAD · …a" });
  await user.selectOptions(screen.getByLabelText("영상 2 시리즈"), "a");
  await screen.findByRole("option", { name: /a1/ });
  await user.click(screen.getByRole("button", { name: "영상 2 다음 원본 페이지" }));
  await screen.findByRole("option", { name: /51.*a2/ });
  await user.selectOptions(screen.getByLabelText("영상 2 원본"), "a2");
  expect(onOpen).toHaveBeenCalledWith(series("a"), instance("a2"));
  showSource({ series: series("a"), instance: instance("a2") } as DicomSource);
  expect(screen.getByLabelText("영상 2 원본")).toHaveValue("a2");
  expect(screen.getByRole("button", { name: "영상 2 이전 원본 페이지" })).toBeEnabled();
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

it("shows the displayed original outside the loaded page and keeps the picker on that page", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/a/instances")) {
      const second = path.includes("page_token");
      return json({
        instances: [instance(second ? "a2" : "a1")],
        next_page_token: second ? "" : "a-next",
      });
    }
    if (path.includes("/b/instances")) return json({ instances: [instance("b1")] });
    return json({ series: [series("a"), series("b")] });
  });
  const { onOpen, showSource, user } = mount();
  showSource({ series: series("a"), instance: instance("a2") } as DicomSource);
  await screen.findByRole("option", { name: "1 · …a1 · 4프레임" });
  const picker = screen.getByLabelText("영상 2 원본");
  expect(picker).toHaveValue("a2");
  expect(screen.getByRole("option", { name: "현재 원본 · …a2 · 4프레임" })).toBeVisible();
  expect(onOpen).not.toHaveBeenCalled();

  await user.click(screen.getByRole("button", { name: "영상 2 다음 원본 페이지" }));
  await screen.findByRole("option", { name: "51 · …a2 · 4프레임" });
  expect(picker).toHaveValue("a2");
  expect(screen.queryByRole("option", { name: /현재 원본/ })).not.toBeInTheDocument();

  await user.selectOptions(screen.getByLabelText("영상 2 시리즈"), "b");
  await screen.findByRole("option", { name: "1 · …b1 · 4프레임" });
  expect(picker).toHaveValue("");
  expect(onOpen).not.toHaveBeenCalled();
});
