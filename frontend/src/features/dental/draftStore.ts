import type { DentalCard, DentalDraft, Vec3 } from "./dental";

/**
 * Unsaved dental work on this device, like Core's DraftStore: one entry per user and series, kept until
 * it is saved, discarded, or removed at logout. Nothing here is trusted: the server checks every finding
 * again when it is saved.
 */
const PREFIX = "pacs.dental.";
const SCHEMA = "pacs_dental_draft_v1";
type Store = Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">;

const vec = (v: unknown): v is Vec3 =>
  Array.isArray(v) && v.length === 3 && v.every((n) => typeof n === "number" && Number.isFinite(n));
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** No range unless a calibration gave one; a kept range must come with its version and patient count (#105 B3.1). */
function validRange(m: any): boolean {
  if (m.error_mm === null) return m.reliability === "not_computed";
  return (
    vec(m.error_mm) &&
    m.error_mm.every((v: number) => v >= 0) &&
    ["calibrated", "low", "mock"].includes(m.reliability) &&
    typeof m.calibration_version === "string" &&
    m.calibration_version.length > 0 &&
    (m.reliability === "mock") === m.calibration_version.startsWith("mock-") &&
    Number.isInteger(m.calibration_samples) &&
    m.calibration_samples > 0
  );
}

function validCard(card: any, draft: any): card is DentalCard {
  const f = card?.finding,
    m = card?.measurement;
  return (
    !!f &&
    !!m &&
    typeof f.finding_id === "string" &&
    ["expert_label", "manual", "ai_prediction"].includes(f.source) &&
    f.series_uid === draft.source.series_uid &&
    f.frame_of_reference_uid === draft.source.frame_of_reference_uid &&
    f.source_snapshot_id === draft.source.source_snapshot_id &&
    vec(f.center_mm) &&
    vec(f.size_mm) &&
    Array.isArray(f.axes_lps) &&
    f.axes_lps.length === 3 &&
    f.axes_lps.every(vec) &&
    (f.detector_score === null || Number.isFinite(f.detector_score)) &&
    (f.model_version === null || typeof f.model_version === "string") &&
    same(m.axis_lengths_mm, f.size_mm) &&
    validRange(m) &&
    ["inside", "partial"].includes(card.placement) &&
    card.simulated === (f.model_version ?? "").startsWith("mock-") &&
    Array.isArray(card.corners_lps) &&
    card.corners_lps.length === 8 &&
    card.corners_lps.every(vec)
  );
}

function validArch(arch: any): boolean {
  return (
    arch === null ||
    (Array.isArray(arch?.control_points) &&
      arch.control_points.length >= 3 &&
      arch.control_points.every(vec) &&
      [arch.above_mm, arch.below_mm, arch.step_mm, arch.thickness_mm].every(Number.isFinite) &&
      ["single", "mean", "max"].includes(arch.mode))
  );
}

export function saveDentalDraft(seriesKey: string, draft: DentalDraft, storage: Store = localStorage): boolean {
  try {
    storage.setItem(PREFIX + seriesKey, JSON.stringify({ schema: SCHEMA, draft }));
    return true;
  } catch {
    return false;
  }
}

export function loadDentalDraft(seriesKey: string, storage: Store = localStorage): DentalDraft | null {
  try {
    const data = JSON.parse(storage.getItem(PREFIX + seriesKey) || "null");
    const draft = data?.draft;
    if (
      data?.schema !== SCHEMA ||
      typeof draft?.source?.source_snapshot_id !== "string" ||
      typeof draft.source.series_uid !== "string" ||
      typeof draft.source.frame_of_reference_uid !== "string" ||
      !(draft.version === null || typeof draft.version === "string") ||
      !Number.isInteger(draft.revision) ||
      !(
        draft.pending === null ||
        (/^[0-9a-f]{32}$/.test(draft.pending?.operation_id) && typeof draft.pending.body === "string")
      ) ||
      !Array.isArray(draft.cards) ||
      draft.cards.length > 64 ||
      !draft.cards.every((c: any) => validCard(c, draft)) ||
      !validArch(draft.arch)
    )
      return null;
    return { ...draft, dirty: true };
  } catch {
    return null;
  }
}

export function forgetDentalDraft(seriesKey: string, storage: Store = localStorage) {
  try {
    storage.removeItem(PREFIX + seriesKey);
  } catch {
    /* Storage is unavailable; nothing was kept. */
  }
}

function ownedKeys(uid: string, storage: Store): string[] {
  const keys: string[] = [];
  try {
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (!key?.startsWith(PREFIX)) continue;
      try {
        if (JSON.parse(key.slice(PREFIX.length))[0] === uid) keys.push(key);
      } catch {
        /* unrelated data */
      }
    }
  } catch {
    /* Storage is unavailable. */
  }
  return keys;
}

export const hasDentalDrafts = (uid: string, storage: Store = localStorage) =>
  ownedKeys(uid, storage).length > 0;
export function clearDentalDrafts(uid: string, storage: Store = localStorage) {
  for (const key of ownedKeys(uid, storage)) storage.removeItem(key);
}
