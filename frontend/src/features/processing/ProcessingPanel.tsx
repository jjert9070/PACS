import { useState } from "react";
import { ApiClient, ApiError, segment } from "../../shared/api";
import { canonicalJson } from "../../shared/lib/canonical-json";
import {
  acceptReview,
  annotationSignature,
  assertFrameContext,
  refKey,
  reviewDirty,
  reviewRequest,
  reviewSignature,
} from "../../entities/report";
import type {
  DrawingOverlay,
  FrameDraft,
  RoiEvaluation,
  ReviewSnapshot,
  SaveResult,
} from "../../entities";

function clampRoiBounds(
  raw: [number, number, number, number],
  maxW: number,
  maxH: number,
): [number, number, number, number] {
  const x0 = Math.max(0, Math.min(maxW - 1, Math.floor(Math.min(raw[0], raw[2]))));
  const y0 = Math.max(0, Math.min(maxH - 1, Math.floor(Math.min(raw[1], raw[3]))));
  const x1 = Math.max(x0 + 1, Math.min(maxW, Math.ceil(Math.max(raw[0], raw[2]))));
  const y1 = Math.max(y0 + 1, Math.min(maxH, Math.ceil(Math.max(raw[1], raw[3]))));
  return [x0, y0, x1, y1];
}

function getDrawingRoiBounds(
  d: DrawingOverlay,
  maxW: number,
  maxH: number,
): [number, number, number, number] | null {
  if (d.kind === "ellipse") {
    return clampRoiBounds(d.bounds, maxW, maxH);
  }
  if (
    d.kind === "polygon" ||
    d.kind === "freehand_roi" ||
    d.kind === "magic_wand"
  ) {
    if (!d.points.length) return null;
    const xs = d.points.map((p) => p[0]);
    const ys = d.points.map((p) => p[1]);
    return clampRoiBounds(
      [Math.min(...xs), Math.min(...ys), Math.max(...xs) + 1, Math.max(...ys) + 1],
      maxW,
      maxH,
    );
  }
  if (d.kind === "circle3") {
    const r = Math.max(1, d.radiusPx);
    return clampRoiBounds(
      [d.center[0] - r, d.center[1] - r, d.center[0] + r, d.center[1] + r],
      maxW,
      maxH,
    );
  }
  return null;
}

