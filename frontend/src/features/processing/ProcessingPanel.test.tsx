import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { ApiClient } from "../../shared/api";
import {
  acceptReview,
  assertFrameContext,
  newFrame,
  reportRequest,
  reviewDirty,
  reviewRequest,
} from "../../entities/report";
import { ProcessingPanel } from "./ProcessingPanel";
import type {
  FrameContext,
  FrameDraft,
  ReviewDraft,
  ReviewSnapshot,
  RoiEvaluation,
  SourceRef,
} from "../../entities";

const ref: SourceRef = {
  schema: "pacs_source_ref_v1",
  owner_uid: "owner",
  project_id: "project",
  patient_issuer: "QA-HOSP",
  patient_id: "synthetic",
  study_id: "study1",
  series_id: "series1",
  object_id: "sop1",
  source_id: "a".repeat(64),
  file_format: "DICOM",
  frame_index: 0,
  width: 17,
  height: 11,
  coordinate_space: "exif_transposed_original_pixels_v1",
};
const context: FrameContext = {
  source_ref: ref,
  frame_count: 1,
  frame_index: 0,
  window_center: 40,
  window_width: 400,
  modality: "CT",
  calibration: { source_id: ref.source_id, status: "verified" },
  display_mapping: {
    source_id: ref.source_id,
    display_mapping: { version: "B canonical", center: 40, width: 400 },
  },
};
const stats = {
  source_id: ref.source_id,
  bounds: [0, 0, 17, 11],
  width: 17,
  height: 11,
  original: { mean: 100, population_variance: 12, pixel_count: 187 },
  result: { mean: 101, population_variance: 10, pixel_count: 187 },
  coordinate_system: ref.coordinate_space,
};
const evaluation: RoiEvaluation = {
  source_ref: ref,
  display_mapping: context.display_mapping,
  roi: [0, 0, 17, 11],
  roi_statistics: stats,
  processing: {
    source_id: ref.source_id,
    algorithm_id: "gaussian_blur",
    algorithm_version: "2.0.0",
    parameters: { radius: 1 },
    roi: [0, 0, 17, 11],
    statistics: stats,
    environment: {
      schema: "b_processing_environment_v1",
      libraries: { numpy: "server-version" },
    },
  },
  result_png_base64: "server-returned-png",
};
let current: FrameDraft,
  posts: { path: string; body: any }[],
  failSave: boolean;
