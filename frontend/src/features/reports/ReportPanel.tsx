import { useEffect, useState } from "react";
import { Dialog } from "../../shared/ui";
import { frameDirty } from "../../entities/report";
import type { FrameDraft, ReportSnapshot, ReportState } from "../../entities";

export function ReportTemplatePreview() {
  return (
    <section aria-label="보고서 양식 미리보기" className="report-panel">
      <h2>보고서 양식</h2>
      <p>
        검사를 선택하면 환자·검사 정보와 대표 프레임을 연결해 작성할 수
        있습니다.
      </p>
      <dl>
        <dt>환자 / 검사</dt>
        <dd>선택 전</dd>
        <dt>대표 프레임</dt>
        <dd>선택 전</dd>
      </dl>
      <label>
        소견 양식
        <textarea
          readOnly
          rows={4}
          value={"검사 범위:\n비교 검사:\n관찰 소견:"}
        />
      </label>
      <label>
        결론 양식
        <textarea readOnly rows={3} value={"종합 소견:\n추가 확인 사항:"} />
      </label>
      <p>양식 미리보기는 저장되지 않습니다.</p>
    </section>
  );
}

export type ReportVersionRef = Pick<ReportSnapshot, "source_ref" | "report_id" | "revision">;

function VersionActions({ snapshot, onLoad, onPdf }: {
  snapshot: ReportSnapshot;
  onLoad: (version: ReportVersionRef) => void;
  onPdf: (version: ReportVersionRef) => void;
}) {
  const [revision, setRevision] = useState(String(snapshot.revision));
  const value = Number(revision);
  const valid = Number.isInteger(value) && value >= 1 && value <= snapshot.revision;
  const version = { report_id: snapshot.report_id, source_ref: snapshot.source_ref, revision: value };
  return (
    <div className="actions">
      {snapshot.revision > 1 && <label>열람할 버전 (1~{snapshot.revision})
        <input type="number" min={1} max={snapshot.revision} value={revision}
          onChange={(event) => setRevision(event.target.value)} />
      </label>}
      <button disabled={!valid} onClick={() => onLoad(version)}>해당 버전 열기</button>
      <button disabled={!valid} onClick={() => onPdf(version)}>PDF</button>
    </div>
  );
}

