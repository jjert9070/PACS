import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "../../api";
import { refKey } from "../../model";
import type {
  DrawingOverlay,
  FrameDraft,
  Session,
  SourceRef,
} from "../../types";

type OverlayResponse = {
  exists?: boolean;
  drawings?: DrawingOverlay[];
  key_image?: boolean;
};

export function useViewerOverlays(
  api: ApiClient,
  session: Session | null,
  ref: SourceRef | undefined,
  updateFrame: (key: string, update: (frame: FrameDraft) => FrameDraft) => void,
) {
  const loaded = useRef(new Set<string>());
  const [overlaySyncState, setSyncState] = useState<
    "" | "syncing" | "synced" | "local"
  >("");

  useEffect(() => {
    loaded.current.clear();
    setSyncState("");
  }, [session]);

  useEffect(() => {
    if (!session || !ref) return;
    const key = refKey(ref);
    if (loaded.current.has(key)) return;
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
        loaded.current.add(key);
        if (!res?.exists) return;
        updateFrame(key, (frame) => ({
          ...frame,
          drawings:
            (frame.drawings?.length ?? 0) > 0
              ? frame.drawings
              : Array.isArray(res.drawings)
                ? res.drawings
                : [],
          keyImage: Boolean(frame.keyImage || res.key_image),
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
    setSyncState("syncing");
    try {
      await api.post("/overlays/save", {
        source_ref: targetRef,
        drawings,
        key_image: keyImage,
      });
      if (api.getSession() === session) setSyncState("synced");
    } catch {
      if (api.getSession() === session) setSyncState("local");
    }
  }

  return { overlaySyncState, syncOverlaysToCloud };
}
