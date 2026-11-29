import { useEffect, useRef, useState } from "react";
import dicomParser from "dicom-parser";
import { ApiClient, ApiError, assertUpload, query, segment, seriesPath } from "./api";
import { Dialog } from "./Dialog";
import type { DicomSource, Study } from "./types";
import { readSource } from "./features/dicom/dicom";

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
    [rejectedFile, setRejectedFile] = useState(false),
    [busy, setBusy] = useState(false),
    [message, setMessage] = useState(""),
    [complete, setComplete] = useState(false);
  async function choose(nextList: FileList | null) {
    setMessage("");
    setComplete(false);
    setFiles([]);
    setRejectedFile(false);
    const picked = nextList ? Array.from(nextList) : [];
    if (picked.length === 0) return;
    try {
      for (const f of picked) assertUpload(f);
      const ds = dicomParser.parseDicom(
        new Uint8Array(await picked[0].arrayBuffer()),
        { untilTag: "x7fe00010" },
      );
      const value = (tag: string) => ds.string(tag)?.trim() || "";
      setForm({
        issuer: value("x00100021"),
        patient_id: value("x00100020"),
        study_id: value("x0020000d"),
        series_id: value("x0020000e"),
      });
      setFiles(picked);
      if (picked.length > 1) {
        setMessage(`${picked.length}개 DICOM 파일이 선택되었습니다.`);
      }
    } catch (error) {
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
    }
  }
  return (
    <Dialog title="가상 환자·검사 및 원본 등록" onClose={onClose}>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setMessage("");
          setComplete(false);
          try {
            await api.post("/patients", {
              issuer: form.issuer,
              patient_id: form.patient_id,
            });
            await api.post("/studies", {
              issuer: form.issuer,
              patient_id: form.patient_id,
              study_id: form.study_id,
            });
            for (let i = 0; i < files.length; i++) {
              const currentFile = files[i];
              if (files.length > 1) {
                setMessage(
                  `원본 업로드 중 (${i + 1}/${files.length}): ${currentFile.name}`,
                );
              }
              const data = new FormData();
              data.set("issuer", form.issuer);
              data.set("patient_id", form.patient_id);
              data.set("allow_multiframe", "true");
              data.set("file", currentFile);
              const result = await api.upload<any>(
                seriesPath(form.study_id, form.series_id) + "/instances",
                data,
              );
              if (!result.completed) {
                setMessage(
                  `등록 보류 / 부분 실패 (${i + 1}/${files.length}) · ${result.stage} · ${result.error_code || result.status} · ${result.message || "원본 저장과 목록 연결을 확인하세요."}`,
                );
                return;
              }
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
            setMessage((error as Error).message);
          } finally {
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
              disabled={busy}
              maxLength={128}
              value={form[key as keyof typeof form]}
              onChange={(e) => {
                setComplete(false);
                setForm({ ...form, [key]: e.target.value });
              }}
            />
          </label>
        ))}
        <p className="hint">
          기존 검사와 다른 환자를 연결하면 서버가 거절합니다. 동일 이름으로
          환자를 합치지 않습니다.
        </p>
        <button className="primary" disabled={busy || rejectedFile}>
          {busy ? "등록 중…" : "검사 및 선택한 원본 등록"}
        </button>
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