export function ReportPanel({
  frame,
  busy,
  onChange,
  onSave,
  onResetPending,
  onHistory,
  onLoad,
  onPdf,
  onRebase,
  onError,
}: {
  frame: FrameDraft;
  busy: boolean;
  onChange: (report: ReportState) => void;
  onSave: () => void;
  onResetPending: () => void;
  onHistory: () => Promise<ReportSnapshot[]>;
  onLoad: (snapshot: ReportVersionRef) => void;
  onPdf: (snapshot: ReportVersionRef, preview?: boolean) => void;
  onRebase: () => void;
  onError: (error: Error) => void;
}) {
  const [history, setHistory] = useState<ReportSnapshot[] | null>(null),
    [loading, setLoading] = useState(false),
    [template, setTemplate] = useState(""),
    [pinnedFrame, setPinnedFrame] = useState<number | null>(null);
  const report = frame.report;
  const [conflictOpen, setConflictOpen] = useState(false);
  useEffect(() => {
    setConflictOpen(!!report.latest);
  }, [report.latest]);
  const currentIm = frame.ref.frame_index + 1;
  return (
    <section className="report-panel" aria-label="판독 보고서">
      <div className="panel-heading">
        <h2>판독 보고서</h2>
        <span className={`badge ${frameDirty(frame) ? "warning" : "good"}`}>
          {frameDirty(frame)
            ? "미저장 초안"
            : report.revision
              ? `저장됨 Rev ${report.revision}`
              : "새 초안"}
        </span>
      </div>
      <div className="key-frame-row">
        <p className="hint">
          {pinnedFrame === currentIm
            ? `대표 프레임 고정됨 (Ref: Im ${currentIm})`
            : `대표 프레임 Ref: Im ${currentIm} | 자동 초안 보존`}
        </p>
        <button
          type="button"
          className={pinnedFrame === currentIm ? "preset-pill active" : "preset-pill"}
          onClick={() => setPinnedFrame(currentIm)}
        >
          {pinnedFrame === currentIm ? "대표 프레임 지정됨" : "현재 프레임 대표 지정"}
        </button>
      </div>
      <label>
        보고서 템플릿
        <select
          value={template}
          onChange={(e) => {
            setTemplate(e.target.value);
            if (e.target.value && !report.findings && !report.impression) {
              onChange({
                ...report,
                findings:
                  e.target.value === "ct"
                    ? "검사 범위:\n비교 검사:\n관찰 소견:"
                    : "영상 품질:\n관찰 소견:",
                impression: "종합 소견:\n추가 확인 사항:",
              });
            }
          }}
        >
          <option value="">직접 작성</option>
          <option value="ct">CT 판독 메모</option>
          <option value="mr">MR 판독 메모</option>
        </select>
      </label>
      <label>
        소견
        <textarea
          rows={8}
          maxLength={7990}
          value={report.findings}
          onChange={(e) => onChange({ ...report, findings: e.target.value })}
        />
      </label>
      <label>
        결론
        <textarea
          rows={5}
          maxLength={7990}
          value={report.impression}
          onChange={(e) => onChange({ ...report, impression: e.target.value })}
        />
      </label>
      <p className="hint">
        임상 진단용으로 검증되지 않은 교육용 기록입니다. 저장된 버전은 이후 초안
        수정과 분리됩니다.
      </p>
      <button className="primary full" disabled={busy} onClick={onSave}>
        {busy
          ? "저장 중…"
          : report.pending
            ? "같은 요청 다시 시도"
            : "보고서 저장"}
      </button>
      {report.pending && (
        <p className="warning">
          전송한 요청을 보존했습니다. 재시도는 같은 작업 ID와 같은 내용으로
          진행합니다. 그 이후 입력한 내용은 다음 저장에 반영됩니다.
        </p>
      )}
      {report.pending && !busy && (
        <button onClick={onResetPending}>현재 초안으로 새 요청 준비</button>
      )}
      {report.latest && (
        <div className="conflict" role="alert">
          <h3>저장 충돌 · 내 초안 유지</h3>
          <p>최신 Rev {report.latest.revision}와 비교하세요.</p>
          <details>
            <summary>서버 최신 내용</summary>
            <pre>{report.latest.note}</pre>
          </details>
          {!conflictOpen && (
            <button onClick={onRebase}>
              최신 버전 기준으로 내 초안 다시 준비
            </button>
          )}
          <button onClick={() => setConflictOpen(true)}>
            내 초안과 최신 내용 비교
          </button>
        </div>
      )}
      {report.latest && conflictOpen && (
        <Dialog
          title="보고서 저장 충돌"
          wide
          onClose={() => setConflictOpen(false)}
        >
          <p>
            서버 Rev {report.latest.revision}과 작성 중인 내용을 확인하세요.
            초안은 덮어쓰지 않았습니다.
          </p>
          <div className="report-conflict-columns">
            <section>
              <h3>작성 중인 내용</h3>
              <label>
                작성 중 소견
                <textarea readOnly rows={5} value={report.findings} />
              </label>
              <label>
                작성 중 결론
                <textarea readOnly rows={3} value={report.impression} />
              </label>
            </section>
            <section>
              <h3>서버에 저장된 내용</h3>
              <pre>{report.latest.note}</pre>
            </section>
          </div>
          <button onClick={() => setConflictOpen(false)}>초안 계속 편집</button>
          <button
            onClick={() => {
              setConflictOpen(false);
              onRebase();
            }}
          >
            최신 버전 기준으로 내 초안 다시 준비
          </button>
        </Dialog>
      )}
      <div className="actions">
        <button
          disabled={loading}
          onClick={async () => {
            setLoading(true);
            try {
              setHistory(await onHistory());
            } catch (error) {
              onError(error as Error);
            } finally {
              setLoading(false);
            }
          }}
        >
          저장 기록 새로고침
        </button>
        {report.saved && (
          <>
            <button onClick={() => onPdf(report.saved!)}>저장 버전 PDF</button>
            <button onClick={() => onPdf(report.saved!, true)}>
              인쇄용 PDF 보기
            </button>
          </>
        )}
      </div>
      {history !== null && (
        <section aria-label="저장된 보고서">
          <h3>저장된 보고서 {history.length}건</h3>
          {!history.length && <p>저장된 보고서가 없습니다.</p>}
          {history.map((snapshot) => (
            <article
              key={snapshot.report_id + snapshot.revision}
              className="record"
            >
              <strong>
                Rev {snapshot.revision} · 프레임{" "}
                {snapshot.source_ref.frame_index + 1}
              </strong>
              <small>{snapshot.saved_at}</small>
              <small>
                시리즈 …{snapshot.source_ref.series_id.slice(-8)} · 원본 …
                {snapshot.source_ref.object_id.slice(-8)}
              </small>
              <VersionActions snapshot={snapshot} onLoad={onLoad} onPdf={onPdf} />
            </article>
          ))}
        </section>
      )}
    </section>
  );
}
