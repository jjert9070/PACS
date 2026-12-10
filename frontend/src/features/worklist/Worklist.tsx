import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiClient, query } from "../../shared/api";
import type { Study } from "../../entities/study";
import { Dialog } from "../../shared/ui";

export function Worklist({
  api,
  onStudy,
  onUpload,
  onArchive,
  onAdmin,
  reportPreview,
}: {
  api: ApiClient;
  onStudy: (study: Study) => void;
  onUpload: () => void;
  onArchive: () => void;
  onAdmin: (tab: string) => void;
  reportPreview?: ReactNode;
}) {
  const [preview, setPreview] = useState(false);
  const [rows, setRows] = useState<Study[]>([]),
    [status, setStatus] = useState("loading"),
    [error, setError] = useState("");
  const [input, setInput] = useState({
      query: "",
      issuer: "",
      patient_id: "",
      study_id: "",
    }),
    [filter, setFilter] = useState(input);
  const [tokens, setTokens] = useState([""]),
    [page, setPage] = useState(0),
    [next, setNext] = useState(""),
    [refresh, setRefresh] = useState(0);
  const [patients, setPatients] = useState<
      { issuer: string; patient_id: string }[]
    >([]),
    [patientError, setPatientError] = useState(""),
    [patientLoading, setPatientLoading] = useState(false),
    [patientToken, setPatientToken] = useState("");
  const serial = useRef(0);
  const [selectedPatient, setSelectedPatient] = useState<{
    issuer: string;
    patient_id: string;
  } | null>(null);
  useEffect(() => {
    const request = ++serial.current;
    setStatus("loading");
    setError("");
    setRows([]);
    setNext("");
    api
      .get<{ studies: Study[]; next_page_token: string }>(
        "/studies" + query({ ...filter, page_token: tokens[page] }),
      )
      .then((result) => {
        if (request === serial.current) {
          setRows(
            selectedPatient
              ? result.studies.filter(
                  (s) =>
                    s.issuer === selectedPatient.issuer &&
                    s.patient_id === selectedPatient.patient_id,
                )
              : result.studies,
          );
          setNext(result.next_page_token || "");
          setStatus("ready");
        }
      })
      .catch((e) => {
        if (request === serial.current && e.name !== "AbortError") {
          setError(e.message);
          setStatus("failed");
        }
      });
    return () => {
      serial.current++;
    };
  }, [filter, page, refresh, selectedPatient]);
  async function loadPatients(token = "") {
    setPatientLoading(true);
    setPatientError("");
    try {
      const data = await api.get<{
        patients: { issuer: string; patient_id: string }[];
        next_page_token: string;
      }>("/patients" + query({ page_token: token }));
      setPatients(token ? (old) => [...old, ...data.patients] : data.patients);
      setPatientToken(data.next_page_token || "");
    } catch (error) {
      setPatientError((error as Error).message);
    } finally {
      setPatientLoading(false);
    }
  }
  return (
    <main id="main-content" tabIndex={-1} className="worklist">
      <div className="page-heading">
        <div>
          <span className="eyebrow">CLINICAL WORKLIST</span>
          <h1>검사 목록</h1>
          <p>등록된 환자와 검사를 조회합니다.</p>
        </div>
        <div className="actions">
          <button onClick={onArchive}>Orthanc 보관소</button>
          <button className="primary" onClick={onUpload}>
            ＋ 환자·검사 / DICOM 등록
          </button>
        </div>
      </div>
      <nav className="tabs" aria-label="저장소 메뉴">
        <button onClick={() => setPreview(true)}>보고서 양식 미리보기</button>
        <button className="selected">내 검사</button>
        <button onClick={onArchive}>Orthanc 보관소</button>
        <button onClick={() => onAdmin("holds")}>보류 / 해결 이력</button>
        <button onClick={() => onAdmin("audit")}>감사 로그</button>
      </nav>
      <PendingQueue api={api} onOpen={() => onAdmin("holds")} />
      <details
        onToggle={(e) => {
          if (e.currentTarget.open && !patients.length && !patientLoading)
            void loadPatients();
        }}
      >
        <summary>가상 환자 목록에서 선택</summary>
        {patientLoading && <p role="status">환자 목록 조회 중…</p>}
        {patientError && (
          <p role="alert" className="error">
            {patientError}{" "}
            <button onClick={() => void loadPatients()}>재시도</button>
          </p>
        )}
        <div className="actions wrap">
          {patients.map((patient) => (
            <button
              key={JSON.stringify(patient)}
              onClick={() => {
                const value = {
                  query: "",
                  issuer: patient.issuer,
                  patient_id: patient.patient_id,
                  study_id: "",
                };
                setInput(value);
                setTokens([""]);
                setPage(0);
                setFilter(value);
                setSelectedPatient(patient);
              }}
            >
              {patient.patient_id} · {patient.issuer}
            </button>
          ))}
          {!patientLoading && !patientError && !patients.length && (
            <p>등록된 가상 환자가 없습니다.</p>
          )}
          {patientToken && (
            <button
              disabled={patientLoading}
              onClick={() => void loadPatients(patientToken)}
            >
              다음 환자 페이지
            </button>
          )}
        </div>
      </details>
      <form
        className="search-grid"
        onSubmit={(e) => {
          e.preventDefault();
          setTokens([""]);
          setPage(0);
          setFilter({ ...input });
          setSelectedPatient(null);
        }}
      >
        {Object.entries({
          query: "서버 검색어",
          issuer: "환자 ID 발급 주체",
          patient_id: "환자 ID",
          study_id: "검사 ID",
        }).map(([key, label]) => (
          <label key={key}>
            {label}
            <input
              value={input[key as keyof typeof input]}
              onChange={(e) => setInput({ ...input, [key]: e.target.value })}
              placeholder={key === "issuer" ? "예: HOSPITAL-A" : label}
            />
          </label>
        ))}
        <button className="primary" type="submit">
          검색
        </button>
        <button type="button" onClick={() => setRefresh((n) => n + 1)}>
          새로고침
        </button>
      </form>
      <p className="hint">
        검색 범위: 서버가 반환한 현재 페이지 (최대 50건). 조건은 서버에서
        페이지별로 적용하므로 다음 페이지에도 결과가 있을 수 있습니다. 검사
        날짜·영상 종류·이름 검색은 현재 목록 API에서 제공하지 않습니다.
      </p>
      {status === "loading" ? (
        <div className="empty" role="status">
          검사 목록을 불러오는 중…
        </div>
      ) : error ? (
        <div className="empty error" role="alert">
          <h2>목록 조회 실패</h2>
          <p>{error}</p>
          <button onClick={() => setRefresh((n) => n + 1)}>다시 시도</button>
        </div>
      ) : (
        <div className="table-scroll">
          <table>
            <caption className="sr-only">환자와 검사 목록</caption>
            <thead>
              <tr>
                <th scope="col">환자 ID / 발급 주체</th>
                <th scope="col">검사 식별 정보</th>
                <th scope="col">촬영일 / 영상 종류</th>
                <th scope="col">상태</th>
                <th scope="col">열기</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={JSON.stringify([
                    row.issuer,
                    row.patient_id,
                    row.study_id,
                  ])}
                >
                  <td>
                    <strong>{row.patient_id}</strong>
                    <small>{row.issuer}</small>
                  </td>
                  <td>
                    <code>{row.study_id}</code>
                  </td>
                  <td>
                    미상<small>원본을 열면 확인할 수 있습니다</small>
                  </td>
                  <td>
                    <span className="badge">조회됨</span>
                  </td>
                  <td>
                    <button onClick={() => onStudy(row)}>검사 열기 →</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && (
            <div className="empty">
              <h2>현재 페이지 검색 결과 0건</h2>
              <p>다른 검색 조건을 사용하거나 가상 환자와 검사를 등록하세요.</p>
            </div>
          )}
        </div>
      )}
      <footer className="pagination">
        <span>
          {page + 1}페이지 · 현재 {rows.length}건{" "}
          {next ? "· 다음 페이지 있음" : ""}
        </span>
        <button
          disabled={!page || status === "loading"}
          onClick={() => setPage((n) => n - 1)}
        >
          이전 페이지
        </button>
        <button
          disabled={!next || status === "loading"}
          onClick={() => {
            setTokens((old) => [...old.slice(0, page + 1), next]);
            setPage((n) => n + 1);
          }}
        >
          다음 페이지
        </button>
      </footer>
      {preview && (
        <Dialog
          title="검사 선택 전 보고서 미리보기"
          onClose={() => setPreview(false)}
        >
          {reportPreview}
        </Dialog>
      )}
    </main>
  );
}

