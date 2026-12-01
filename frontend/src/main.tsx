import ReactDOM from "react-dom/client";
import App from "./app/App";
import { ErrorBoundary } from "./shared/ui";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <ErrorBoundary title="워크스테이션 안전 복구 모드">
    <App />
  </ErrorBoundary>,
);
