import { useRef, useState } from "react";
import dicomParser from "dicom-parser";
import { ApiClient, ApiError, assertUpload, seriesPath } from "../../shared/api";
import { Dialog } from "../../shared/ui";
import type { Study } from "../../entities";

export function Register({
  api,
  onClose,
  onDone,
}: {
  api: ApiClient;
  onClose: () => void;
  onDone: (study: Study) => void;
}) {
  const [form, setForm] = useState({
      issuer: "",
      patient_id: "",
      study_id: "",
      series_id: "",
    }),
    [files, setFiles] = useState<File[]>([]),
    [uploadedCount, setUploadedCount] = useState(0),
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
    setRejectedFile(false);
    const picked = nextList ? Array.from(nextList) : [];
    setCheckingFile(picked.length > 0);
    if (picked.length === 0) return;
    try {
      for (const f of picked) assertUpload(f);
      const ds = dicomParser.parseDicom(
        new Uint8Array(await picked[0].arrayBuffer()),
        { untilTag: "x7fe00010" },
      );
      if (version !== selection.current) return;
      const value = (tag: string) => ds.string(tag)?.trim() || "";
      const identity = {
        issuer: value("x00100021"),
        patient_id: value("x00100020"),
        study_id: value("x0020000d"),
        series_id: value("x0020000e"),
      };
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
      setForm(identity);
      setFiles(picked);
      if (picked.length > 1) {
        setMessage(`${picked.length}개 DICOM 파일이 선택되었습니다.`);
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
            for (let i = uploadedCount; i < files.length; i++) {
              const currentFile = files[i];
              setTransfer({ index: i, percent: 0 });
              const data = new FormData();
              data.set("issuer", form.issuer);
              data.set("patient_id", form.patient_id);
              data.set("allow_multiframe", "true");
              data.set("file", currentFile);
              const result = await api.upload<any>(
                seriesPath(form.study_id, form.series_id) + "/instances",
                data,
                (percent) => setTransfer({ index: i, percent }),
              );
              if (!result.completed) {
                setMessage(
                  `등록 보류 / 부분 실패 (${i + 1}/${files.length}) · ${result.stage} · ${result.error_code || result.status} · ${result.message || "원본 저장과 목록 연결을 확인하세요."}`,
                );
                return;
              }
              setUploadedCount(i + 1);
            }
            setComplete(true);
            setMessage(
              files.length > 1
                ? `환자·검사와 원본 ${files.length}장 일괄 등록 완료`
                : files.length === 1
                  ? "환자·검사와 원본 등록 완료"
                  : "환자와 검사 등록 완료 · 연결된 영상은 아직 없습니다.",
            );
          } catch (error) {
            const retrySeconds = error instanceof ApiError && error.status === 429
              ? Number(error.retryAfter)
              : 0;
            setMessage(Number.isSafeInteger(retrySeconds) && retrySeconds > 0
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
              disabled={busy || checkingFile}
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
              : uploadedCount > 0 && uploadedCount < files.length
                ? "실패한 파일부터 이어서 등록"
                : "검사 및 선택한 원본 등록"}
        </button>
        {busy && (
          <div>
            <p role="status">
              {transfer
                ? `파일 ${transfer.index + 1}/${files.length}: ${transfer.percent === 100 ? "전송 완료. 서버에서 DICOM을 검증하고 저장하는 중" : `원본 전송 중 ${transfer.percent}%`}`
                : "환자와 검사 정보 등록 중"}
            </p>
            {transfer && transfer.percent < 100 && (
              <progress aria-label="현재 파일 전송 진행률" value={transfer.percent} max={100} />
            )}
          </div>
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