const algorithms = {
  gaussian_blur: {
    label: "가우시안 블러",
    key: "radius",
    min: 0,
    max: 20,
    step: 0.1,
    initial: 1,
  },
  gamma_correction: {
    label: "감마 보정",
    key: "gamma",
    min: 0.1,
    max: 10,
    step: 0.1,
    initial: 1,
  },
  threshold_segmentation: {
    label: "임계값 분할",
    key: "threshold",
    min: 0,
    max: 255,
    step: 1,
    initial: 128,
  },
};
export function ProcessingPanel({
  frame,
  api,
  onUpdate,
  onDisplay,
  onError,
}: {
  frame: FrameDraft;
  api: ApiClient;
  onUpdate: (update: (frame: FrameDraft) => FrameDraft) => void;
  onDisplay: (mode: "original" | "processed" | "compare") => void;
  onError: (error: Error) => void;
}) {
  const [algorithm, setAlgorithm] = useState<keyof typeof algorithms | "none">(
      "gaussian_blur",
    ),
    [value, setValue] = useState(1),
    [enabled, setEnabled] = useState(!!frame.evaluation?.roi),
    [bounds, setBounds] = useState(
      frame.evaluation?.roi || [
        0,
        0,
        Math.min(32, frame.ref.width),
        Math.min(32, frame.ref.height),
      ],
    ),
    [busy, setBusy] = useState(false),
    [message, setMessage] = useState(""),
    [reviewId, setReviewId] = useState(frame.reviewId),
    [revision, setRevision] = useState("");
  const evaluation = frame.evaluation,
    info = algorithm === "none" ? null : algorithms[algorithm],
    stats = evaluation?.roi_statistics,
    compat = frame.processingCompatibility;
  async function apply() {
    setBusy(true);
    setMessage("");
    const sourceRef = structuredClone(frame.ref);
    try {
      if (!frame.context)
        throw new Error("원본 프레임 문맥을 먼저 불러오세요.");
      if (
        enabled &&
        (!bounds.every(Number.isInteger) ||
          bounds[0] < 0 ||
          bounds[1] < 0 ||
          bounds[0] >= bounds[2] ||
          bounds[1] >= bounds[3] ||
          bounds[2] > frame.ref.width ||
          bounds[3] > frame.ref.height)
      )
        throw new Error("ROI 좌표와 원본 범위를 확인하세요.");
      const result = await api.post<RoiEvaluation>("/roi/evaluate", {
        source_ref: sourceRef,
        roi: enabled ? bounds : null,
        algorithm_id: algorithm === "none" ? null : algorithm,
        parameters: info ? { [info.key]: value } : null,
      });
      if (
        refKey(result.source_ref) !== refKey(sourceRef) ||
        canonicalJson(result.display_mapping) !==
          canonicalJson(frame.context.display_mapping)
      )
        throw new Error("서버 ROI 결과와 원본 문맥이 다릅니다.");
      onUpdate((current) => ({
        ...current,
        evaluation: result,
        processingAsSaved: false,
        processingCompatibility: null,
      }));
      // QA: show the new result right away; otherwise the image looks unchanged after applying.
      if (result.result_png_base64) onDisplay("processed");
      setMessage("B 서버 계산 완료 · 검토 저장 전 상태");
    } catch (error) {
      onError(error as Error);
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    setBusy(true);
    setMessage("");
    try {
      const request = frame.pendingReview
        ? {
            ...frame.pendingReview,
            wire_display_mapping:
              frame.pendingReview.wire_display_mapping ||
              frame.context?.display_mapping_json,
          }
        : reviewRequest(frame);
      onUpdate((current) => ({ ...current, pendingReview: request }));
      try {
        const result = await api.post<SaveResult<ReviewSnapshot>>(
          "/reviews",
          request,
        );
        if (!["saved", "reused"].includes(result.status))
          throw new Error(`검토 저장 미확정: ${result.code}`);
        onUpdate((current) => acceptReview(current, result, request));
        setMessage(
          result.status === "reused"
            ? "동일 요청 저장 결과 확인"
            : "검토 저장 완료",
        );
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) {
          const result = await api.post<{ snapshot: ReviewSnapshot }>(
            `/reviews/${segment(request.draft.review_id)}/load`,
            { source_ref: request.draft.source_ref },
          );
          if (
            result.snapshot &&
            refKey(result.snapshot.source_ref) === refKey(frame.ref)
          )
            onUpdate((current) => ({
              ...current,
              reviewLatest: result.snapshot,
            }));
        }
        throw error;
      }
    } catch (error) {
      onError(error as Error);
    } finally {
      setBusy(false);
    }
  }
  async function load() {
    if (!/^[a-f0-9]{32}$/.test(reviewId)) {
      setMessage("검토 ID는 32자리 소문자 16진수입니다.");
      return;
    }
    if (
      revision &&
      (!Number.isInteger(Number(revision)) || Number(revision) < 1)
    ) {
      setMessage("버전은 1 이상의 정수입니다.");
      return;
    }
    const dirty =
      reviewDirty(frame) ||
      annotationSignature(frame.annotations) !== frame.baseline;
    if (dirty) {
      setConfirmLoad(true);
      return;
    }
    await loadConfirmed();
  }
  const [confirmLoad, setConfirmLoad] = useState(false);
  async function loadConfirmed() {
    setConfirmLoad(false);
    setBusy(true);
    setMessage("");
    try {
      const result = await api.post<any>(`/reviews/${segment(reviewId)}/load`, {
        source_ref: frame.ref,
        ...(revision ? { revision: Number(revision) } : {}),
      });
      const saved = result.snapshot as ReviewSnapshot;
      if (
        !saved ||
        refKey(saved.source_ref) !== refKey(frame.ref) ||
        saved.review_id !== reviewId
      )
        throw new Error("검토 기록의 원본 또는 ID가 다릅니다.");
      const p = result.processing_result;
      const ev: RoiEvaluation = {
        source_ref: saved.source_ref,
        display_mapping: saved.display_mapping,
        roi: saved.roi,
        roi_statistics: saved.roi_statistics,
        processing: p
          ? {
              source_id: p.source_id,
              algorithm_id: p.algorithm_id,
              algorithm_version: p.algorithm_version,
              parameters: p.parameters,
              roi: p.roi,
              statistics: p.statistics,
              environment: p.environment,
            }
          : null,
        result_png_base64: p?.result_png_base64 || null,
      };
      onUpdate((current) => {
        const loaded = {
          ...current,
          ref: saved.source_ref,
          annotations: saved.annotations,
          baseline: annotationSignature(saved.annotations),
          reviewId: saved.review_id,
          version: saved.version_token,
          revision: saved.revision,
          evaluation: ev,
          pendingReview: null,
          reviewSaved: saved,
          reviewLatest: null,
          processingAsSaved: true,
          processingCompatibility: p?.compatibility || null,
        };
        return { ...loaded, reviewBaseline: reviewSignature(loaded) };
      });
      setMessage(
        `저장된 검토 Rev ${saved.revision} 복원 · 자동 재실행하지 않았습니다.`,
      );
    } catch (error) {
      onError(error as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="panel-content processing-panel"
      aria-label="ROI 및 처리 결과"
    >
      <div className="panel-heading">
        <h2>ROI / 영상 처리</h2>
        <span className={`badge ${reviewDirty(frame) ? "warning" : "good"}`}>
          {frame.pendingReview
            ? "저장 미확정"
            : reviewDirty(frame)
              ? "미저장 처리"
              : frame.revision
                ? `검토 Rev ${frame.revision}`
                : "새 검토"}
        </span>
      </div>
      <p className="hint">
        서버가 확인한 원본 기본 표시에서 계산합니다. 보기 W/L과 원본 픽셀은
        분리됩니다.
      </p>
      {!frame.context && (
        <p className="warning" role="status">
          원본 프레임 문맥을 불러오는 중이거나 조회에 실패했습니다. 상단 안내를
          확인하세요.
        </p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void apply();
        }}
      >
        <label>
          알고리즘
          <select
            value={algorithm}
            onChange={(e) => {
              const a = e.target.value as typeof algorithm;
              setAlgorithm(a);
              if (a !== "none") setValue(algorithms[a].initial);
            }}
          >
            <option value="none">처리 없이 ROI 통계만</option>
            {Object.entries(algorithms).map(([key, alg]) => (
              <option key={key} value={key}>
                {alg.label}
              </option>
            ))}
          </select>
        </label>
        {info && (
          <label>
            {info.label} 설정 ({info.key})
            <input
              type="number"
              required
              min={info.min}
              max={info.max}
              step={info.step}
              value={value}
              onChange={(e) => setValue(Number(e.target.value))}
            />
          </label>
        )}
        <label className="check-label">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
          ROI 범위 사용
        </label>
        {enabled && (
          <div className="coordinate-inputs">
            {[
              "ROI left",
              "ROI top",
              "ROI right (미포함)",
              "ROI bottom (미포함)",
            ].map((label, index) => (
              <label key={label}>
                {label}
                <input
                  type="number"
                  required
                  step={1}
                  min={index < 2 ? 0 : 1}
                  max={index % 2 ? frame.ref.height : frame.ref.width}
                  value={bounds[index]}
                  onChange={(e) =>
                    setBounds((old) =>
                      old.map((v, i) =>
                        i === index ? Number(e.target.value) : v,
                      ),
                    )
                  }
                />
              </label>
            ))}
          </div>
        )}
        <div className="actions wrap">
          <button className="primary" disabled={busy || !frame.context}>
            {busy ? "요청 중…" : "B 서버 적용"}
          </button>
          <button
            type="button"
            onClick={() => {
              const rectangle = [...frame.annotations]
                .reverse()
                .find((a) => a.kind === "rectangle");
              if (rectangle?.kind === "rectangle") {
                setEnabled(true);
                setBounds([...rectangle.bounds]);
                setMessage(
                  "마지막 사각형의 원본 좌표를 입력했습니다. 적용을 눌러 계산하세요.",
                );
                return;
              }
              const roiDrawing = [...(frame.drawings || [])]
                .reverse()
                .find((d) =>
                  ["ellipse", "polygon", "freehand_roi", "magic_wand", "circle3"].includes(
                    d.kind,
                  ),
                );
              if (roiDrawing) {
                const b = getDrawingRoiBounds(
                  roiDrawing,
                  frame.ref.width,
                  frame.ref.height,
                );
                if (b) {
                  setEnabled(true);
                  setBounds(b);
                  setMessage(
                    `그린 ROI 도형(${roiDrawing.kind})의 영역 좌표를 입력했습니다. 적용을 눌러 계산하세요.`,
                  );
                  return;
                }
              }
              setMessage(
                "먼저 원본에 ROI 도형(사각형, 타원, 다각형, 자유곡선, 매직완드)을 그리세요.",
              );
            }}
          >
            그린 사각형 사용
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setEnabled(false);
              onUpdate((current) => ({
                ...current,
                evaluation: null,
                processingCompatibility: null,
                processingAsSaved: false,
              }));
              onDisplay("original");
            }}
          >
            ROI / 처리 해제
          </button>
        </div>
        {(() => {
          const rectShapes = frame.annotations
            .filter((a) => a.kind === "rectangle")
            .map((a, idx) => ({
              id: a.annotation_id,
              title: `사각형 ROI #${idx + 1}`,
              bounds: a.bounds as [number, number, number, number],
              statsText:
                a.measurement.physical_value !== null &&
                a.measurement.physical_unit
                  ? `${a.measurement.physical_value.toFixed(1)} ${a.measurement.physical_unit}`
                  : `${a.measurement.pixel_value.toFixed(0)} ${a.measurement.pixel_unit}`,
            }));
          const drawShapes = (frame.drawings || [])
            .map((d, idx) => {
              const b = getDrawingRoiBounds(d, frame.ref.width, frame.ref.height);
              if (!b) return null;
              const kindLabel =
                d.kind === "ellipse"
                  ? "타원 ROI"
                  : d.kind === "polygon"
                    ? "다각형 ROI"
                    : d.kind === "freehand_roi"
                      ? "자유곡선 ROI"
                      : d.kind === "magic_wand"
                        ? "매직완드 ROI"
                        : "원형 ROI";
              const st =
                "stats" in d && d.stats
                  ? `Mean ${d.stats.mean} / SD ${d.stats.std} (N=${d.stats.count})`
                  : "label" in d && d.label
                    ? d.label
                    : "";
              return {
                id: d.id,
                title: `${kindLabel} #${idx + 1}`,
                bounds: b,
                statsText: st,
              };
            })
            .filter((item): item is NonNullable<typeof item> => item !== null);
          const allRois = [...rectShapes, ...drawShapes];
          if (allRois.length === 0) return null;
          return (
            <div
              className="roi-shape-picker"
              style={{
                marginTop: 8,
                padding: "8px 10px",
                borderRadius: 8,
                background: "rgba(15, 23, 42, 0.65)",
                border: "1px solid rgba(56, 189, 248, 0.25)",
              }}
            >
              <div
                style={{
                  fontSize: 11.5,
                  color: "#94a3b8",
                  marginBottom: 6,
                  fontWeight: 600,
                }}
              >
                그린 ROI 도형 선택 (사각형, 타원, 다각형, 자유곡선, 매직완드 모두 지원)
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {allRois.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="preset-pill"
                    style={{ fontSize: 11.5, textAlign: "left" }}
                    onClick={() => {
                      setEnabled(true);
                      setBounds([...item.bounds]);
                      setMessage(
                        `${item.title} 범위 [${item.bounds.join(", ")}]를 ROI로 선택했습니다.`,
                      );
                    }}
                  >
                    <strong>{item.title}</strong>
                    {item.statsText ? ` (${item.statsText})` : ""}
                  </button>
                ))}
              </div>
            </div>
          );
        })()}
      </form>
      <div className="actions wrap">
        <button onClick={() => onDisplay("original")}>원본 보기</button>
        <button
          disabled={!evaluation?.result_png_base64}
          onClick={() => onDisplay("processed")}
        >
          처리 결과 보기
        </button>
        <button
          disabled={!evaluation?.result_png_base64}
          onClick={() => onDisplay("compare")}
        >
          원본 / 처리 비교
        </button>
      </div>
      {evaluation?.processing && (
        <p className="badge">
          {frame.processingAsSaved
            ? `저장 당시 결과 · Rev ${frame.revision}`
            : "현재 적용 결과"}{" "}
          · {evaluation.processing.algorithm_id}{" "}
          {evaluation.processing.algorithm_version}
        </p>
      )}
      {evaluation?.result_png_base64 ? (
        <img
          className="result-preview"
          src={"data:image/png;base64," + evaluation.result_png_base64}
          alt={`${frame.processingAsSaved ? "저장 당시" : "현재"} 처리 결과 ${evaluation.processing?.algorithm_id || ""}`}
          onError={() =>
            onError(
              new Error(
                "처리 결과 PNG를 읽지 못했습니다. 정상 영상으로 취급하지 않습니다.",
              ),
            )
          }
        />
      ) : (
        <p className="hint">
          처리 결과 미리보기가 없습니다. 원본 또는 적용·복원 상태를 확인하세요.
        </p>
      )}
      {compat && (
        <section className="compatibility">
          <h3>P03 저장 결과 호환성</h3>
          <p>
            {compat.status} · 실행 환경 {compat.environment_status}
          </p>
          {[...compat.reasons, ...compat.environment_notes].map(
            (reason, index) => (
              <p key={index}>{reason}</p>
            ),
          )}
          <button
            disabled={compat.status !== "supported" || !evaluation?.processing}
            onClick={() => {
              const p = evaluation?.processing;
              if (p && p.algorithm_id in algorithms) {
                const a = p.algorithm_id as keyof typeof algorithms;
                setAlgorithm(a);
                setValue(p.parameters[algorithms[a].key]);
                setEnabled(!!p.roi);
                if (p.roi) setBounds([...p.roi]);
                setMessage(
                  "지원되는 설정만 복원했습니다. 재실행은 적용 버튼을 누르세요.",
                );
              }
            }}
          >
            저장 설정만 복원
          </button>
        </section>
      )}
      {stats && (
        <section aria-label="ROI 통계">
          <h3>ROI 통계 · B 서버 값</h3>
          <p>
            원본 좌표 [{stats.bounds?.join(", ")}] · {stats.width} ×{" "}
            {stats.height} px
          </p>
          <table>
            <caption>8비트 표시 밝기 통계 · HU와 구분</caption>
            <thead>
              <tr>
                <th>항목</th>
                <th>원본</th>
                <th>처리 결과</th>
              </tr>
            </thead>
            <tbody>
              {[
                ["평균", "mean"],
                ["모집단 분산", "population_variance"],
                ["픽셀 수", "pixel_count"],
              ].map(([label, key]) => (
                <tr key={key}>
                  <th>{label}</th>
                  <td>{stats.original?.[key] ?? "미상"}</td>
                  <td>{stats.result?.[key] ?? "처리 없음"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <details>
            <summary>통계 정의 / provenance</summary>
            <pre>{JSON.stringify(stats, null, 2)}</pre>
          </details>
        </section>
      )}
      <h3>검토 저장 / 재열기</h3>
      <button
        className="primary full"
        disabled={busy || !frame.context}
        onClick={() => void save()}
      >
        {frame.pendingReview
          ? "같은 검토 요청 재시도"
          : "검토와 처리 결과 저장"}
      </button>
      {frame.pendingReview && (
        <p className="warning">
          전송한 주석·ROI·처리 설정과 작업 ID를 보존했습니다. 파일만 저장된
          응답을 완료로 표시하지 않습니다.
        </p>
      )}
      {frame.reviewLatest && (
        <div className="conflict" role="alert">
          <h3>검토 저장 충돌 · 초안 유지</h3>
          <p>최신 Rev {frame.reviewLatest.revision}</p>
          <details>
            <summary>최신 주석 / ROI / 처리</summary>
            <pre>
              {JSON.stringify(
                {
                  annotations: frame.reviewLatest.annotations,
                  roi: frame.reviewLatest.roi,
                  processing: frame.reviewLatest.processing,
                },
                null,
                2,
              )}
            </pre>
          </details>
          <button
            onClick={() =>
              onUpdate((current) =>
                current.reviewLatest
                  ? {
                      ...current,
                      version: current.reviewLatest.version_token,
                      revision: current.reviewLatest.revision,
                      reviewLatest: null,
                      pendingReview: null,
                    }
                  : current,
              )
            }
          >
            최신 버전 기준으로 현재 초안 준비
          </button>
        </div>
      )}
      <label>
        검토 ID
        <input
          value={reviewId}
          pattern="[a-f0-9]{32}"
          onChange={(e) => setReviewId(e.target.value.trim())}
        />
      </label>
      <label>
        열 버전 (비우면 최신)
        <input
          type="number"
          min={1}
          step={1}
          value={revision}
          onChange={(e) => setRevision(e.target.value)}
        />
      </label>
      <button disabled={busy || !frame.context} onClick={() => void load()}>
        저장된 검토 / 처리 결과 열기
      </button>
      {confirmLoad && (
        <div className="conflict" role="alert">
          <p>
            현재 검토의 미저장 주석·처리 결과를 폐기하고 저장 버전을 열까요?
            보고서 메모는 유지합니다.
          </p>
          <button onClick={() => setConfirmLoad(false)}>계속 편집</button>
          <button onClick={() => void loadConfirmed()}>
            검토 초안 폐기 후 열기
          </button>
        </div>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  );
}