const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status });
let display: ReturnType<typeof vi.fn<(mode: "original" | "processed" | "compare") => void>>;
function Harness() {
  const [frame, setFrame] = useState<FrameDraft>(() => ({
    ...newFrame(ref),
    context,
  }));
  current = frame;
  const [api] = useState(() => {
    const api = new ApiClient();
    api.setSession({
      uid: "owner",
      email: "qa@example.com",
      id_token: "memory-token",
    });
    return api;
  });
  return (
    <ProcessingPanel
      frame={frame}
      api={api}
      onUpdate={setFrame}
      onDisplay={display}
      onError={vi.fn()}
    />
  );
}
beforeEach(() => {
  display = vi.fn();
  posts = [];
  failSave = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input).replace("/api/v1", ""),
      body = JSON.parse(String(init?.body));
    posts.push({ path, body });
    if (path === "/roi/evaluate") return json(evaluation);
    if (path === "/reviews") {
      if (failSave)
        return json(
          {
            detail: {
              status: "failed",
              code: "remote_failure",
              file_saved: true,
              stage: "metadata",
            },
          },
          503,
        );
      return json({
        status: "saved",
        code: "ok",
        operation_id: body.operation_id,
        current_version: "v1",
        snapshot: {
          ...body.draft,
          revision: 1,
          version_token: "v1",
          saved_at: "now",
        },
      });
    }
    if (path.endsWith("/load"))
      return json({
        status: "ok",
        snapshot: {
          schema: "pacs_review_v1",
          review_id: body.review_id || current.reviewId,
          source_ref: ref,
          annotations: [],
          roi: evaluation.roi,
          roi_statistics: stats,
          processing: evaluation.processing,
          display_mapping: context.display_mapping,
          revision: 1,
          version_token: "v1",
          saved_at: "now",
        },
        processing_result: {
          ...evaluation.processing,
          compatibility: {
            status: "unsupported_version",
            reasons: ["old version"],
            environment_status: "changed",
            environment_notes: ["libraries changed"],
          },
          result_png_base64: "saved-result-png",
        },
      });
    throw new Error("Unexpected route " + path);
  });
});
it("uses canonical B/C mapping and ROI output verbatim when saving, without local statistics", async () => {
  const user = userEvent.setup();
  render(<Harness />);
  await user.click(screen.getByLabelText("ROI 범위 사용"));
  await user.click(screen.getByRole("button", { name: "B 서버 적용" }));
  await screen.findByRole("heading", { name: "ROI 통계 · B 서버 값" });
  expect(current.evaluation).toEqual(evaluation);
  await user.click(
    screen.getByRole("button", { name: "검토와 처리 결과 저장" }),
  );
  await waitFor(() => expect(current.revision).toBe(1));
  const body = posts.find((p) => p.path === "/reviews")!.body;
  expect(body.draft.display_mapping).toEqual(context.display_mapping);
  expect(body.draft.roi_statistics).toEqual(stats);
  expect(body.draft.processing).toEqual(evaluation.processing);
  expect(reviewDirty(current)).toBe(false);
  expect(reportRequest(current).draft.source_review_id).toBe(current.reviewId);
});
it("retries a failed review with the exact same operation and payload after newer processing", async () => {
  const user = userEvent.setup();
  render(<Harness />);
  await user.click(screen.getByRole("button", { name: "B 서버 적용" }));
  await screen.findByAltText(/현재 처리 결과/);
  failSave = true;
  await user.click(
    screen.getByRole("button", { name: "검토와 처리 결과 저장" }),
  );
  await screen.findByRole("button", { name: "같은 검토 요청 재시도" });
  const pending = structuredClone(current.pendingReview);
  await user.click(screen.getByRole("button", { name: "ROI / 처리 해제" }));
  failSave = false;
  await user.click(
    screen.getByRole("button", { name: "같은 검토 요청 재시도" }),
  );
  await waitFor(() => expect(current.revision).toBe(1));
  expect(posts.filter((p) => p.path === "/reviews").map((p) => p.body)).toEqual(
    [pending, pending],
  );
  expect(current.evaluation).toBeNull();
  expect(reviewDirty(current)).toBe(true);
});
it("restores an old result as saved, and blocks unsupported setting restoration without rerunning", async () => {
  const user = userEvent.setup();
  render(<Harness />);
  await user.click(
    screen.getByRole("button", { name: "저장된 검토 / 처리 결과 열기" }),
  );
  await screen.findByRole("heading", { name: "P03 저장 결과 호환성" });
  expect(
    screen.getByRole("button", { name: "저장 설정만 복원" }),
  ).toBeDisabled();
  expect(screen.getByAltText(/저장 당시 처리 결과/)).toBeVisible();
  expect(current.processingAsSaved).toBe(true);
  expect(posts.some((p) => p.path === "/roi/evaluate")).toBe(false);
});
it("rejects frame context identity changes and does not link dirty processing into a saved report", () => {
  expect(() =>
    assertFrameContext(ref, {
      ...context,
      source_ref: { ...ref, patient_issuer: "other" },
    }),
  ).toThrow();
  const frame = {
    ...newFrame(ref),
    context,
    evaluation,
    version: "v1",
    revision: 1,
  };
  expect(reportRequest(frame).draft.source_review_id).toBeNull();
  const request = reviewRequest(frame);
  const saved = acceptReview(
    frame,
    {
      status: "saved",
      code: "ok",
      operation_id: request.operation_id,
      current_version: "v2",
      snapshot: {
        ...request.draft,
        revision: 2,
        version_token: "v2",
        saved_at: "now",
      } as ReviewSnapshot,
    },
    request,
  );
  expect(reportRequest(saved).draft.source_review_revision).toBe(2);
  expect(() =>
    acceptReview(
      saved,
      {
        status: "saved",
        code: "ok",
        operation_id: "wrong",
        current_version: "v2",
        snapshot: saved.reviewSaved!,
      },
      request,
    ),
  ).toThrow();
});

it("switches the viewer to the processed image once B returns one, but not for statistics only", async () => {
  const user = userEvent.setup();
  render(<Harness />);
  await user.click(screen.getByRole("button", { name: "B 서버 적용" }));
  await screen.findByAltText(/현재 처리 결과/);
  expect(display).toHaveBeenCalledWith("processed");
  display.mockClear();
  vi.mocked(globalThis.fetch).mockImplementationOnce(async () =>
    json({ ...evaluation, processing: null, result_png_base64: null }),
  );
  await user.click(screen.getByRole("button", { name: "B 서버 적용" }));
  await waitFor(() => expect(current.evaluation?.result_png_base64).toBeNull());
  expect(display).not.toHaveBeenCalled();
});
