import { useState } from "react";
import { ScanLine } from "lucide-react";
import { ApiClient } from "../../shared/api";
import type { Session } from "../../entities";
import { LoginParticles } from "./LoginParticles";

export function Login({
  api,
  notice,
  health,
  onLogin,
}: {
  api: ApiClient;
  notice: string;
  health: string;
  onLogin: (session: Session) => void;
}) {
  const remembered = () => {
    try {
      return localStorage.getItem("pacs.rememberedEmail") || "";
    } catch {
      return "";
    }
  };
  const [email, setEmail] = useState(remembered),
    [password, setPassword] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [remember, setRemember] = useState(() => !!remembered()),
    [paused, setPaused] = useState(false);
  return (
    <div className="login-shell">
      <main className="login-page">
        <a href="#login" className="skip-link">
          로그인 양식으로 건너뛰기
        </a>
        <img
          className="login-background"
          src="/login-mri.jpg"
          alt="MRI 검사 장비"
        />
        <div className="login-shade" />
        <LoginParticles paused={paused} />
        <a className="login-brand brand" href="#login">
          <ScanLine /> PACS <span>CLINICAL WORKSTATION</span>
        </a>
        <section className="login-intro" aria-label="시스템 소개">
          <h1>의료영상 조회 시스템</h1>
          <p>
            환자 정보, 검사 내역, 원본 영상과 판독 기록을 한곳에서 조회하고 관리할 수
            있습니다.
          </p>
          <ul className="status-strip" aria-label="서버 상태">
            <li className={health === "200 정상" ? "good" : "warning"}>
              FastAPI · {health}
            </li>
            <li>Orthanc · 로그인 후 확인</li>
          </ul>
          <p className="login-disclaimer">
            교육용 PACS · 임상 진단용으로 검증되지 않았습니다.
          </p>
        </section>
        <section className="login-card" id="login" tabIndex={-1} aria-labelledby="login-heading">
          <h2 id="login-heading">로그인</h2>
        <p>팀 Firebase 계정으로 로그인하세요.</p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            setError("");
            try {
              const result = await api.post<Session>(
                "/auth/login",
                { email, password },
                false,
              );
              setPassword("");
              try {
                if (remember)
                  localStorage.setItem("pacs.rememberedEmail", email);
                else localStorage.removeItem("pacs.rememberedEmail");
              } catch {
                /* Login is usable when preferences cannot be saved. */
              }
              onLogin(result);
            } catch (error) {
              setError((error as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <label>
            이메일
            <input
              required
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@example.com"
            />
          </label>
          <label className="check-label">
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => {
                setRemember(e.target.checked);
                if (!e.target.checked)
                  try {
                    localStorage.removeItem("pacs.rememberedEmail");
                  } catch {
                    /* Preference unavailable. */
                  }
              }}
            />
            이메일만 기억하기 (공용 PC에서는 해제)
          </label>
          <label>
            비밀번호
            <input
              required
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          {error ? (
            <p className="error" role="alert">
              {error}
            </p>
          ) : notice ? (
            /만료|오류|실패|거절|차단|권한|못|불가|경고|초과/.test(notice) ? (
              <p className="error" role="alert">
                {notice}
              </p>
            ) : (
              <p className="login-notice" role="status">
                {notice}
              </p>
            )
          ) : null}
          <button type="submit" className="primary full" disabled={busy}>
            {busy ? "로그인 확인 중…" : "로그인 →"}
          </button>
        </form>
        <button
          type="button"
          className="motion-toggle"
          onClick={() => setPaused((n) => !n)}
          aria-pressed={paused}
        >
          {paused ? "배경 움직임 켜기" : "배경 움직임 끄기"}
        </button>
        <p className="hint">
          프로젝트 {__PACS_PROJECT_ID__}{" "}
          <br />
          토큰은 메모리에만 보관하며 로그아웃 시 즉시 삭제합니다. 보고서 초안은
          현재 기기에 계정·원본별로 보관됩니다.
        </p>
      </section>
      </main>
      <footer className="login-footer">
        PACS / React · Cornerstone3D · VTK.js{" "}
        <a href="/third-party-notices.txt" target="_blank" rel="noreferrer">
          프로젝트 및 라이선스
        </a>
      </footer>
    </div>
  );
}
