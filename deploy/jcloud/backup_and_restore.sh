#!/usr/bin/env bash
# C-D07 (16.3): Consistent backup and separate-environment restore verification script.
set -euo pipefail

MODE="${1:-}"
DATA_DIR="${PACS_DATA_DIR:-/var/lib/pacs-data}"
BACKUP_DIR="${PACS_BACKUP_DIR:-/var/backups/pacs}"

usage() {
  echo "Usage:"
  echo "  $0 backup                  # Create checksummed tar.gz snapshot of PACS_DATA_DIR"
  echo "  $0 verify-restore <tar.gz> # Restore into an isolated temp directory and verify SHA-256 + SQLite integrity"
  exit 1
}

if [[ "${MODE}" == "backup" ]]; then
  mkdir -p "${BACKUP_DIR}"
  STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
  STAGE="$(mktemp -d)"
  trap 'rm -rf "${STAGE}"' EXIT

  # Copy files and use sqlite3 .backup for consistent DB snapshots if sqlite3 exists.
  cp -a "${DATA_DIR}/." "${STAGE}/"
  if command -v sqlite3 >/dev/null 2>&1; then
    for db in "${DATA_DIR}"/*.sqlite3; do
      [[ -f "${db}" ]] || continue
      base="$(basename "${db}")"
      rm -f "${STAGE}/${base}"
      sqlite3 "${db}" ".backup '${STAGE}/${base}'"
    done
  fi

  ARCHIVE="${BACKUP_DIR}/pacs-backup-${STAMP}.tar.gz"
  tar -C "${STAGE}" -czf "${ARCHIVE}" .
  sha256sum "${ARCHIVE}" > "${ARCHIVE}.sha256"
  echo "Backup created: ${ARCHIVE}"
  cat "${ARCHIVE}.sha256"

elif [[ "${MODE}" == "verify-restore" ]]; then
  ARCHIVE="${2:-}"
  [[ -f "${ARCHIVE}" ]] || usage
  [[ -f "${ARCHIVE}.sha256" ]] && sha256sum -c "${ARCHIVE}.sha256"

  RESTORE_DIR="$(mktemp -d)"
  trap 'rm -rf "${RESTORE_DIR}"' EXIT
  tar -C "${RESTORE_DIR}" -xzf "${ARCHIVE}"

  python3 - "${RESTORE_DIR}" <<'PY'
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys

root = Path(sys.argv[1])
checked_files = 0
for path in root.rglob("*"):
    if not path.is_file():
        continue
    if path.suffix == ".sqlite3":
        conn = sqlite3.connect(path)
        res = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.close()
        if res != "ok":
            raise SystemExit(f"SQLite integrity check failed for {path.name}: {res}")
        checked_files += 1
    elif len(path.stem) == 64 and all(c in "0123456789abcdef" for c in path.stem):
        digest = sha256(path.read_bytes()).hexdigest()
        if digest != path.stem:
            raise SystemExit(f"Hash mismatch after restore for {path.name}")
        checked_files += 1
print(f"Restore verification OK ({checked_files} content-addressed files and SQLite DBs verified).")
PY
else
  usage
fi
