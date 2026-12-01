import { useEffect, useRef, useState } from "react";
import { ApiClient, ApiError, assertUpload, query, segment } from "../../shared/api";
import { Dialog } from "../../shared/ui";
import type { DicomSource } from "../../entities";
import { readSource } from "../../entities/dicom";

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
