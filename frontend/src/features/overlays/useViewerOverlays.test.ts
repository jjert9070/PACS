import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../../shared/api";
import { newFrame, refKey } from "../../entities/report";
import type { DrawingOverlay, FrameDraft, SourceRef } from "../../entities";
import { useViewerOverlays } from "./useViewerOverlays";

it("retries an unsuccessful overlay load when the same frame is reopened", async () => {
  const api = new ApiClient();
  const session = {
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "test",
  };
  api.setSession(session);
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

it("does not let a late load overwrite edits made while the load is pending", async () => {
  const api = new ApiClient();
  const session = {
    uid: "owner",
    email: "synthetic@example.com",
    id_token: "test",
  };
  api.setSession(session);
  const ref: SourceRef = {
    schema: "pacs_source_ref_v1",
    owner_uid: session.uid,
    project_id: "p",
    patient_issuer: "SYNTHETIC",
    patient_id: "P1",
    study_id: "1.2.3",
    series_id: "1.2.4",
    object_id: "1.2.5",
    source_id: "b".repeat(64),
    file_format: "DICOM",
    frame_index: 0,
    width: 256,
    height: 256,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  let resolveLoad!: (value: any) => void;
  const post = vi.spyOn(api, "post").mockImplementation((path) => {
    if (path === "/overlays/load") {
      return new Promise((resolve) => {
        resolveLoad = resolve;
      });
    }
    return Promise.resolve({ status: "saved", version_token: "v2" });
  });
  const updateFrame = vi.fn();
  const { result } = renderHook(() =>
    useViewerOverlays(api, session, ref, updateFrame),
  );

  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  await act(async () => {
    await result.current.syncOverlaysToCloud(
      ref,
      [
        {
          id: "local",
          kind: "note",
          point: [10, 10],
          text: "local edit",
          color: "#fff",
        },
      ],
      false,
    );
  });
  resolveLoad({
    exists: true,
    drawings: [
      {
        id: "server",
        kind: "pen",
        points: [[1, 1]],
        color: "#000",
        label: "server",
      },
    ],
    key_image: true,
  });
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(updateFrame).not.toHaveBeenCalled();
});

it("orders edits, preserves an independent window conflict, and reopens the latest save", async () => {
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
    source_id: "c".repeat(64),
    file_format: "DICOM",
    frame_index: 0,
    width: 256,
    height: 256,
    coordinate_space: "exif_transposed_original_pixels_v1",
  };
  const server: {
    token: string | null;
    drawings: DrawingOverlay[];
    saves: string[];
  } = { token: null, drawings: [], saves: [] };
  const clients = [new ApiClient(), new ApiClient()];
  clients.forEach((api) => api.setSession(session));
  clients.forEach((api) => {
    vi.spyOn(api, "post").mockImplementation(async (path, data) => {
      if (path === "/overlays/load") {
        return {
          exists: server.token !== null,
          version_token: server.token,
          drawings: structuredClone(server.drawings),
          key_image: false,
        };
      }
      const request = data as {
        drawings: DrawingOverlay[];
        expected_version: string | null;
        operation_id: string;
      };
      server.saves.push(request.operation_id);
      if (request.expected_version !== server.token) {
        throw new ApiError(409, {
          code: "stale_version",
          current_version: server.token,
        });
      }
      server.token = `v${server.saves.length}`;
      server.drawings = structuredClone(request.drawings);
      return { status: "saved", version_token: server.token };
    });
  });
  const localDrawing: DrawingOverlay = {
    id: "local",
    kind: "note",
    point: [10, 10],
    text: "local edit",
    color: "#fff",
  };
  const deletedDrawing: DrawingOverlay = {
    id: "deleted",
    kind: "note",
    point: [20, 20],
    text: "undo this deletion",
    color: "#fff",
  };
  const serverDrawing: DrawingOverlay = {
    id: "other-window",
    kind: "note",
    point: [30, 30],
    text: "second window",
    color: "#fff",
  };
  const firstFrameUpdate = vi.fn();
  const secondFrameUpdate = vi.fn();
  const first = renderHook(() =>
    useViewerOverlays(clients[0], session, ref, firstFrameUpdate),
  );
  const second = renderHook(() =>
    useViewerOverlays(clients[1], session, ref, secondFrameUpdate),
  );
  await waitFor(() => expect(clients[1].post).toHaveBeenCalledTimes(1));

  await act(async () => {
    await first.result.current.syncOverlaysToCloud(
      ref,
      [localDrawing, deletedDrawing],
      false,
    );
    await first.result.current.syncOverlaysToCloud(ref, [localDrawing], false);
    await first.result.current.syncOverlaysToCloud(
      ref,
      [localDrawing, deletedDrawing],
      false,
    );
  });
  await act(async () => {
    await second.result.current.syncOverlaysToCloud(
      ref,
      [serverDrawing],
      false,
    );
  });
  expect(server.drawings).toEqual([localDrawing, deletedDrawing]);
  expect(second.result.current.overlaySyncState).toBe("conflict");
  expect(secondFrameUpdate).not.toHaveBeenCalled();
  await act(async () => {
    await second.result.current.syncOverlaysToCloud(
      ref,
      [serverDrawing],
      false,
    );
  });
  expect(server.drawings).toEqual([localDrawing, deletedDrawing]);
  expect(second.result.current.overlaySyncState).toBe("conflict");

  first.unmount();
  second.unmount();
  const reopened = vi.fn(
    (_: string, update: (frame: FrameDraft) => FrameDraft) => {
      const updated = update(newFrame(ref));
      expect(updated.drawings).toEqual([localDrawing, deletedDrawing]);
    },
  );
  renderHook(() => useViewerOverlays(clients[0], session, ref, reopened));
  await waitFor(() => expect(reopened).toHaveBeenCalledTimes(1));
});
