import { useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import {
  depthText,
  guideIndexOf,
  guideToLps,
  lpsToGuide,
  type ArchSpec,
  type AutoCurveResult,
  type DentalDraft,
  type Guide,
  type LocateResult,
  type PanoramaResult,
  type Send,
  type Vec3,
} from "./dental";
import { readToothNotes, writeToothNote } from "./panoramaToothNotes";

type Pixel = [number, number];
type PanoramaSectionProps = {
  draft: DentalDraft;
  busy: boolean;
  run: (label: string, work: () => Promise<void>) => Promise<void>;
  send: Send;
  onArch: (arch: ArchSpec) => void;
  onMove: (point: Vec3) => void;
  crossSection: (plane: LocateResult["cross_section"]) => Promise<{ png_b64: string }>;
  toothNoteScope?: readonly string[];
};

type PanoramaSelection = {
  scope: string;
  result: PanoramaResult;
  builtFrom: string;
  place: LocateResult | null;
  section: string;
};

// A series draft survives a 2D/MPR switch, even though the dental panel unmounts.
// Keep derived images in memory and release them when their draft source is discarded.
const selections = new WeakMap<DentalDraft["source"], PanoramaSelection>();

export function PanoramaSection(props: PanoramaSectionProps) {
  const key = JSON.stringify([props.toothNoteScope, props.draft.source.source_snapshot_id]);
  return <PanoramaSource key={key} {...props} ownerScope={props.toothNoteScope ? key : ""} />;
}

function PanoramaSource({
  draft,
  busy,
  run,
  send,
  onArch,
  onMove,
  crossSection,
  toothNoteScope,
  ownerScope,
}: PanoramaSectionProps & { ownerScope: string }) {
  const [restored] = useState(() => {
    const cached = selections.get(draft.source);
    return ownerScope && cached?.scope === ownerScope ? cached : null;
  });
  const [guideView, setGuideView] = useState<{ guide: Guide; slab: number } | null>(null),
    [slab, setSlab] = useState(10),
    [points, setPoints] = useState<Pixel[]>([]),
    [above, setAbove] = useState(20),
    [below, setBelow] = useState(20),
    [step, setStep] = useState(0.3),
    [thickness, setThickness] = useState(8),
    [mode, setMode] = useState<ArchSpec["mode"]>("mean"),
    [result, setResult] = useState<PanoramaResult | null>(restored?.result ?? null),
    [builtFrom, setBuiltFrom] = useState(restored?.builtFrom ?? ""),
    [place, setPlace] = useState<LocateResult | null>(restored?.place ?? null),
    [section, setSection] = useState(restored?.section ?? ""),
    [autoNotice, setAutoNotice] = useState("");
  const drag = useRef<number | null>(null);
  const clicks = useRef(0);
  const building = useRef(false);
  // QA U1: a new panorama lands at the bottom of the scrolling reading panel. Once the image has
  // decoded (its height is unknown before that), scroll it into view.
  const resultImage = useRef<HTMLDivElement>(null);
  const revealResult = useRef(false);
  const guide = guideView?.guide;
  const snapshot = draft.source.source_snapshot_id;
  const noteScope = toothNoteScope && [...toothNoteScope, snapshot];
  const [toothNotes, setToothNotes] = useState(() => noteScope ? readToothNotes(noteScope) : []);
  const [toothNumber, setToothNumber] = useState("");
  const [noteError, setNoteError] = useState("");
  useLayoutEffect(() => () => { clicks.current++; }, []);
  useLayoutEffect(() => {
    if (ownerScope && result) {
      selections.set(draft.source, { scope: ownerScope, result, builtFrom, place, section });
    }
  }, [draft.source, ownerScope, result, builtFrom, place, section]);

  function changeToothNote(number: number, point: Vec3 | null) {
    if (!noteScope) return;
    if (!writeToothNote(noteScope, number, point)) {
      setNoteError("이 기기에 치아 번호를 저장하지 못했습니다.");
      return;
    }
    setToothNotes(readToothNotes(noteScope));
    setNoteError("");
    if (point) setToothNumber("");
  }

  const loadGuide = (index: number | null, slabMm = slab) =>
    run("축상 영상 불러오는 중", async () => {
      setAutoNotice("");
      const loaded = await send<Guide>("dental-panorama/guide", { index, slab_mm: slabMm });
      setGuideView({ guide: loaded, slab: slabMm });
    });
  const extractAuto = () =>
    run("치열 곡선 자동 추출 중", async () => {
      if (!guide) return;
      setAutoNotice("");
      const answer = await send<AutoCurveResult>("dental-panorama/auto-curve", {
        index: guide.index,
        slab_mm: slab,
      });
      if (answer.status === "unavailable" || answer.control_points.length < 3) {
        setAutoNotice(
          answer.fallback?.message ?? "자동 곡선 추출에 실패했습니다. 수동으로 점을 찍어 주세요.",
        );
        return;
      }
      setPoints(answer.control_points.map((p) => lpsToGuide(guide, p)));
      setAutoNotice(
        `자동 곡선 후보(${answer.control_points.length}점)를 추출했습니다. 필요하면 점을 끌어 수동으로 수정하세요.`,
      );
    });
  const restore = () =>
    run("저장된 곡선 불러오는 중", async () => {
      const arch = draft.arch;
      if (!arch) return;
      let view = await send<Guide>("dental-panorama/guide", { index: null, slab_mm: slab });
      const index = guideIndexOf(view, arch.control_points[0]);
      if (index !== view.index)
        view = await send<Guide>("dental-panorama/guide", { index, slab_mm: slab });
      setGuideView({ guide: view, slab });
      setPoints(arch.control_points.map((p) => lpsToGuide(view, p)));
      setAbove(arch.above_mm);
      setBelow(arch.below_mm);
      setStep(arch.step_mm);
      setThickness(arch.thickness_mm || 8);
      setMode(arch.mode);
    });
  const findings = draft.cards.map((card) => card.finding);
  const cardsKey = JSON.stringify(findings);
  const build = () =>
    run("파노라마 만드는 중", async () => {
      if (!guide || guide.source.source_snapshot_id !== snapshot || building.current) return;
      const curve: ArchSpec = {
        control_points: points.map(([row, col]) => guideToLps(guide, row, col)),
        above_mm: above,
        below_mm: below,
        step_mm: step,
        thickness_mm: mode === "single" ? 0 : thickness,
        mode,
      };
      building.current = true;
      const generation = ++clicks.current;
      setPlace(null);
      setSection("");
      try {
        const made = await send<PanoramaResult>("dental-panorama/reconstruct", { curve, findings });
        if (generation !== clicks.current || made.source.source_snapshot_id !== snapshot) return;
        revealResult.current = true;
        setResult(made);
        setBuiltFrom(cardsKey);
        onArch({
          control_points: made.spec.control_points,
          above_mm: made.spec.above_mm,
          below_mm: made.spec.below_mm,
          step_mm: made.spec.step_mm,
          thickness_mm: made.spec.thickness_mm,
          mode: made.spec.mode,
        });
      } finally {
        building.current = false;
      }
    });
  const locate = (row: number, col: number) => {
    if (!result || building.current) return;
    const click = ++clicks.current;
    setPlace(null);
    setSection("");
    void run("위치 확인 중", async () => {
      try {
        const found = await send<LocateResult>("dental-panorama/locate", {
          artifact_id: result.artifact_id,
          row,
          col,
        });
        if (
          click !== clicks.current ||
          found.artifact_id !== result.artifact_id ||
          found.sampling_id !== result.sampling_id ||
          found.series_uid !== result.source.series_uid
        ) return;
        setPlace(found);
        onMove(found.point_lps);
        const image = await crossSection(found.cross_section);
        if (click === clicks.current) setSection(image.png_b64);
      } catch (error) {
        if (click === clicks.current) throw error;
      }
    });
  };
  const toPixel = (e: PointerEvent<SVGSVGElement>, width: number, height: number): Pixel => {
    const box = e.currentTarget.getBoundingClientRect();
    const col = ((e.clientX - box.left) / Math.max(1, box.width)) * width - 0.5;
    const row = ((e.clientY - box.top) / Math.max(1, box.height)) * height - 0.5;
    return [
      Math.max(0, Math.min(height - 1, row)),
      Math.max(0, Math.min(width - 1, col)),
    ];
  };
  return (
    <>
      <h3>파노라마 (CPR)</h3>
      <div className="dental-row">
        <button type="button" disabled={busy} onClick={() => void loadGuide(guide?.index ?? null)}>
          축상 영상 열기
        </button>
        {draft.arch && (
          <button type="button" disabled={busy} onClick={() => void restore()}>
            저장된 곡선 열기
          </button>
        )}
      </div>
      {guide && (
        <>
          <div className="dental-row">
            <label>
              단면 {guide.index + 1}/{guide.slice_count}
              <input
                key={guide.index}
                aria-label="축상 단면"
                type="number"
                min={1}
                max={guide.slice_count}
                defaultValue={guide.index + 1}
                disabled={busy}
                onBlur={(e) => {
                  const index = Math.round(Number(e.target.value)) - 1;
                  if (Number.isFinite(index) && index !== guide.index) {
                    setPoints([]);
                    void loadGuide(index);
                  }
                }}
              />
            </label>
            <label>
              투영 두께 mm
              <input
                aria-label="축상 투영 두께"
                type="number"
                min={0}
                max={30}
                value={slab}
                onChange={(e) => setSlab(Number(e.target.value))}
                onBlur={() => {
                  if (guideView?.slab !== slab) void loadGuide(guide.index);
                }}
              />
            </label>
          </div>
          <p className="hint">
            확인할 턱의 축상 단면을 선택하세요. 자동 추출은 상악·하악을 판별하지 않습니다.
            수동으로 그리려면 치열을 따라 점을 3개 이상 찍으세요. 점은 끌어서 옮길 수 있고, 단면을 바꾸면 점이 지워집니다.
          </p>
          <div className="dental-image">
            <img src={"data:image/png;base64," + guide.png_b64} alt="치열 곡선을 그릴 축상 투영 영상" />
            <svg
              aria-label="치열 곡선"
              viewBox={`-0.5 -0.5 ${guide.width} ${guide.height}`}
              preserveAspectRatio="none"
              onPointerDown={(e) => {
                if (busy || e.button !== 0) return;
                const at = toPixel(e, guide.width, guide.height);
                const reach = guide.width / 40;
                const near = points.findIndex(
                  ([r, c]) => Math.hypot(r - at[0], c - at[1]) <= reach,
                );
                drag.current = near >= 0 ? near : points.length;
                if (near < 0) setPoints((old) => [...old, at]);
                e.currentTarget.setPointerCapture?.(e.pointerId);
              }}
              onPointerMove={(e) => {
                const n = drag.current;
                if (n === null) return;
                const at = toPixel(e, guide.width, guide.height);
                setPoints((old) => old.map((p, j) => (j === n ? at : p)));
              }}
              onPointerUp={() => (drag.current = null)}
              onPointerCancel={() => (drag.current = null)}
            >
              <polyline
                points={points.map(([r, c]) => `${c},${r}`).join(" ")}
                fill="none"
                stroke="#22d3ee"
                vectorEffect="non-scaling-stroke"
              />
              {points.map(([r, c], n) => (
                <circle key={n} cx={c} cy={r} r={guide.width / 80} fill="#fde047" />
              ))}
            </svg>
          </div>
          <div className="dental-row">
            <button type="button" disabled={busy} onClick={() => void extractAuto()}>
              자동 곡선 추출
            </button>
            <button
              type="button"
              disabled={busy || !points.length}
              onClick={() => setPoints((old) => old.slice(0, -1))}
            >
              마지막 점 취소
            </button>
            <button type="button" disabled={busy || !points.length} onClick={() => setPoints([])}>
              점 모두 지우기
            </button>
          </div>
          {autoNotice && <p className="hint" role="status">{autoNotice}</p>}
          <div className="dental-row">
            {(
              [
                ["위 mm", above, setAbove],
                ["아래 mm", below, setBelow],
                ["간격 mm", step, setStep],
                ["두께 mm", thickness, setThickness],
              ] as const
            ).map(([label, value, change]) => (
              <label key={label}>
                {label}
                <input
                  aria-label={label}
                  type="number"
                  step="any"
                  value={value}
                  disabled={label === "두께 mm" && mode === "single"}
                  onChange={(e) => change(Number(e.target.value))}
                />
              </label>
            ))}
            <label>
              투영
              <select
                aria-label="파노라마 투영"
                value={mode}
                onChange={(e) => setMode(e.target.value as ArchSpec["mode"])}
              >
                <option value="mean">평균</option>
                <option value="max">최대</option>
                <option value="single">단일 면</option>
              </select>
            </label>
          </div>
          <button
            type="button"
            disabled={busy || points.length < 3}
            onClick={() => void build()}
          >
            파노라마 만들기
          </button>
        </>
      )}
      {result && (
        <>
          <p className="hint">
            왼쪽이 환자의 오른쪽입니다. 두께 {result.sampled_thickness_mm.toFixed(1)} mm · 유효 영역{" "}
            {(result.valid_fraction * 100).toFixed(0)}%
          </p>
          {builtFrom !== cardsKey && (
            <p className="warning" role="status">
              계측 결과가 바뀌었습니다. 표시를 맞추려면 파노라마를 다시 만드세요.
            </p>
          )}
          <div className="dental-image" ref={resultImage}>
            <img
              src={"data:image/png;base64," + result.png_b64}
              alt="재구성한 파노라마"
              onLoad={() => {
                if (!revealResult.current) return;
                revealResult.current = false;
                resultImage.current?.scrollIntoView?.({ block: "nearest" });
              }}
            />
            <svg
              aria-label="파노라마 위치 선택"
              viewBox={`-0.5 -0.5 ${result.width} ${result.height}`}
              preserveAspectRatio="none"
              onPointerDown={(e) => {
                if (e.button === 0) locate(...toPixel(e, result.width, result.height));
              }}
            >
              {builtFrom === cardsKey &&
                result.overlay.map((mark) =>
                  mark.visible ? (
                    <rect
                      key={mark.finding_id}
                      data-finding={mark.finding_id}
                      x={mark.bounds[1]}
                      y={mark.bounds[0]}
                      width={mark.bounds[3] - mark.bounds[1]}
                      height={mark.bounds[2] - mark.bounds[0]}
                      fill="none"
                      stroke="#f59e0b"
                      strokeDasharray={mark.in_slab ? undefined : "4 3"}
                      vectorEffect="non-scaling-stroke"
                    />
                  ) : null,
                )}
              {place && <circle cx={place.col} cy={place.row} r={result.width / 120} fill="#f43f5e" />}
            </svg>
          </div>
          {result.overlay.some((m) => !m.visible) && (
            <p className="hint">
              파노라마에 표시할 수 없는 결과 {result.overlay.filter((m) => !m.visible).length}개가 있습니다.
            </p>
          )}
          {place && (
            <p role="status">
              LPS {place.point_lps.map((v) => v.toFixed(1)).join(", ")} mm · 깊이 {depthText(place)}
              {place.in_slab ? "" : " · 투영 두께 밖"}
            </p>
          )}
          {section && (
            <img
              className="dental-section"
              src={"data:image/png;base64," + section}
              alt="선택한 위치의 치열 단면"
            />
          )}
        </>
      )}
      {noteScope && (
        <>
          <h4>치아 번호 기록</h4>
          <p className="hint">파노라마에서 위치를 선택해 번호를 기록합니다. 이 기기의 같은 계정과 원본에서 다시 열 수 있습니다.</p>
          <div className="dental-row">
            <label>
              치아 번호 (1~99)
              <input
                inputMode="numeric"
                maxLength={2}
                value={toothNumber}
                onChange={(e) => setToothNumber(e.target.value)}
              />
            </label>
            <button type="button" disabled={busy || !place || !/^[1-9]\d?$/.test(toothNumber)}
              onClick={() => { if (place) changeToothNote(Number(toothNumber), place.point_lps); }}>
              선택 위치에 번호 기록
            </button>
          </div>
          {noteError && <p className="warning" role="alert">{noteError}</p>}
          {toothNotes.length > 0 && (
            <ul aria-label="기록한 치아 번호">
              {toothNotes.map(({ number, point }) => (
                <li key={number}>
                  치아 {number}{" "}
                  <button type="button" disabled={busy} onClick={() => {
                    clicks.current++;
                    setPlace(null);
                    setSection("");
                    onMove(point);
                  }}>치아 {number} 위치로 이동</button>{" "}
                  <button type="button" disabled={busy} onClick={() => changeToothNote(number, null)}>
                    치아 {number} 기록 지우기
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </>
  );
}
