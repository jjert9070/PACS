import { ApiClient, collectPages, query, seriesPath } from "../../shared/api";
import type { DicomSource, Instance, VtkBundle } from "../../entities";
import { readVolumeResponse } from "./volumeStream";

export type CachedVolumeEntry = {
  key: string;
  bundle: VtkBundle;
  scalars: Float32Array;
  originals: Instance[];
};

type InFlightVolumeEntry = {
  key: string;
  promise: Promise<CachedVolumeEntry | null>;
  controller: AbortController;
};

const volumeCacheByClient = new WeakMap<ApiClient, CachedVolumeEntry>();
const inFlightVolumeByClient = new WeakMap<ApiClient, InFlightVolumeEntry>();
const activeVolumeClients = new Set<ApiClient>();

if (typeof window !== "undefined") {
  window.addEventListener("pacs:clear-caches", () => {
    for (const client of activeVolumeClients) {
      inFlightVolumeByClient.get(client)?.controller.abort();
      inFlightVolumeByClient.delete(client);
      volumeCacheByClient.delete(client);
    }
    activeVolumeClients.clear();
  });
}

export function getVolumeCacheKey(
  source: DicomSource,
  threshold?: number,
  originalResolution = false,
): string {
  return `${source.study.issuer}|${source.study.patient_id}|${source.study.study_id}|${source.series.series_id}|${threshold ?? "auto"}|${originalResolution ? "original" : "default"}`;
}

export function getCachedVolume(
  api: ApiClient,
  key: string,
): CachedVolumeEntry | null {
  const entry = volumeCacheByClient.get(api);
  return entry && entry.key === key ? entry : null;
}

export function setCachedVolume(
  api: ApiClient,
  entry: CachedVolumeEntry,
): void {
  volumeCacheByClient.set(api, entry);
  activeVolumeClients.add(api);
}

export function getInFlightVolume(
  api: ApiClient,
  key: string,
): Promise<CachedVolumeEntry | null> | null {
  const pending = inFlightVolumeByClient.get(api);
  return pending && pending.key === key ? pending.promise : null;
}

/**
 * Silently pre-warms the 3D/MPR vtk-bundle in the background while the user is
 * viewing a multi-frame or multi-slice study in 2D, so the first click on MPR/3D
 * either hits cache immediately (0ms) or attaches to the in-flight stream.
 */
export function prefetchVolumeBundle(
  api: ApiClient,
  source: DicomSource,
  indexedOriginals?: Instance[] | null,
): () => void {
  const key = getVolumeCacheKey(source, undefined);
  if (getCachedVolume(api, key)) return () => {};
  const existing = inFlightVolumeByClient.get(api);
  if (existing && existing.key === key) {
    return () => {};
  }
  // Abort stale background prefetch for a previous series.
  if (existing) {
    existing.controller.abort();
    inFlightVolumeByClient.delete(api);
  }

  const controller = new AbortController();
  const path = seriesPath(source.study.study_id, source.series.series_id);
  const identity = {
    issuer: source.study.issuer,
    patient_id: source.study.patient_id,
  };

  const promise: Promise<CachedVolumeEntry | null> = (async () => {
    try {
      const originals = indexedOriginals ?? await collectPages<Instance>(async (token) => {
        const page = await api.get<{
          instances: Instance[];
          next_page_token?: string;
        }>(
          path + "/instances" + query({ page_token: token }),
          true,
          controller.signal,
        );
        return { items: page.instances, next: page.next_page_token || "" };
      });
      if (controller.signal.aborted) return null;
      const totalFrames = originals.reduce((sum, row) => sum + row.frame_count, 0);
      if (totalFrames < 3) return null;
      const response = await api.response(
        path + "/vtk-bundle",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...identity,
            stream: true,
            gzip_stream: true,
            allow_reduced: true,
          }),
          signal: controller.signal,
        },
        true,
        420_000,
      );
      const decoded = await readVolumeResponse(
        response,
        source.series.series_id,
        () => {},
        () => {},
      );
      if (controller.signal.aborted || !decoded) return null;
      const scalarArray =
        decoded.scalars instanceof Float32Array
          ? decoded.scalars
          : Float32Array.from(decoded.scalars);
      const entry: CachedVolumeEntry = {
        key,
        bundle: decoded.bundle,
        scalars: scalarArray,
        originals,
      };
      setCachedVolume(api, entry);
      return entry;
    } catch {
      return null;
    } finally {
      if (inFlightVolumeByClient.get(api)?.controller === controller) {
        inFlightVolumeByClient.delete(api);
      }
    }
  })();

  inFlightVolumeByClient.set(api, { key, promise, controller });
  activeVolumeClients.add(api);
  return () => {
    // Only abort if nothing has consumed it yet? Keep running if user switches to MPR/3D!
    // Callers pass a dedicated abort only when switching to another study/series.
  };
}
