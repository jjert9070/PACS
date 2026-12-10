"""Runtime configuration for the FastAPI PACS backend (no secrets logged)."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)


@dataclass(frozen=True)
class ApiSettings:
    firebase_project_id: str
    firebase_api_key: str
    local_storage_dir: Path
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    orthanc_dicomweb_url: str = ""
    orthanc_username: str = ""
    orthanc_password: str = ""
    admin_uids: tuple[str, ...] = ("owner", "admin")
    admin_emails: tuple[str, ...] = ()
    plugins: tuple[str, ...] = ()
    dental_ai_mode: str = "off"
    dental_prediction_dir: Path | None = None
    # runtime mode (#105): model folder with run.json + model.pt, and the separate torch environment's python
    dental_model_dir: Path | None = None
    dental_worker_python: Path | None = None
    dental_runtime_factor: int = 2
    dental_runtime_min_score: float = 0.3
    dental_runtime_timeout_s: float = 300.0
    dental_runtime_memory_mb: int = 8192
    dental_calibration_file: Path | None = None


def load_settings() -> ApiSettings:
    project_id = (
        os.environ.get("PACS_FIREBASE_PROJECT_ID")
        or os.environ.get("FIREBASE_PROJECT_ID")
        or ""
    ).strip()
    api_key = (
        os.environ.get("PACS_FIREBASE_API_KEY")
        or os.environ.get("FIREBASE_WEB_API_KEY")
        or ""
    ).strip()
    storage_dir = Path(
        os.environ.get("PACS_LOCAL_STORAGE_DIR")
        or os.environ.get("PACS_DATA_DIR")
        or ".local-data"
    ).resolve()
    raw_origins = os.environ.get("PACS_CORS_ORIGINS", "").strip()
    if raw_origins:
        origins = tuple(item.strip() for item in raw_origins.split(",") if item.strip())
    else:
        origins = DEFAULT_CORS_ORIGINS
    orthanc_url = os.environ.get("PACS_ORTHANC_DICOMWEB_URL", "").strip()
    orthanc_user = os.environ.get("PACS_ORTHANC_USERNAME", "").strip()
    orthanc_pass = os.environ.get("PACS_ORTHANC_PASSWORD", "").strip()
    raw_admin_uids = os.environ.get("PACS_ADMIN_UIDS", "").strip()
    if raw_admin_uids:
        admin_uids = tuple(item.strip() for item in raw_admin_uids.split(",") if item.strip())
    else:
        admin_uids = ("owner", "admin")
    raw_admin_emails = os.environ.get("PACS_ADMIN_EMAILS", "").strip()
    admin_emails = (
        tuple(item.strip() for item in raw_admin_emails.split(",") if item.strip())
        if raw_admin_emails
        else ()
    )
    plugins = tuple(item.strip() for item in os.environ.get("PACS_PLUGINS", "").split(",") if item.strip())
    raw_predictions = os.environ.get("PACS_DENTAL_PREDICTION_DIR", "").strip()

    def path(name: str) -> Path | None:
        raw = os.environ.get(name, "").strip()
        return Path(raw).resolve() if raw else None

    def number(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, "").strip() or default)
        except ValueError:
            return default

    def whole(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, "").strip() or default)
        except ValueError:
            return default
    return ApiSettings(
        firebase_project_id=project_id,
        firebase_api_key=api_key,
        local_storage_dir=storage_dir,
        cors_origins=origins,
        orthanc_dicomweb_url=orthanc_url,
        orthanc_username=orthanc_user,
        orthanc_password=orthanc_pass,
        admin_uids=admin_uids,
        admin_emails=admin_emails,
        plugins=plugins,
        dental_ai_mode=os.environ.get("PACS_DENTAL_AI_MODE", "").strip() or "off",
        dental_prediction_dir=Path(raw_predictions).resolve() if raw_predictions else None,
        dental_model_dir=path("PACS_DENTAL_MODEL_DIR"),
        dental_worker_python=path("PACS_DENTAL_WORKER_PYTHON"),
        dental_runtime_factor=whole("PACS_DENTAL_RUNTIME_FACTOR", 2),
        dental_runtime_min_score=number("PACS_DENTAL_RUNTIME_MIN_SCORE", 0.3),
        dental_runtime_timeout_s=number("PACS_DENTAL_RUNTIME_TIMEOUT_S", 300.0),
        dental_runtime_memory_mb=whole("PACS_DENTAL_RUNTIME_MEMORY_MB", 8192),
        dental_calibration_file=path("PACS_DENTAL_CALIBRATION_FILE"),
    )
