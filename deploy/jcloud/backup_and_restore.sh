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
  WORK_DIR="$(mktemp -d -- "${BACKUP_DIR%/}/.pacs-backup-XXXXXXXX")"
  STAGE=""
  trap 'rm -rf -- "${WORK_DIR}"; if [[ -n "${STAGE}" ]]; then rm -rf -- "${STAGE}"; fi' EXIT
  STAGE="$(mktemp -d)"

  # Snapshot retry records before copying the immutable originals they can reference.
  python3 - "${DATA_DIR}" "${STAGE}" <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

data, stage = (Path(arg).resolve() for arg in sys.argv[1:])
for database in data.rglob("*.sqlite3"):
    if not database.is_file():
        continue
    destination = stage / database.relative_to(data)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source, \
         closing(sqlite3.connect(destination)) as snapshot:
        source.backup(snapshot)
        snapshot.execute("PRAGMA journal_mode=DELETE")
PY
  tar --exclude='*.sqlite3' --exclude='*.sqlite3-wal' --exclude='*.sqlite3-shm' --exclude='*.sqlite3-journal' \
    -C "${DATA_DIR}" -cf - . | tar -C "${STAGE}" -xpf -

  ARCHIVE="${BACKUP_DIR%/}/pacs-backup-${STAMP}-${WORK_DIR##*-}.tar.gz"
  tar -C "${STAGE}" -czf "${WORK_DIR}/archive.tar.gz" .
  sha256sum < "${WORK_DIR}/archive.tar.gz" > "${WORK_DIR}/archive.sha256"
  # Publish the completed archive only after its checksum is available.
  ln -T -- "${WORK_DIR}/archive.sha256" "${ARCHIVE}.sha256"
  if ! ln -T -- "${WORK_DIR}/archive.tar.gz" "${ARCHIVE}"; then
    rm -f -- "${ARCHIVE}.sha256"
    exit 1
  fi
  echo "Backup created: ${ARCHIVE}"
  cat "${ARCHIVE}.sha256"

elif [[ "${MODE}" == "verify-restore" ]]; then
  ARCHIVE="${2:-}"
  [[ -f "${ARCHIVE}" ]] || usage
  if [[ ! -f "${ARCHIVE}.sha256" ]] ||
     ! IFS=' ' read -r EXPECTED_HASH _ < "${ARCHIVE}.sha256" ||
     [[ ! "${EXPECTED_HASH}" =~ ^[[:xdigit:]]{64}$ ]]; then
    echo "Backup checksum is missing or invalid: ${ARCHIVE}.sha256" >&2
    exit 1
  fi
  # Legacy checksum files can point to the original location. Hash the requested archive.
  ACTUAL_HASH="$(sha256sum < "${ARCHIVE}")"
  if [[ "${ACTUAL_HASH%% *}" != "${EXPECTED_HASH,,}" ]]; then
    echo "Backup checksum mismatch: ${ARCHIVE}" >&2
    exit 1
  fi

  RESTORE_DIR="$(mktemp -d)"
  trap 'rm -rf "${RESTORE_DIR}"' EXIT
  tar -C "${RESTORE_DIR}" -xzf "${ARCHIVE}"

  python3 - "${RESTORE_DIR}" <<'PY'
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
import sys

root = Path(sys.argv[1])
checked_files = 0
for path in root.rglob("*"):
    if not path.is_file():
        continue
    if path.suffix == ".sqlite3":
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            res = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if res != "ok":
                raise SystemExit(f"SQLite integrity check failed for {path.name}: {res}")
            if path.name == "pending-links.sqlite3":
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )}
                for table, extension in (("pending_links", r"png|jpg"), ("pending_dicom", "dcm")):
                    if table not in tables:
                        continue
                    for (key,) in conn.execute(f"SELECT DISTINCT original_key FROM {table}"):
                        if not isinstance(key, str) or not re.fullmatch(
                            rf"[0-9a-f]{{64}}\.(?:{extension})", key
                        ):
                            raise SystemExit(f"Invalid original reference in {table}")
                        original = path.with_name(key)
                        if original.is_symlink() or not original.is_file():
                            raise SystemExit(f"Missing original referenced by {table}")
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
