import { useEffect, useRef, useState } from "react";
import { ApiClient, ApiError, seriesPath } from "../../shared/api";
import { safeRandomHex32 } from "../../shared/lib/cryptoCompat";
import type { DicomSource } from "../../entities";
import { PanoramaSection } from "./PanoramaSection";
import {
  assertCurrent,
  axesAboutZ,
  errorText,
  sourceLabel,
  type DentalCard,
  type DentalDraft,
  WrongSource,
  type DentalSource,
  type Send,
  type StoredFindings,
  type Vec3,
} from "./dental";

type Analyze = {
  source: DentalSource;
  status: "ok" | "unavailable";
  fallback: { code: string; message: string } | null;
  cards: DentalCard[];
};

const MAX_LABEL_BYTES = 500_000;
const AI_TIMEOUT_MS = 420_000;

function formatElapsed(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return mins > 0 ? `${mins}분 ${secs}초` : `${secs}초`;
}

export function DentalPanel({
  source,
  api,
  measurement,
  panorama,
  aiMode,
  draft,
  position,
  onDraft,
  onMove,
  activeFindingId,
  canFit = false,
  savedDraft,
  onForget,
  storageFailed = false,
}: {
  source: DicomSource;
  api: ApiClient;
  measurement: boolean;
  panorama: boolean;
  aiMode: string;
  draft: DentalDraft | null;
  position: Vec3 | null;
  onDraft: (draft: DentalDraft) => void;
  onMove: (point: Vec3, findingId?: string, fit?: boolean) => void;
  activeFindingId?: string;
  canFit?: boolean;
  savedDraft: () => DentalDraft | null;
  onForget: () => void;
  storageFailed?: boolean;
}) {
  const alive = useRef<AbortController>(new AbortController());
  const latest = useRef(draft);
  latest.current = draft;
  const [busy, setBusy] = useState(""),
    [notice, setNotice] = useState(""),
    [error, setError] = useState(""),
    [conflict, setConflict] = useState(""),
    [kept, setKept] = useState<DentalDraft | null>(() =>
      draft && !draft.dirty ? savedDraft() : null,
    ),
    [reason, setReason] = useState(""),
    [assumeMm, setAssumeMm] = useState(false),
    [center, setCenter] = useState(["", "", ""]),
    [size, setSize] = useState(["8", "8", "10"]),
    [angle, setAngle] = useState("0"),
    [elapsedSec, setElapsedSec] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    alive.current = controller;
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!busy) {
      setElapsedSec(0);
      return;
    }
    setElapsedSec(0);
    const id = window.setInterval(() => setElapsedSec((prev) => prev + 1), 1000);
    return () => window.clearInterval(id);
  }, [busy]);

  const seriesUid = source.series.series_id;
  const noteOwner = api.getSession()?.uid;
  const send: Send = async (path, body = {}, timeoutMs) => {
    const requestId = safeRandomHex32();
    const signal = alive.current.signal;
    const answer = await api.post<any>(
      "/plugins/" + path,
      {
        study_id: source.study.study_id,
        series_uid: seriesUid,
        issuer: source.study.issuer,
        patient_id: source.study.patient_id,
        request_id: requestId,
        ...body,
      },
      true,
      signal,
      timeoutMs,
    );
    if (signal.aborted) throw new DOMException("취소된 요청", "AbortError");
    assertCurrent(answer.source ?? { ...answer, source_snapshot_id: "" }, {
      requestId,
      seriesUid,
      snapshot:
        answer.source && path !== "findings/load"
          ? latest.current?.source.source_snapshot_id
          : undefined,
    });
    return answer;
  };
  const run = async (label: string, work: () => Promise<void>) => {
    const signal = alive.current.signal;
    setBusy(label);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (failure) {
      if (signal.aborted || (failure as Error).name === "AbortError") return;
      if (failure instanceof WrongSource) setConflict(failure.message);
      else setError(errorText(failure));
    } finally {
      if (!signal.aborted) setBusy("");
    }
  };

  const open = () =>
    run("결과 불러오는 중", async () => {
      const stored = await send<StoredFindings>("findings/load");
      onDraft({
        source: stored.source,
        cards: stored.cards,
        arch: stored.arch,
        version: stored.version_token,
        revision: stored.revision,
        dirty: false,
        pending: null,
      });
      setConflict("");
      setKept(savedDraft());
    });
  const reload = () => {
    onForget();
    void open();
  };

  const addCards = (cards: DentalCard[]) => {
    const now = latest.current;
    if (!now) return;
    const known = new Set(now.cards.map((c) => c.finding.finding_id));
    const added = cards.filter((c) => !known.has(c.finding.finding_id));
    if (added.length)
      onDraft({ ...now, cards: [...now.cards, ...added], dirty: true, pending: null });
    setNotice(
      added.length === cards.length
        ? `${added.length}개를 추가했습니다.`
        : `${added.length}개를 추가하고 이미 있는 ${cards.length - added.length}개는 건너뛰었습니다.`,
    );
  };
  const analyze = (
    label: string,
    body: { mode: "ai" | "manual" | "expert_label" } & Record<string, unknown>,
  ) =>
    run(label, async () => {
      const answer = await send<Analyze>(
        "dental-measurement/analyze",
        body,
        body.mode === "ai" ? AI_TIMEOUT_MS : undefined,
      );
      if (answer.status === "unavailable") {
        setNotice(answer.fallback?.message ?? "AI 예측이 없습니다.");
        return;
      }
      if (body.mode === "ai" && answer.cards.length === 0) {
        setNotice("이 시리즈에서 표시 기준을 통과한 AI 상자가 없습니다.");
        return;
      }
      addCards(answer.cards);
    });
  const readLabel = (file: File | undefined) => {
    if (!file) return;
    void (async () => {
      if (file.size > MAX_LABEL_BYTES) {
        setError("ROI 파일은 500KB 이하여야 합니다.");
        return;
      }
      await analyze("전문가 ROI 확인 중", {
        mode: "expert_label",
        label_json: await file.text(),
        assume_mm: assumeMm,
      });
    })();
  };
  const numbers = (values: string[]) =>
    values.every((v) => v.trim() !== "" && Number.isFinite(Number(v)))
      ? (values.map(Number) as Vec3)
      : null;
  const addManual = () => {
    const c = numbers(center),
      s = numbers(size),
      a = numbers([angle]);
    if (!c || !s || !a) {
      setError("중심, 크기, 각도에 숫자를 입력하세요.");
      return;
    }
    void analyze("수동 박스 계측 중", {
      mode: "manual",
      boxes: [{ center_mm: c, size_mm: s, axes_lps: axesAboutZ(a[0]) }],
    });
  };
  // An edit is a new manual box; the AI or expert original stays in the list unchanged (#105 B3.2).
  const editFrom = (card: DentalCard) => {
    const turn = zAngle(card.finding.axes_lps);
    if (turn === null) {
      setError("기울어진 상자는 Z축 회전만 입력할 수 있어 여기서 고칠 수 없습니다.");
      return;
    }
    setCenter(card.finding.center_mm.map((v) => v.toFixed(2)));
    setSize(card.finding.size_mm.map((v) => v.toFixed(2)));
    setAngle(turn.toFixed(1));
    setError("");
    setNotice(
      `${sourceLabel(card)} 값을 수동 박스 칸에 넣었습니다. 고친 뒤 "박스 추가"를 누르면 원본은 그대로 두고 수동 수정본이 추가됩니다.`,
    );
  };
  const save = () =>
    run("저장 중", async () => {
      const now = latest.current;
      if (!now) return;
      const content = {
        source_snapshot_id: now.source.source_snapshot_id,
        findings: now.cards.map((c) => c.finding),
        arch: now.arch,
        reason: reason.trim(),
        expected_version: now.version,
      };
      const body = JSON.stringify(content);
      // The same unsent content keeps its operation ID, so a retry after a lost answer cannot save twice.
      const pending =
        now.pending?.body === body
          ? now.pending
          : { operation_id: safeRandomHex32(), body };
      onDraft({ ...now, pending });
      try {
        const saved = await send<StoredFindings>("findings/save", {
          ...content,
          operation_id: pending.operation_id,
        });
        onDraft({
          ...now,
          version: saved.version_token,
          revision: saved.revision,
          dirty: false,
          pending: null,
        });
        onForget();
        setReason("");
        setConflict("");
        setNotice(`버전 ${saved.revision}(으)로 저장했습니다.`);
      } catch (failure) {
        if (failure instanceof ApiError && failure.status === 409) {
          setConflict(
            failure.code === "stale_version"
              ? "다른 창에서 먼저 저장했습니다. 현재 초안은 그대로 두었습니다."
              : errorText(failure),
          );
          return;
        }
        throw failure;
      }
    });

  const progressBanner = busy ? (
    <div className="dental-progress" role="status" aria-live="polite" aria-busy="true">
      <div className="dental-progress-head">
        <span>{busy}…</span>
        <span className="dental-progress-elapsed">{formatElapsed(elapsedSec)} 경과</span>
      </div>
      <div
        className="dental-progress-track"
        role="progressbar"
        aria-label={busy}
        aria-valuetext={`${busy} (${formatElapsed(elapsedSec)} 경과)`}
      >
        <div className="dental-progress-bar" />
      </div>
    </div>
  ) : null;

  if (!draft)
    return (
      <section className="panel-content dental-panel">
        <h2>치과 CBCT</h2>
        <p className="hint">
          교육·연구용입니다. 원본을 다시 확인하고 저장된 결과를 불러옵니다.
        </p>
        <button type="button" disabled={!!busy} onClick={() => void open()}>
          {busy || "이 시리즈로 시작"}
        </button>
        {progressBanner}
        {error && <p className="warning" role="alert">{error}</p>}
      </section>
    );
  return (
    <section className="panel-content dental-panel">
      <h2>치과 CBCT</h2>
      <p className="hint">
        교육·연구용 · 저장 버전 {draft.revision}
        {draft.dirty ? " · 저장하지 않은 변경 있음" : ""}
      </p>
      {draft.source.z_spacing_verified === false && (
        <p className="warning" role="alert">
          Z축 간격을 확인하지 못한 시리즈입니다. 길이는 참고용입니다.
        </p>
      )}
      {draft.source.source_dimensions && (
        <p className="hint">파노라마와 단면은 축소 해상도로 표시합니다. 환자 좌표는 원본 기준입니다.</p>
      )}
      {progressBanner}
      {notice && <p role="status">{notice}</p>}
      {error && <p className="warning" role="alert">{error}</p>}
      {conflict && (
        <div className="conflict" role="alert">
          <p>{conflict}</p>
          <button type="button" disabled={!!busy} onClick={reload}>
            초안을 버리고 저장된 결과 불러오기
          </button>
        </div>
      )}
      {storageFailed && (
        <p className="warning" role="alert">
          이 기기에 초안을 보관하지 못했습니다. 창을 닫기 전에 저장하세요.
        </p>
      )}
      {kept && (
        <div className="conflict" role="alert">
          {kept.source.source_snapshot_id === draft.source.source_snapshot_id ? (
            <>
              <p>
                이 기기에 저장하지 않은 작업이 있습니다 (계측 {kept.cards.length}개
                {kept.arch ? ", 곡선 있음" : ""}).
                {kept.version !== draft.version &&
                  " 그 뒤에 다른 저장이 있어, 이어서 하면 저장할 때 충돌합니다."}
              </p>
              <button
                type="button"
                disabled={!!busy}
                onClick={() => {
                  onDraft({ ...kept, source: draft.source });
                  setKept(null);
                }}
              >
                이어서 하기
              </button>
            </>
          ) : (
            <p>저장하지 않은 작업이 있지만 원본이 바뀌어 이어서 할 수 없습니다.</p>
          )}
          <button
            type="button"
            disabled={!!busy}
            onClick={() => {
              onForget();
              setKept(null);
            }}
          >
            버리기
          </button>
        </div>
      )}
      {measurement && !kept && (
        <>
          <h3>3D 결손 공간 계측</h3>
          <label>
            전문가 ROI (.mrk.json)
            <input
              type="file"
              accept=".json,application/json"
              disabled={!!busy}
              onChange={(e) => {
                readLabel(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </label>
          <label className="dental-check">
            <input
              type="checkbox"
              checked={assumeMm}
              onChange={(e) => setAssumeMm(e.target.checked)}
            />
            단위가 없는 파일은 mm로 확인했음
          </label>
          <button
            type="button"
            disabled={!!busy}
            onClick={() => void analyze("AI 추론 중. 큰 시리즈는 몇 분 걸릴 수 있습니다.", { mode: "ai" })}
          >
            {aiMode === "mock" ? "모의 예측 불러오기" : "AI 예측 불러오기"}
          </button>
          <fieldset disabled={!!busy}>
            <legend>수동 박스 (LPS mm)</legend>
            <div className="dental-row">
              {["X", "Y", "Z"].map((axis, n) => (
                <input
                  key={axis}
                  aria-label={`중심 ${axis}`}
                  placeholder={axis}
                  inputMode="decimal"
                  value={center[n]}
                  onChange={(e) =>
                    setCenter((old) => old.map((v, j) => (j === n ? e.target.value : v)))
                  }
                />
              ))}
            </div>
            <button
              type="button"
              disabled={!position}
              onClick={() => position && setCenter(position.map((v) => v.toFixed(2)))}
            >
              현재 MPR 위치를 중심으로
            </button>
            <p className="hint">크기 축1·축2·축3 (mm), Z축 회전 (도)</p>
            <div className="dental-row">
              {[1, 2, 3].map((axis, n) => (
                <input
                  key={axis}
                  aria-label={`크기 축${axis}`}
                  inputMode="decimal"
                  value={size[n]}
                  onChange={(e) =>
                    setSize((old) => old.map((v, j) => (j === n ? e.target.value : v)))
                  }
                />
              ))}
              <input
                aria-label="Z축 회전 각도"
                inputMode="decimal"
                value={angle}
                onChange={(e) => setAngle(e.target.value)}
              />
            </div>
            <button type="button" onClick={addManual}>
              박스 추가
            </button>
          </fieldset>
          {draft.cards.length === 0 && <p className="empty">계측 결과가 없습니다.</p>}
          {reviewFirst(draft.cards).map((card) => (
            <article
              key={card.finding.finding_id}
              className={activeFindingId === card.finding.finding_id ? "dental-card dental-card-current" : "dental-card"}
              aria-label={`계측 카드 ${sourceLabel(card)}`}
            >
              <strong className={`dental-source ${card.simulated ? "simulated" : card.finding.source}`}>
                {sourceLabel(card)}
              </strong>
              <p>
                {(() => {
                  const names = axisNames(card, draft.arch);
                  return (
                    card.measurement.axis_lengths_mm
                      .map((v, n) => `${names.names[n]} ${v.toFixed(1)} mm`)
                      .join(" · ") + (names.anatomical ? " (치열 곡선 기준)" : "")
                  );
                })()}
              </p>
              <p className="hint">
                {errorRange(card)}
                {card.finding.detector_score !== null &&
                  ` · 검출 점수 ${card.finding.detector_score.toFixed(2)} (계측 오차 아님)`}
                {card.finding.model_version && ` · ${card.finding.model_version}`}
              </p>
              {card.placement === "partial" && (
                <p className="warning">박스 일부가 영상 밖에 있습니다.</p>
              )}
              <button
                type="button"
                aria-pressed={activeFindingId === card.finding.finding_id}
                onClick={() => onMove(card.finding.center_mm, card.finding.finding_id)}
              >
                위치로 이동
              </button>
              {canFit && draft.source.z_spacing_verified !== false && <button
                type="button"
                onClick={() => onMove(card.finding.center_mm, card.finding.finding_id, true)}
              >
                상자에 맞추기
              </button>}
              {card.finding.source !== "manual" && (
                <button type="button" disabled={!!busy} onClick={() => editFrom(card)}>
                  고쳐서 수동으로 추가
                </button>
              )}
              <button
                type="button"
                disabled={!!busy}
                onClick={() =>
                  onDraft({
                    ...draft,
                    cards: draft.cards.filter((c) => c !== card),
                    dirty: true,
                    pending: null,
                  })
                }
              >
                목록에서 빼기
              </button>
            </article>
          ))}
        </>
      )}
      {panorama && !kept && (
        <PanoramaSection
          draft={draft}
          toothNoteScope={noteOwner ? [noteOwner, __PACS_PROJECT_ID__, source.study.issuer,
            source.study.patient_id, source.study.study_id, seriesUid] : undefined}
          busy={!!busy}
          run={run}
          send={send}
          onArch={(arch) =>
            onDraft({ ...draft, arch, dirty: true, pending: null })
          }
          onMove={onMove}
          crossSection={(plane) =>
            api.post<{ png_b64: string }>(
              seriesPath(source.study.study_id, seriesUid) + "/mpr-fallback",
              {
                issuer: source.study.issuer,
                patient_id: source.study.patient_id,
                mode: "oblique",
                allow_reduced: true,
                size: [160, 160],
                step_mm: 0.25,
                ...plane,
              },
              true,
              alive.current.signal,
            )
          }
        />
      )}
      <h3>저장</h3>
      <label>
        수정 사유
        <input
          value={reason}
          maxLength={500}
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
      <button
        type="button"
        disabled={!!busy || !!kept || !draft.dirty || !reason.trim()}
        onClick={() => void save()}
      >
        검토 후 저장
      </button>
    </section>
  );
}

/** Z rotation in degrees when the box only turns about the patient's head-foot axis, otherwise null. */
export function zAngle(axes: [Vec3, Vec3, Vec3] | Vec3[]): number | null {
  const [a, b, c] = axes;
  if (Math.abs(c[2]) < 0.9999 || Math.abs(a[2]) > 1e-4 || Math.abs(b[2]) > 1e-4) return null;
  if (c[2] < 0) return null; // a left-handed or upside-down box cannot be typed as a Z turn
  return (Math.atan2(a[1], a[0]) * 180) / Math.PI;
}

const MAX_AXIS_ANGLE_DEG = 20;
const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const minus = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const scale = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
const unit = (a: Vec3): Vec3 | null => {
  const n = Math.hypot(...a);
  return n > 1e-9 && a.every(Number.isFinite) ? scale(a, 1 / n) : null;
};
const cross = (a: Vec3, b: Vec3): Vec3 => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];

/**
 * Anatomical names for the box axes (#105 B2.2), same rule as plugins/dental_measurement/anatomy.py.
 * The arch tangent comes from the curve segment nearest the box (projected across the head-foot direction) and
 * the height from the curve's `up`. Every box axis must lie within 20 degrees of one of them; otherwise, or
 * without a curve, the generic names stay. The curve is the user's or the automatic one; nothing is imported
 * from the panorama plugin.
 */
export function axisNames(
  card: DentalCard,
  arch: DentalDraft["arch"],
): { names: [string, string, string]; anatomical: boolean } {
  const generic = { names: ["축1", "축2", "축3"] as [string, string, string], anatomical: false };
  const points = arch?.control_points ?? [];
  const up = unit(arch?.up ?? [0, 0, 1]);
  if (points.length < 2 || !up) return generic;
  const flat = (p: Vec3) => minus(p, scale(up, dot(p, up)));
  const centre = flat(card.finding.center_mm);
  let best: { distance: number; tangent: Vec3 } | null = null;
  for (let n = 0; n + 1 < points.length; n++) {
    const a = flat(points[n]),
      b = flat(points[n + 1]),
      ab = minus(b, a),
      length2 = dot(ab, ab);
    if (length2 < 1e-12) continue;
    const t = Math.max(0, Math.min(1, dot(minus(centre, a), ab) / length2));
    const distance = Math.hypot(...minus(centre, [a[0] + ab[0] * t, a[1] + ab[1] * t, a[2] + ab[2] * t]));
    if (!best || distance < best.distance) best = { distance, tangent: ab };
  }
  const tangent = best && unit(best.tangent);
  if (!tangent) return generic;
  const references: [string, Vec3][] = [
    ["근원심", tangent],
    ["높이", up],
    ["협설", cross(tangent, up)],
  ];
  const limit = Math.cos((MAX_AXIS_ANGLE_DEG * Math.PI) / 180);
  const names: string[] = [];
  for (const axis of card.finding.axes_lps) {
    const direction = unit(axis);
    if (!direction) return generic;
    const [name, cosine] = references
      .map(([n, r]) => [n, Math.abs(dot(direction, r))] as [string, number])
      .reduce((x, y) => (y[1] > x[1] ? y : x));
    if (cosine < limit || names.includes(name)) return generic;
    names.push(name);
  }
  return { names: names as [string, string, string], anatomical: true };
}

type Calibrated = DentalCard["measurement"] & {
  calibration_version?: string | null;
  calibration_samples?: number | null;
};

/** Error range text. A range is shown only with its calibration; a mock calibration says so (#105 B2.4). */
export function errorRange(card: DentalCard): string {
  const m = card.measurement as Calibrated;
  if (!m.error_mm) return "오차 범위 미산출";
  const range = m.error_mm.map((v) => `±${v.toFixed(1)}`).join(" / ") + " mm";
  if (m.reliability === "mock") return `모의 보정 ${range} (실제 보정 아님)`;
  const basis = `보정 ${m.calibration_version ?? "?"}, 표본 ${m.calibration_samples ?? "?"}명`;
  if (m.reliability === "low") return `오차 범위 ${range} · 낮은 신뢰도, 먼저 확인 (${basis})`;
  if (m.reliability === "calibrated") return `오차 범위 ${range} (${basis})`;
  return "오차 범위 미산출";
}

/** Cards with a calibrated low reliability first; an uncalibrated card is not "low" (#105 B3.1). */
export function reviewFirst(cards: DentalCard[]): DentalCard[] {
  return [...cards].sort(
    (a, b) => Number(b.measurement.reliability === "low") - Number(a.measurement.reliability === "low"),
  );
}