const tag = (row: any, key: string) => {
  // FastAPI returns normalized rows, not Orthanc's raw DICOM JSON tags.
  const fields: Record<string, string> = {
    "0020000D": "study_uid",
    "0020000E": "series_uid",
    "00080018": "sop_uid",
    "00080016": "sop_class_uid",
    "00100020": "patient_id",
    "00100021": "issuer",
    "00280008": "number_of_frames",
    "00080060": "modality",
  };
  return String(row?.[fields[key]] ?? "");
};
export function Archive({
  api,
  onClose,
  onImported,
  onOpen,
}: {
  api: ApiClient;
  onClose: () => void;
  onImported: () => void;
  onOpen: (source: DicomSource) => void;
}) {
  const [rows, setRows] = useState<any[]>([]),
    [kind, setKind] = useState<"studies" | "series" | "instances">("studies"),
    [study, setStudy] = useState(""),
    [series, setSeries] = useState(""),
    [filter, setFilter] = useState(""),
    [search, setSearch] = useState(""),
    [offset, setOffset] = useState(0),
    [refresh, setRefresh] = useState(0),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [message, setMessage] = useState("");
  const serial = useRef(0),
    path =
      "/dicomweb/studies" +
      (study ? "/" + segment(study) + "/series" : "") +
      (series ? "/" + segment(series) + "/instances" : "");
  const [identity, setIdentity] = useState({ issuer: "", patient_id: "" });
  useEffect(() => {
    const n = ++serial.current;
    setBusy(true);
    setRows([]);
    setError("");
    api
      .get<any>(
        path +
          query({
            patient_id: kind === "studies" ? search : "",
            limit: 50,
            offset,
          }),
      )
      .then((result) => {
        if (n === serial.current) setRows(result[kind]);
      })
      .catch((e) => {
        if (n === serial.current && e.name !== "AbortError")
          setError(e.message);
      })
      .finally(() => {
        if (n === serial.current) setBusy(false);
      });
    return () => {
      serial.current++;
    };
  }, [path, kind, search, offset, refresh]);
  return (
    <Dialog title="Orthanc DICOMweb 보관소" wide onClose={onClose}>
      <p>QIDO-RS 목록 · STOW-RS 등록 · WADO-RS 원본 → 내 저장소 연결</p>
      <DicomwebStatus api={api} />
      <div className="actions">
        <button
          disabled={kind === "studies"}
          onClick={() => {
            setStudy("");
            setSeries("");
            setKind("studies");
            setOffset(0);
          }}
        >
          검사 목록으로
        </button>
        <button onClick={() => setRefresh((n) => n + 1)}>새로고침</button>
        <label className="file-button">
          DICOM 보관소 업로드
          <input
            disabled={busy}
            type="file"
            accept=".dcm,application/dicom"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              setBusy(true);
              setMessage("");
              try {
                assertUpload(file);
                const form = new FormData();
                form.set("file", file);
                const result = await api.upload<any>("/dicomweb/studies", form);
                setMessage(
                  `보관소 응답: ${result.status || "전송됨"} · 내 저장소 등록은 별도입니다.`,
                );
                setRefresh((n) => n + 1);
              } catch (error) {
                setError((error as Error).message);
              } finally {
                setBusy(false);
                e.target.value = "";
              }
            }}
          />
        </label>
      </div>
      {kind === "studies" && (
        <form
          className="actions"
          onSubmit={(e) => {
            e.preventDefault();
            setOffset(0);
            setSearch(filter);
          }}
        >
          <label>
            보관소 환자 ID 검색
            <input value={filter} onChange={(e) => setFilter(e.target.value)} />
          </label>
          <button>검색</button>
        </form>
      )}
      <p className="hint">
        {kind === "studies" ? "검사" : kind === "series" ? "시리즈" : "원본"} ·{" "}
        {offset + 1}번부터 최대 50건
      </p>
      {kind !== "studies" && (
        <div className="search-grid">
          <label>
            가져올 환자 ID 발급 주체
            <input
              required
              value={identity.issuer}
              onChange={(e) =>
                setIdentity({ ...identity, issuer: e.target.value })
              }
            />
          </label>
          <label>
            가져올 환자 ID
            <input
              required
              value={identity.patient_id}
              onChange={(e) =>
                setIdentity({ ...identity, patient_id: e.target.value })
              }
            />
          </label>
          <p className="hint">
            선택한 보관소 환자와 일치해야 합니다. 목록 API는 발급 주체를
            제공하지 않으므로 원본의 발급 주체를 확인해 입력하세요. 가져오기와
            원본 열기에서 서버 및 DICOM 헤더를 다시 검증합니다.
          </p>
        </div>
      )}
      {busy && <p role="status">보관소 요청 중…</p>}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {!busy && !error && !rows.length && <p>조회 결과 0건</p>}
      <div className="archive-list">
        {rows.map((row, index) => {
          const uid = tag(
            row,
            kind === "studies"
              ? "0020000D"
              : kind === "series"
                ? "0020000E"
                : "00080018",
          );
          return (
            <article className="record" key={uid || index}>
              <strong>
                {kind === "studies"
                  ? `${tag(row, "00100020")} · ${tag(row, "00100021") || "발급 주체 미상"}`
                  : tag(row, "00080060") ||
                    (kind === "series" ? "시리즈" : "원본 DICOM")}
              </strong>
              <code>{uid || "UID 없음"}</code>
              <div className="actions">
                {kind !== "instances" ? (
                  <button
                    disabled={!uid}
                    onClick={() => {
                      if (kind === "studies") {
                        setStudy(uid);
                        setIdentity({
                          issuer: tag(row, "00100021"),
                          patient_id: tag(row, "00100020"),
                        });
                        setKind("series");
                      } else {
                        setSeries(uid);
                        setKind("instances");
                      }
                      setOffset(0);
                    }}
                  >
                    하위 목록 열기
                  </button>
                ) : (
                  <button
                    disabled={
                      busy ||
                      !uid ||
                      !identity.issuer.trim() ||
                      !identity.patient_id.trim()
                    }
                    onClick={async () => {
                      setBusy(true);
                      setError("");
                      setMessage("");
                      let step = "환자 등록";
                      try {
                        await api.post("/patients", identity);
                        step = "검사 연결";
                        await api.post("/studies", {
                          ...identity,
                          study_id: study,
                        });
                        step = "원본 가져오기";
                        const result = await api.post<any>(
                          path +
                            "/" +
                            segment(uid) +
                            "/import" +
                            query(identity),
                          {},
                        );
                        setMessage(
                          `${result.completed ? "내 저장소 연결 완료" : "연결 보류 / 실패"} · ${result.message || result.status}`,
                        );
                        if (result.completed) {
                          onImported();
                          step = "WADO 원본 열기";
                          const original = await api.binary(
                            path + "/" + segment(uid) + "/raw",
                          );
                          const digest = original.headers.get(
                            "X-PACS-Source-SHA256",
                          );
                          if (
                            !digest ||
                            digest !== result.sha256 ||
                            result.original_key !== digest + ".dcm"
                          )
                            throw new Error(
                              "가져온 원본과 WADO 원본의 해시가 다릅니다.",
                            );
                          const source = await readSource(
                            original.blob,
                            { ...identity, study_id: study },
                            {
                              study_id: study,
                              series_id: series,
                              modality: tag(row, "00080060"),
                              body_region: "",
                            },
                            {
                              sop_uid: uid,
                              sop_class_uid: tag(row, "00080016"),
                              frame_count: Number(tag(row, "00280008") || 1),
                              modality: tag(row, "00080060"),
                              body_region: "",
                              original_key: result.original_key,
                            },
                            digest,
                          );
                          onOpen(source);
                        }
                      } catch (error) {
                        setError(
                          error instanceof ApiError && error.status === 409
                            ? `${step} 단계에서 기존 기록과 충돌했습니다. 발급 주체, 환자 ID와 검사·영상 연결을 확인하세요.`
                            : (error as Error).message,
                        );
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    내 저장소로 가져와 WADO 원본 열기
                  </button>
                )}
              </div>
              <details>
                <summary>보관소 메타데이터</summary>
                <pre>{JSON.stringify(row, null, 2)}</pre>
              </details>
            </article>
          );
        })}
      </div>
      <div className="pagination">
        <button
          disabled={busy || offset === 0}
          onClick={() => setOffset((n) => Math.max(0, n - 50))}
        >
          이전 50건
        </button>
        <button
          disabled={busy || rows.length < 50}
          onClick={() => setOffset((n) => n + 50)}
        >
          다음 50건
        </button>
      </div>
    </Dialog>
  );
}

export { Administration } from "./Administration";

export function DicomwebStatus({ api }: { api: ApiClient }) {
  const [status, setStatus] = useState<any>(null),
    [error, setError] = useState("");
  useEffect(() => {
    let cancelled = false;
    api
      .get<any>("/dicomweb/status")
      .then((data) => {
        if (typeof data.tcp?.ok !== "boolean")
          throw new Error("Orthanc 상태 응답을 확인하지 못했습니다.");
        if (!cancelled) setStatus(data);
      })
      .catch((error) => {
        if (!cancelled) setError(error.message);
      });
    return () => {
      cancelled = true;
    };
  }, [api]);
  return (
    <p role="status">
      {error
        ? `Orthanc 상태 조회 실패 · ${error}`
        : !status
          ? "Orthanc 연결 단계 확인 중…"
          : `TCP 연결: ${status.tcp.ok ? "정상" : "실패"} · QIDO 서비스: ${status.service === null ? "미실행" : status.service?.ok ? "정상" : "실패"} · ${status.ready ? "사용 가능" : "연결 확인 필요"}`}
    </p>
  );
}
