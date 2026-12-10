import { useCallback, useEffect, useMemo, useState } from "react";
import type { ApiClient } from "../../shared/api";
import type { DicomSource } from "../../entities";
import { boxSummary, type DentalDraft, type PluginList, type Vec3 } from "./dental";
import {
  forgetDentalDraft,
  hasDentalDrafts,
  loadDentalDraft,
  saveDentalDraft,
} from "./draftStore";

const COLORS: Record<string, Vec3> = {
  expert_label: [0.2, 0.83, 0.6],
  manual: [0.98, 0.75, 0.14],
  ai_prediction: [0.96, 0.25, 0.37],
};

/** Connects the plugins to App: which are on, the per-series draft, the 3D boxes and the MPR target. */
export function useDental(
  api: ApiClient,
  uid: string | null,
  source: DicomSource | null,
  volumeMode: boolean,
) {
  const [list, setList] = useState<{ uid: string; value: PluginList } | null>(null),
    [drafts, setDrafts] = useState<Record<string, DentalDraft>>({}),
    [target, setTarget] = useState<{ key: string; point: Vec3; nonce: number; findingId?: string; fit?: boolean } | null>(null),
    [position, setPositionState] = useState<{ key: string; point: Vec3 } | null>(null);
  const [storageFailed, setStorageFailed] = useState(false);
  const seriesKey = source
    ? JSON.stringify([
        uid,
        source.study.issuer,
        source.study.patient_id,
        source.study.study_id,
        source.series.series_id,
      ])
    : "";
  useEffect(() => {
    setDrafts({});
    setTarget(null);
    setPositionState(null);
  }, [uid]);
  // Asked only when a volume is opened, so 2D work makes no plugin request at all.
  useEffect(() => {
    if (!uid || !volumeMode || list?.uid === uid) return;
    const controller = new AbortController();
    api
      .get<PluginList>("/plugins", true, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted && Array.isArray(value?.plugins))
          setList({ uid, value });
      })
      .catch(() => {
        /* Plugins stay hidden; Core is unaffected. */
      });
    return () => controller.abort();
  }, [api, uid, volumeMode, list?.uid]);
  const enabled = (id: string) =>
    list !== null &&
    list.uid === uid &&
    list.value.plugins.some((p) => p.id === id && p.enabled);
  const measurement = enabled("dental-measurement"),
    panorama = enabled("dental-panorama");
  const available = !!uid && !!source && volumeMode && (measurement || panorama);
  const draft = drafts[seriesKey] ?? null;
  const cards = measurement && available ? draft?.cards : undefined;
  const boxes = useMemo(
    () =>
      cards?.map((c) => ({ id: c.finding.finding_id, corners: c.corners_lps, color: COLORS[c.finding.source] })),
    [cards],
  );
  const setDraft = useCallback(
    (next: DentalDraft) => {
      setDrafts((old) => ({ ...old, [seriesKey]: next }));
      if (next.dirty) setStorageFailed(!saveDentalDraft(seriesKey, next));
    },
    [seriesKey],
  );
  const savedDraft = useCallback(() => loadDentalDraft(seriesKey), [seriesKey]);
  const forgetDraft = useCallback(() => {
    forgetDentalDraft(seriesKey);
    setStorageFailed(false);
  }, [seriesKey]);
  const moveTo = useCallback(
    (point: Vec3, findingId?: string, fit?: boolean) =>
      setTarget((old) => ({ key: seriesKey, point, nonce: (old?.nonce ?? 0) + 1, findingId, fit })),
    [seriesKey],
  );
  const setPosition = useCallback(
    (point: Vec3) => setPositionState({ key: seriesKey, point }),
    [seriesKey],
  );
  return {
    available,
    measurement,
    panorama,
    aiMode: list?.value.ai_mode ?? "off",
    seriesKey,
    draft,
    setDraft,
    savedDraft,
    forgetDraft,
    storageFailed,
    hasDrafts: () => storageFailed || (!!uid && hasDentalDrafts(uid)),
    boxes,
    boxLabel: cards ? boxSummary(cards) : "",
    target: available && target?.key === seriesKey ? target : null,
    clearTarget: () => setTarget(null),
    moveTo,
    position: position?.key === seriesKey ? position.point : null,
    onPosition: available ? setPosition : undefined,
  };
}
