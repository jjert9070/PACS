import { Component, type ErrorInfo, type ReactNode } from "react";

type ErrorBoundaryProps = {
  title?: string;
  description?: string;
  fallbackActionLabel?: string;
  onFallbackAction?: () => void;
  resetKey?: string | number;
  children: ReactNode;
};

type ErrorBoundaryState = {
  error: Error | null;
};

export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("[PACS ErrorBoundary]", error, info.componentStack);
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps) {
    if (
      this.state.error &&
      prevProps.resetKey !== undefined &&
      prevProps.resetKey !== this.props.resetKey
    ) {
      this.setState({ error: null });
    }
  }

  render() {
    if (!this.state.error) return this.props.children;
    const msg = this.state.error.message || "알 수 없는 렌더링 오류";
    const isChunkMismatch =
      msg.includes("Failed to fetch dynamically imported module") ||
      msg.includes("Importing a module script failed");
    const title = isChunkMismatch
      ? "새 버전 업데이트 감지 (페이지 새로고침 필요)"
      : this.props.title || "화면 복구 모드";
    const description = isChunkMismatch
      ? "서버에 새로운 버전이 배포되어 이전 3D 모듈 파일 이름이 변경되었습니다. 최신 버전으로 새로고침하면 정상 작동합니다."
      : this.props.description ||
        "예기치 않은 메모리 또는 렌더링 오류가 감지되어 안전 복구 화면으로 전환했습니다. 저장된 초안과 원본 DICOM은 보호됩니다.";
    return (
      <section
        role="alert"
        className="error-boundary-panel"
        style={{
          margin: "24px auto",
          maxWidth: "560px",
          padding: "20px 24px",
          borderRadius: "12px",
          border: "1.5px solid #f87171",
          background: "#161b26",
          color: "#f8fafc",
          boxShadow: "0 12px 32px rgba(0, 0, 0, 0.55)",
        }}
      >
        <h2 style={{ margin: "0 0 8px", fontSize: "16px", color: "#fecaca" }}>
          {title}
        </h2>
        <p style={{ margin: "0 0 12px", fontSize: "13px", lineHeight: 1.5 }}>
          {description}
        </p>
        <p
          style={{
            margin: "0 0 16px",
            padding: "8px 10px",
            borderRadius: "6px",
            background: "#0b1018",
            color: "#94a3b8",
            fontSize: "12px",
            fontFamily: "monospace",
            overflowWrap: "anywhere",
          }}
        >
          {msg}
        </p>
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          {isChunkMismatch ? (
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                padding: "7px 14px",
                borderRadius: "8px",
                border: "1px solid #38bdf8",
                background: "#0284c7",
                color: "#ffffff",
                fontSize: "12.5px",
                fontWeight: 700,
                cursor: "pointer",
              }}
            >
              최신 버전으로 새로고침
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => this.setState({ error: null })}
            style={{
              padding: "7px 14px",
              borderRadius: "8px",
              border: "1px solid #38bdf8",
              background: "#0369a1",
              color: "#ffffff",
              fontSize: "12.5px",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            다시 시도
          </button>
          {this.props.onFallbackAction && this.props.fallbackActionLabel ? (
            <button
              type="button"
              onClick={() => {
                this.setState({ error: null });
                this.props.onFallbackAction?.();
              }}
              style={{
                padding: "7px 14px",
                borderRadius: "8px",
                border: "1px solid #475569",
                background: "#1e293b",
                color: "#f8fafc",
                fontSize: "12.5px",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              {this.props.fallbackActionLabel}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                padding: "7px 14px",
                borderRadius: "8px",
                border: "1px solid #475569",
                background: "#1e293b",
                color: "#f8fafc",
                fontSize: "12.5px",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              워크스테이션 새로고침
            </button>
          )}
        </div>
      </section>
    );
  }
}
