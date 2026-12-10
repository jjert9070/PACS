import { useEffect, useRef, useState } from "react";
import { ApiClient, query } from "../../shared/api";
import { Dialog } from "../../shared/ui";

type Pending = {
  sop_uid: string;
  study_id: string;
  issuer: string;
  patient_id: string;
  series_uid: string;
  original_key: string;
  state: string;
  before_status: "on_hold" | "held" | "conflict";
};
type Roles = {
  caller_uid: string;
  caller_role: string;
  roles: {
    target_uid: string;
    role: string;
    updated_at: string;
    reason: string;
  }[];
  valid_roles: string[];
};
const emptyHold = {
  sop_uid: "",
  action: "approve",
  reason: "",
  before_study_id: "",
  before_issuer: "",
  before_patient_id: "",
  original_key: "",
  before_status: "on_hold",
  after_study_id: "",
  after_issuer: "",
  after_patient_id: "",
};
export function Administration({
  api,
  tab,
  onClose,
  onResolved,
}: {
  api: ApiClient;
  tab: string;
  onClose: () => void;
  onResolved: () => void;
}) {
  const [mode, setMode] = useState(tab),
    [refresh, setRefresh] = useState(0),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [message, setMessage] = useState(""),
    [rows, setRows] = useState<any[]>([]),
    [pending, setPending] = useState<Pending[]>([]),
    [roles, setRoles] = useState<Roles | null>(null),
    [me, setMe] = useState<{ uid: string; role: string } | null>(null);
  const [filters, setFilters] = useState({
      actor_uid: "",
      action: "",
      target_id: "",
      start_at: "",
      end_at: "",
    }),
    [search, setSearch] = useState<Record<string, string>>({}),
    [hold, setHold] = useState(emptyHold),
    [roleForm, setRoleForm] = useState({
      target_uid: "",
      new_role: "viewer",
      reason: "",
    }),
    [confirmRole, setConfirmRole] = useState(false),
    [confirmHold, setConfirmHold] = useState(false);
  const serial = useRef(0);
  useEffect(() => {
    const n = ++serial.current;
    setBusy(true);
    setError("");
    setRows([]);
    setPending([]);
    setRoles(null);
    const load = async () => {
      if (mode === "roles") {
        const user = await api.get<{ uid: string; role: string }>("/auth/me");
        if (n !== serial.current) return;
        setMe(user);
        const data = await api.get<Roles>("/admin/roles");
        if (data.caller_uid !== user.uid)
          throw new Error("역할 응답과 인증된 사용자가 다릅니다.");
        if (n === serial.current) setRoles(data);
      } else if (mode === "holds") {
        const data = await api.get<{
          pending_holds: Pending[];
          resolutions: any[];
        }>("/holds?limit=100");
        if (n === serial.current) {
          if (
            !Array.isArray(data.pending_holds) ||
            !Array.isArray(data.resolutions)
          )
            throw new Error("보류 목록의 응답 형식이 다릅니다.");
          setPending(data.pending_holds);
          setRows(data.resolutions);
        }
      } else {
        const data = await api.get<{ events: any[] }>(
          "/audit/events" + query({ ...search, limit: 100 }),
        );
        if (n === serial.current) setRows(data.events);
      }
    };
    load()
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
  }, [mode, refresh, search]);
  function selectHold(item: Pending) {
    setHold({
      ...emptyHold,
      sop_uid: item.sop_uid,
      before_study_id: item.study_id,
      before_issuer: item.issuer,
      before_patient_id: item.patient_id,
      original_key: item.original_key,
      before_status: item.before_status,
    });
    setConfirmHold(false);
    setMessage(
      "선택한 보류의 식별 정보를 입력했습니다. 사유와 조치를 확인하세요.",
    );
  }
  async function retry(item: Pending) {
    setBusy(true);
    setError("");
    try {
      const result = await api.post<any>("/holds/retry", {
        sop_uid: item.sop_uid,
      });
      setMessage(
        result.completed
          ? "원본 재연결 완료"
          : `재시도 미완료 · ${result.stage} · ${result.error_code || result.status} · ${result.message || ""}`,
      );
      setRefresh((n) => n + 1);
      if (result.completed) onResolved();
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function resolveHold() {
    setConfirmHold(false);
    setBusy(true);
    setError("");
    try {
      const data: any = { ...hold };
      if (hold.action === "approve") {
        delete data.after_study_id;
        delete data.after_issuer;
        delete data.after_patient_id;
      }
      await api.post("/holds/resolve", data);
      setMessage(
        "보류 판단과 사유를 기록했습니다. 원본 재연결 완료 여부는 재시도 결과로 확인하세요.",
      );
      setHold(emptyHold);
      setRefresh((n) => n + 1);
      onResolved();
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function changeRole() {
    setConfirmRole(false);
    setBusy(true);
    setError("");
    try {
      await api.post("/admin/roles", roleForm);
      setMessage("서버가 인가한 역할 변경을 기록했습니다.");
      setRefresh((n) => n + 1);
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="감사 · 보류 · 권한" wide onClose={onClose}>
      <nav className="tabs" aria-label="관리 기능">
        {[
          ["audit", "감사 로그"],
          ["holds", "미해결 보류 / 이력"],
          ["roles", "서버 역할 관리"],
        ].map(([value, label]) => (
          <button
            key={value}
            className={mode === value ? "selected" : ""}
            onClick={() => {
              setMode(value);
              setError("");
              setMessage("");
              setConfirmRole(false);
              setConfirmHold(false);
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {busy && <p role="status">서버 요청 중…</p>}
      <button disabled={busy} onClick={() => setRefresh((n) => n + 1)}>
        현재 목록 새로고침
      </button>
      {mode === "audit" && (
        <section aria-label="감사 기록">
          <h3>불변 감사 로그</h3>
          <form
            className="search-grid"
            onSubmit={(event) => {
              event.preventDefault();
              const data = { ...filters };
              for (const key of ["start_at", "end_at"] as const)
                if (data[key]) data[key] = new Date(data[key]).toISOString();
              if (data.start_at && data.end_at && data.start_at > data.end_at) {
                setError("조회 시작이 종료보다 늦습니다.");
                return;
              }
              setSearch(data);
            }}
          >
            {Object.entries({
              actor_uid: "사용자 UID",
              action: "행동",
              target_id: "대상 ID",
              start_at: "조회 시작 (현지 시간)",
              end_at: "조회 종료 (현지 시간)",
            }).map(([key, label]) => (
              <label key={key}>
                {label}
                <input
                  type={key.endsWith("_at") ? "datetime-local" : "text"}
                  value={filters[key as keyof typeof filters]}
                  onClick={
                    key.endsWith("_at")
                      ? (event) => {
                          try {
                            (
                              event.currentTarget as HTMLInputElement & {
                                showPicker?: () => void;
                              }
                            ).showPicker?.();
                          } catch {
                            /* ignore */
                          }
                        }
                      : undefined
                  }
                  onChange={(event) =>
                    setFilters({ ...filters, [key]: event.target.value })
                  }
                />
              </label>
            ))}
            <button disabled={busy}>감사 검색</button>
          </form>
          <p className="hint">서버에서 허용한 범위 중 최신 최대 100건입니다.</p>
          {!busy && !error && !rows.length && <p>감사 조회 결과 0건</p>}
          {rows.map((row, index) => (
            <details className="record" key={row.event_id || index}>
              <summary>
                {row.action} · {row.outcome} · {row.occurred_at}
              </summary>
              <pre>{JSON.stringify(row, null, 2)}</pre>
            </details>
          ))}
        </section>
      )}
      {mode === "holds" && (
        <section aria-label="미해결 보류와 해결 이력">
          <h3>
            미해결 보류 / 충돌 ·{" "}
            {busy
              ? "조회 중"
              : error
                ? "확인 실패"
                : `현재 ${pending.length}건`}
          </h3>
          <button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                const data = await api.get<{ pending_holds: Pending[] }>(
                  "/holds/pending?limit=100",
                );
                setPending(data.pending_holds);
              } catch (error) {
                setError((error as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            미해결 목록만 새로고침
          </button>
          {!busy && !error && !pending.length && <p>미해결 보류 0건</p>}
          {pending.map((item) => (
            <article className="record" key={item.sop_uid + item.original_key}>
              <strong className="warning">
                {item.before_status} · {item.state}
              </strong>
              <p>
                {item.patient_id} · {item.issuer}
              </p>
              <code>
                Study {item.study_id}
                <br />
                Series {item.series_uid}
                <br />
                SOP {item.sop_uid}
              </code>
              <div className="actions">
                <button onClick={() => selectHold(item)}>
                  사유 입력 후 판단
                </button>
                <button disabled={busy} onClick={() => void retry(item)}>
                  원본 재연결 재시도
                </button>
              </div>
            </article>
          ))}
          <details open={!!hold.sop_uid}>
            <summary>선택한 보류의 사유 / 연결 정정</summary>
            <form
              className="search-grid"
              onSubmit={(event) => {
                event.preventDefault();
                setConfirmHold(true);
              }}
            >
              {Object.entries({
                sop_uid: "선택한 SOP UID",
                before_study_id: "기존 검사 ID",
                before_issuer: "기존 발급 주체",
                before_patient_id: "기존 환자 ID",
                original_key: "원본 키",
                reason: "판단 / 정정 사유",
              }).map(([key, label]) => (
                <label key={key}>
                  {label}
                  <input
                    readOnly={key !== "reason"}
                    required
                    maxLength={key === "reason" ? 1000 : 128}
                    value={hold[key as keyof typeof hold]}
                    onChange={(e) =>
                      setHold({ ...hold, [key]: e.target.value })
                    }
                  />
                </label>
              ))}
              <label>
                조치
                <select
                  value={hold.action}
                  onChange={(e) => setHold({ ...hold, action: e.target.value })}
                >
                  <option value="approve">원래 연결 승인</option>
                  <option value="reassign">확인한 환자·검사로 재지정</option>
                </select>
              </label>
              {hold.action === "reassign" &&
                ["study_id", "issuer", "patient_id"].map((key) => (
                  <label key={key}>
                    새 {key}
                    <input
                      required
                      value={hold[("after_" + key) as keyof typeof hold]}
                      onChange={(e) =>
                        setHold({ ...hold, ["after_" + key]: e.target.value })
                      }
                    />
                  </label>
                ))}
              <button disabled={busy || !hold.sop_uid}>사유와 대상 확인</button>
            </form>
            {confirmHold && (
              <div className="conflict" role="alert">
                <p>
                  선택한 SOP의{" "}
                  {hold.action === "approve" ? "기존 연결 승인" : "연결 재지정"}
                  과 사유를 서버에 기록합니다.
                </p>
                <button onClick={() => setConfirmHold(false)}>계속 검토</button>
                <button onClick={() => void resolveHold()}>
                  확인한 판단 기록
                </button>
              </div>
            )}
          </details>
          <h3>
            해결 완료 이력 ·{" "}
            {busy ? "조회 중" : error ? "확인 실패" : `현재 ${rows.length}건`}
          </h3>
          {!busy && !error && !rows.length && <p>해결 이력 0건</p>}
          {rows.map((row, index) => (
            <details className="record" key={row.resolution_id || index}>
              <summary>
                {row.action} · {row.sop_uid} ·{" "}
                {row.resolved_at || row.occurred_at}
              </summary>
              <pre>{JSON.stringify(row, null, 2)}</pre>
            </details>
          ))}
        </section>
      )}
      {mode === "roles" && (
        <section aria-label="서버 신뢰 역할 관리">
          <h3>서버 역할 관리</h3>
          <p>
            인증된 내 역할:{" "}
            <strong>{roles?.caller_role || me?.role || "조회 중"}</strong>
          </p>
          <p className="hint">
            서버 역할 저장소와 설정에서 확인한 권한입니다. 클라이언트가 호출자
            역할을 지정하지 않습니다.
          </p>
          {roles && (
            <>
              <h3>역할 배정 기록 {roles.roles.length}건</h3>
              {roles.roles.length === 0 && (
                <p>
                  배정 기록이 없습니다. 서버 설정으로 지정한 관리자는 별도로
                  적용될 수 있습니다.
                </p>
              )}
              <div className="table-scroll">
                <table>
                  <caption>현재 서버의 권한 배정</caption>
                  <thead>
                    <tr>
                      <th>대상 UID</th>
                      <th>역할</th>
                      <th>사유</th>
                      <th>적용 시간</th>
                    </tr>
                  </thead>
                  <tbody>
                    {roles.roles.map((row) => (
                      <tr key={row.target_uid}>
                        <td>
                          <code>{row.target_uid}</code>
                        </td>
                        <td>{row.role}</td>
                        <td>{row.reason}</td>
                        <td>{row.updated_at}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          <form
            onSubmit={(event) => {
              event.preventDefault();
              setConfirmRole(true);
            }}
          >
            <fieldset disabled={busy || roles?.caller_role !== "admin"}>
              <legend>사용자 역할 변경 · 관리자 전용</legend>
              <label>
                대상 사용자 UID
                <input
                  required
                  maxLength={128}
                  value={roleForm.target_uid}
                  onChange={(e) =>
                    setRoleForm({
                      ...roleForm,
                      target_uid: e.target.value.trim(),
                    })
                  }
                />
              </label>
              <button
                type="button"
                disabled={!roleForm.target_uid || busy}
                onClick={async () => {
                  setBusy(true);
                  setError("");
                  try {
                    const data = await api.get<any>(
                      "/admin/roles" +
                        query({ target_uid: roleForm.target_uid }),
                    );
                    setMessage(`조회한 대상의 서버 역할: ${data.target_role}`);
                  } catch (error) {
                    setError((error as Error).message);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                대상 역할 조회
              </button>
              <label>
                변경할 역할
                <select
                  value={roleForm.new_role}
                  onChange={(e) =>
                    setRoleForm({ ...roleForm, new_role: e.target.value })
                  }
                >
                  {(roles?.valid_roles || ["viewer", "reviewer", "admin"]).map(
                    (role) => (
                      <option key={role}>{role}</option>
                    ),
                  )}
                </select>
              </label>
              <label>
                변경 사유
                <input
                  required
                  maxLength={256}
                  value={roleForm.reason}
                  onChange={(e) =>
                    setRoleForm({ ...roleForm, reason: e.target.value })
                  }
                />
              </label>
              <button
                disabled={
                  roleForm.target_uid === roles?.caller_uid ||
                  !roleForm.reason.trim()
                }
              >
                변경 대상과 사유 검토
              </button>
            </fieldset>
          </form>
          {roles?.caller_role !== "admin" && (
            <p className="warning">
              서버가 관리자 역할을 확인한 계정에서만 변경할 수 있습니다.
            </p>
          )}
          {confirmRole && (
            <div className="conflict" role="alert">
              <p>
                대상 {roleForm.target_uid}의 역할을 {roleForm.new_role}로
                변경합니다. 사유: {roleForm.reason}
              </p>
              <button onClick={() => setConfirmRole(false)}>취소</button>
              <button onClick={() => void changeRole()}>
                검토한 역할 변경 요청
              </button>
            </div>
          )}
        </section>
      )}
    </Dialog>
  );
}
