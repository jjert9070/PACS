import { useRef, useState } from "react";
import dicomParser from "dicom-parser";
import {
  ApiClient,
  ApiError,
  assertUpload,
  query,
  runSelectiveRepeat,
  seriesPath,
} from "../../shared/api";
import { Dialog } from "../../shared/ui";
import { sha256Hex } from "../../shared/lib";
import type { Study } from "../../entities";

type Original = { file: File; uid: string; digest: string };
type ImportStatus = { total: number; received: string[] };

function retryAfterSeconds(error: unknown) {
  const seconds = error instanceof ApiError && error.status === 429 ? Number(error.retryAfter) : 0;
  return Number.isSafeInteger(seconds) && seconds > 0 ? seconds : 0;
}

export function Register({
  api,
  onClose,
  onDone,
  windowSize = 4,
  maxWindowSize,
}: {
  api: ApiClient;
  onClose: () => void;
  onDone: (study: Study) => void;
  windowSize?: number;
  maxWindowSize?: number;
}) {
  const effectiveMaxWindow = maxWindowSize ?? (windowSize <= 1 ? 1 : Math.max(windowSize, 20));
  const [form, setForm] = useState({
      issuer: "",
      patient_id: "",
      study_id: "",
      series_id: "",
    }),
    [files, setFiles] = useState<Original[]>([]),
    [uploadedCount, setUploadedCount] = useState(0),
    [expectedCount, setExpectedCount] = useState(0),
    [activeWindow, setActiveWindow] = useState(windowSize),
    [checkingFile, setCheckingFile] = useState(false),
    [rejectedFile, setRejectedFile] = useState(false),
    [busy, setBusy] = useState(false),
    [transfer, setTransfer] = useState<{ index: number; percent: number } | null>(null),
    [message, setMessage] = useState(""),
    [complete, setComplete] = useState(false);
  const selection = useRef(0);
  async function choose(nextList: FileList | null) {
    const version = ++selection.current;
    setMessage("");
    setComplete(false);
    setFiles([]);
    setUploadedCount(0);
    setExpectedCount(0);
    setRejectedFile(false);
    const picked = nextList ? Array.from(nextList) : [];
    setCheckingFile(picked.length > 0);
    if (picked.length === 0) return;
    try {
      for (const f of picked) assertUpload(f);
      const read = (bytes: ArrayBuffer) => dicomParser.parseDicom(new Uint8Array(bytes), { untilTag: "x7fe00010" });
      const identify = (ds: ReturnType<typeof read>) => ({
        issuer: ds.string("x00100021")?.trim() || "",
        patient_id: ds.string("x00100020")?.trim() || "",
        study_id: ds.string("x0020000d")?.trim() || "",
        series_id: ds.string("x0020000e")?.trim() || "",
      });
      const firstBytes = await picked[0].arrayBuffer();
      const identity = identify(read(firstBytes));
      if (!identity.patient_id || !identity.issuer) {
        throw new Error(
          "DICOM 헤더에 환자 ID 또는 발급 주체가 없습니다. 비식별 환자 ID와 발급 주체가 포함된 DICOM을 다시 내보낸 뒤 선택하세요.",
        );
      }
      if (!identity.study_id || !identity.series_id) {
        throw new Error(
          "DICOM 헤더에 검사 UID 또는 시리즈 UID가 없습니다. 검사와 시리즈 식별자가 포함된 원본을 다시 선택하세요.",
        );
      }
      const originals = new Map<string, Original>();
      for (const [index, file] of picked.entries()) {
        const bytes = index === 0 ? firstBytes : await file.arrayBuffer();
        if (version !== selection.current) return;
        const ds = read(bytes);
        if (JSON.stringify(identify(ds)) !== JSON.stringify(identity)) {
          throw new Error("같은 환자, 검사, 시리즈의 DICOM 파일만 함께 선택하세요.");
        }
        const uid = ds.string("x00080018")?.trim();
        if (!uid) throw new Error("SOP Instance UID가 없는 DICOM 파일이 포함돼 있습니다.");
        const digest = await sha256Hex(bytes);
        if (originals.has(uid) && originals.get(uid)?.digest !== digest) {
          throw new Error("같은 SOP Instance UID를 가진 서로 다른 원본이 선택됐습니다.");
        }
        originals.set(uid, { file, uid, digest });
      }
      if (version !== selection.current) return;
      setForm(identity);
      setFiles([...originals.values()]);
      if (picked.length > 1) {
        setMessage(`${originals.size}개 DICOM 파일이 선택되었습니다.`);
      }
    } catch (error) {
      if (version !== selection.current) return;
      setRejectedFile(true);
      const raw =
        error instanceof Error
          ? error.message
          : typeof error === "string"
            ? error
            : "";
      setMessage(
        raw && !raw.startsWith("dicomParser")
          ? raw
          : "올바른 DICOM (.dcm) 파일이 아닙니다. 파일 형식을 확인하세요.",
      );
    } finally {
      if (version === selection.current) setCheckingFile(false);
    }
  }
  return (
    <Dialog title="가상 환자·검사 및 원본 등록" onClose={onClose} closeDisabled={busy}>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (busy || checkingFile || rejectedFile || complete) return;
          setBusy(true);
          setMessage("");
          setComplete(false);
          try {
            if (uploadedCount === 0) {
              await api.post("/patients", {
                issuer: form.issuer,
                patient_id: form.patient_id,
              });
              await api.post("/studies", {
                issuer: form.issuer,
                patient_id: form.patient_id,
                study_id: form.study_id,
              });
            }
            const base = seriesPath(form.study_id, form.series_id);
            const status = files.length ? await api.post<ImportStatus>(base + "/import-manifest", {
              issuer: form.issuer, patient_id: form.patient_id,
              files: Object.fromEntries(files.map(({ uid, digest }) => [uid, digest])),
            }) : { total: 0, received: [] };
            const received = new Set(status.received);
            setUploadedCount(received.size);
            setExpectedCount(status.total);
            const pending = files.filter(({ uid }) => !received.has(uid));
            const alreadyReceived = received.size;
            let partialFailureMessage = "";
            await runSelectiveRepeat(
              pending,
              async ({ file }, seq, attempt) => {
                if (attempt > 1) setMessage("");
                const index = alreadyReceived + seq;
                const displayIndex = Math.min(index, Math.max(0, status.total - 1));
                setTransfer({ index: displayIndex, percent: 0 });
                const data = new FormData();
                data.set("issuer", form.issuer);
                data.set("patient_id", form.patient_id);
                data.set("allow_multiframe", "true");
                data.set("file", file);
                return await api.upload<{
                  completed: boolean;
                  stage: string;
                  error_code?: string;
                  status?: string;
                  message?: string;
                }>(base + "/instances", data, (percent) =>
                  setTransfer({ index: displayIndex, percent }),
                );
              },
              {
                windowSize,
                minWindowSize: 1,
                maxWindowSize: effectiveMaxWindow,
                maxRetries: 2,
                onWindowChange: (nextWindow) => setActiveWindow(nextWindow),
                getRetryDelayMs: (error, attempt) => {
                  const seconds = retryAfterSeconds(error);
                  if (seconds && seconds <= 120) return seconds * 1000;
                  if (
                    error instanceof ApiError &&
                    (error.status === 502 || error.status === 503 || error.status === 504)
                  ) {
                    return 500 * attempt;
                  }
                  return null;
                },
                onRetransmit: (_seq, _attempt, delayMs, error) => {
                  const seconds = retryAfterSeconds(error);
                  setTransfer(null);
                  setMessage(
                    seconds
                      ? `서버의 요청 한도에 도달했습니다. ${seconds}초 뒤 이 파일부터 자동으로 이어서 등록합니다.`
                      : `일시적 서버 응답 지연으로 ${Math.ceil(delayMs / 1000)}초 뒤 해당 파일만 선택적 재전송합니다.`,
                  );
                },
                onAck: (_seq, result, { uid }) => {
                  if (!result.completed) {
                    partialFailureMessage = `등록 보류 / 부분 실패 (${received.size + 1}/${status.total}) · ${result.stage} · ${result.error_code || result.status} · ${result.message || "원본 저장과 목록 연결을 확인하세요."}`;
                    return false;
                  }
                  received.add(uid);
                  setUploadedCount(received.size);
                  return true;
                },
              },
            );
            if (partialFailureMessage) {
              setMessage(partialFailureMessage);
              return;
            }
            let total = 0;
            if (files.length) {
              setTransfer(null);
              const confirmed = await api.get<ImportStatus | null>(base + "/import-manifest" + query({
                issuer: form.issuer, patient_id: form.patient_id,
              }));
              if (!confirmed) throw new Error("서버의 등록 목록을 확인하지 못했습니다. 같은 원본을 다시 선택해 확인하세요.");
              total = confirmed.total;
              setUploadedCount(confirmed.received.length);
              setExpectedCount(total);
              if (confirmed.received.length < total) {
                setMessage("등록할 나머지 원본 파일을 선택하세요.");
                return;
              }
            }
            setComplete(true);
            setMessage(
              total > 1
                ? `환자·검사와 원본 ${total}장 일괄 등록 완료`
                : files.length === 1
                  ? "환자·검사와 원본 등록 완료"
                  : "환자와 검사 등록 완료 · 연결된 영상은 아직 없습니다.",
            );
          } catch (error) {
            const retrySeconds = retryAfterSeconds(error);
            setMessage(retrySeconds
              ? `서버의 요청 한도에 도달했습니다. ${retrySeconds}초 뒤 등록을 다시 시도하세요. 저장이 끝난 파일은 다시 전송하지 않습니다.`
              : (error as Error).message);
          } finally {
            setTransfer(null);
            setBusy(false);
          }
        }}
      >
        <p>
          실제 환자 정보 없이 가상 데이터로 확인하세요. DICOM 선택 시 원본
          헤더의 식별 정보를 채웁니다. 여러 슬라이스(.dcm)를 한 번에 선택해 3D
          시리즈로 일괄 등록할 수 있습니다.
        </p>
        <label>
          DICOM 원본 (.dcm, 최대 20 MB)
          <input
            disabled={busy}
            type="file"
            multiple
            accept=".dcm,application/dicom"
            onChange={(e) => void choose(e.target.files)}
          />
        </label>
        {Object.entries({
          issuer: "환자 ID 발급 주체",
          patient_id: "환자 ID",
          study_id: "검사 UID / 식별자",
          series_id: "시리즈 UID (원본 등록 시 필수)",
        }).map(([key, label]) => (
          <label key={key}>
            {label}
            <input
              required={key !== "series_id" || files.length > 0}
              disabled={busy || checkingFile || files.length > 0}
              maxLength={128}
              value={form[key as keyof typeof form]}
              onChange={(e) => {
                setComplete(false);
                setUploadedCount(0);
                setForm({ ...form, [key]: e.target.value });
              }}
            />
          </label>
        ))}
        <p className="hint">
          기존 검사와 다른 환자를 연결하면 서버가 거절합니다. 동일 이름으로
          환자를 합치지 않습니다.
        </p>
        <button className="primary" disabled={busy || checkingFile || rejectedFile || complete}>
          {busy
            ? "등록 중…"
            : checkingFile
              ? "DICOM 헤더 확인 중…"
              : uploadedCount > 0 && uploadedCount < expectedCount
                ? "실패한 파일부터 이어서 등록"
                : "검사 및 선택한 원본 등록"}
        </button>
        {busy && (
          <div>
            <p role="status">
              {transfer
                ? `파일 ${transfer.index + 1}/${expectedCount} (윈도우 W=${activeWindow}): ${transfer.percent === 100 ? "전송 완료. 서버에서 DICOM을 검증하고 저장하는 중" : `원본 전송 중 ${transfer.percent}%`}`
                : "검사 정보와 이전 등록 상태 확인 중"}
            </p>
            {transfer && transfer.percent < 100 && (
              <progress aria-label="현재 파일 전송 진행률" value={transfer.percent} max={100} />
            )}
          </div>
        )}
        {expectedCount > 0 && (
          <p role="status">{uploadedCount}/{expectedCount}개 원본 저장{uploadedCount < expectedCount && ` · ${expectedCount - uploadedCount}개 남음`}</p>
        )}
        {message && (
          <p role="status" className={complete ? "good" : "warning"}>
            {message}
          </p>
        )}
        {complete && (
          <button type="button" onClick={() => onDone(form)}>
            등록한 검사 열기
          </button>
        )}
      </form>
    </Dialog>
  );
}
