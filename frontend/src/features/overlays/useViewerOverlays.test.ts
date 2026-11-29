import { renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ApiClient } from "../../api";
import { refKey } from "../../model";
import type { SourceRef } from "../../types";
import { useViewerOverlays } from "./useViewerOverlays";

it("retries an unsuccessful overlay load when the same frame is reopened", async () => {
  const api = new ApiClient();
  const session = {
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "test",
  };
  const ref: SourceRef = {
    schema: "pacs_source_ref_v1",
    owner_uid: session.uid,
    project_id: "p",
    patient_issuer: "SYNTHETIC",
    patient_id: "P1",
    study_id: "1.2.3",
    series_id: "1.2.4",
    object_id: "1.2.5",
    source_id: "a".repeat(64),
    file_format: "DICOM",
    frame_index: 0,
    width: 256,
    height: 256,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const post = vi
    .spyOn(api, "post")
    .mockRejectedValueOnce(new Error("Temporary outage"))
    .mockResolvedValueOnce({ exists: true, drawings: [], key_image: true });
  const updateFrame = vi.fn();
  const initialProps: { source: SourceRef | undefined } = { source: ref };
  const { rerender } = renderHook(
    ({ source }: { source: SourceRef | undefined }) =>
      useViewerOverlays(api, session, source, updateFrame),
    { initialProps },
  );

  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  expect(updateFrame).not.toHaveBeenCalled();
  rerender({ source: undefined });
  rerender({ source: ref });
  await waitFor(() =>
    expect(updateFrame).toHaveBeenCalledWith(refKey(ref), expect.any(Function)),
  );
  rerender({ source: undefined });
  rerender({ source: ref });
  expect(post).toHaveBeenCalledTimes(2);
});