export function PendingQueue({
  api,
  onOpen,
}: {
  api: ApiClient;
  onOpen: () => void;
}) {
  const [items, setItems] = useState<any[] | null>(null);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function refresh() {
    setBusy(true);
    setError("");
    try {
      const result = await api.get<{ pending_holds: any[] }>(
        "/holds/pending?limit=100",
      );
      if (!Array.isArray(result.pending_holds))
        throw new Error("보류 목록의 응답 형식이 다릅니다.");
      setItems(result.pending_holds);
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <details
      onToggle={(event) => {
        if (event.currentTarget.open && items === null && !busy && !error)
          void refresh();
      }}
    >
      <summary>
        미해결 보류 큐 ·{" "}
        {busy
          ? "조회 중"
          : error
            ? "조회 실패"
            : items === null
              ? "펼쳐서 조회"
              : `현재 ${items.length}건`}
      </summary>
      <p className="hint">
        내 계정 범위에서 최대 100건을 조회합니다. 해결 이력은 별도 화면에서
        확인합니다.
      </p>
      {error && <p role="alert">{error}</p>}
      {!busy && !error && items?.length === 0 && <p>미해결 보류 0건</p>}
      {items?.map((item) => (
        <p
          key={JSON.stringify([item.sop_uid, item.study_id, item.original_key])}
        >
          {item.patient_id} · {item.issuer} · Study {item.study_id} ·{" "}
          {item.state}
        </p>
      ))}
      <div className="actions">
        <button disabled={busy} onClick={() => void refresh()}>
          보류 큐 새로고침
        </button>
        <button onClick={onOpen}>보류 사유 / 해결 이력 열기</button>
      </div>
    </details>
  );
}
