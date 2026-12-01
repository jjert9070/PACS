import { useEffect, useRef, useState } from "react";
import { ApiError, type ApiClient } from "../../shared/api";
import { safeRandomHex32 } from "../../shared/lib/cryptoCompat";
import { refKey } from "../../entities/report";
import type {
  DrawingOverlay,
  FrameDraft,
  Session,
  SourceRef,
} from "../../entities";

type OverlayResponse = {
  exists?: boolean;
  drawings?: DrawingOverlay[];
  key_image?: boolean;
  version_token?: string | null;
};

type OverlaySaveResponse = {
  status?: "saved" | "reused" | "conflict";
  version_token?: string | null;
  current_version?: string | null;
};

export function useViewerOverlays(
  api: ApiClient,
  session: Session | null,
  ref: SourceRef | undefined,
  updateFrame: (key: string, update: (frame: FrameDraft) => FrameDraft) => void,
) {
  const loaded = useRef(new Set<string>());
  const locallyEdited = useRef(new Set<string>());
  const editGenerations = useRef(new Map<string, number>());
  const versions = useRef(new Map<string, string>());
  const saveQueues = useRef(new Map<string, Promise<void>>());
  const [overlaySyncState, setSyncState] = useState<
    "" | "syncing" | "synced" | "local" | "conflict"
  >("");

  useEffect(() => {
    loaded.current.clear();
    locallyEdited.current.clear();
    editGenerations.current.clear();
    versions.current.clear();
    saveQueues.current.clear();
    setSyncState("");
  }, [session]);

  useEffect(() => {
    if (!session || !ref) return;
    const key = refKey(ref);
    if (loaded.current.has(key)) return;
    const editGeneration = editGenerations.current.get(key) ?? 0;
    const controller = new AbortController();
    void api
      .post<OverlayResponse>(
        "/overlays/load",
        { source_ref: ref },
        true,
        controller.signal,
      )
      .then((res) => {
        if (controller.signal.aborted) return;
        if (
          (editGenerations.current.get(key) ?? 0) !== editGeneration ||
          locallyEdited.current.has(key)
        )
          return;
        loaded.current.add(key);
        if (typeof res?.version_token === "string") {
          versions.current.set(key, res.version_token);
        }
        if (!res?.exists) return;
        updateFrame(key, (frame) => ({
          ...frame,
          drawings: Array.isArray(res.drawings) ? res.drawings : [],
          keyImage: Boolean(res.key_image),
        }));
      })
      .catch(() => {
        // Keep the local draft and try again when the frame is reopened.
      });
    return () => controller.abort();
  }, [api, session, ref, updateFrame]);

  async function syncOverlaysToCloud(
    targetRef: SourceRef,
    drawings: DrawingOverlay[],
    keyImage: boolean,
  ) {
    if (!session || api.getSession() !== session) return;
    const key = refKey(targetRef);
    locallyEdited.current.add(key);
    const editGeneration = (editGenerations.current.get(key) ?? 0) + 1;
    editGenerations.current.set(key, editGeneration);
    setSyncState("syncing");
    const operationId = safeRandomHex32();
    const previous = saveQueues.current.get(key) ?? Promise.resolve();
    const queued = previous
      .catch(() => undefined)
      .then(async () => {
        try {
          const result = await api.post<OverlaySaveResponse>("/overlays/save", {
            source_ref: targetRef,
            drawings,
            key_image: keyImage,
            expected_version: versions.current.get(key) ?? null,
            operation_id: operationId,
          });
          if (api.getSession() !== session) return;
          if (typeof result?.version_token === "string") {
            versions.current.set(key, result.version_token);
          }
          if (result?.status === "conflict") {
            if (editGenerations.current.get(key) === editGeneration) {
              setSyncState("conflict");
            }
            return;
          }
          if (result?.status !== "saved" && result?.status !== "reused") {
            throw new Error("Firestore 주석 저장을 확인하지 못했습니다.");
          }
          if (editGenerations.current.get(key) === editGeneration) {
            locallyEdited.current.delete(key);
            setSyncState("synced");
          }
        } catch (error) {
          if (api.getSession() !== session) return;
          if (editGenerations.current.get(key) === editGeneration) {
            setSyncState(
              error instanceof ApiError && error.status === 409
                ? "conflict"
                : "local",
            );
          }
        }
      });
    saveQueues.current.set(key, queued);
    await queued;
    if (saveQueues.current.get(key) === queued) {
      saveQueues.current.delete(key);
    }
  }

  return { overlaySyncState, syncOverlaysToCloud };
}
