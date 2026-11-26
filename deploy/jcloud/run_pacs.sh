#!/usr/bin/env bash
# C-D07 (16.3): JCloud PACS launcher with strict .env loading and persistent data path.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ENV_FILE="${PACS_ENV_FILE:-${APP_ROOT}/.env}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "[ERROR] Environment file not found: ${ENV_FILE}" >&2
  echo "Copy deploy/jcloud/.env.example to ${ENV_FILE} and fill Firebase credentials." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a

export PACS_FIREBASE_PROJECT_ID="${PACS_FIREBASE_PROJECT_ID:-${FIREBASE_PROJECT_ID:-}}"
export PACS_FIREBASE_API_KEY="${PACS_FIREBASE_API_KEY:-${FIREBASE_WEB_API_KEY:-}}"
: "${PACS_FIREBASE_PROJECT_ID:?PACS_FIREBASE_PROJECT_ID is required}"
: "${PACS_FIREBASE_API_KEY:?PACS_FIREBASE_API_KEY is required}"
export PACS_LOCAL_STORAGE_DIR="${PACS_LOCAL_STORAGE_DIR:-${PACS_DATA_DIR:-/var/lib/pacs-data}}"
export PACS_DATA_DIR="${PACS_LOCAL_STORAGE_DIR}"
PACS_HOST="${PACS_HOST:-127.0.0.1}"
PACS_PORT="${PACS_PORT:-8501}"

mkdir -p "${PACS_LOCAL_STORAGE_DIR}"
chmod 700 "${PACS_LOCAL_STORAGE_DIR}"

cd "${APP_ROOT}"
exec uv run streamlit run app.py \
  --server.address="${PACS_HOST}" \
  --server.port="${PACS_PORT}" \
  --server.headless=true \
  --browser.gatherUsageStats=false
