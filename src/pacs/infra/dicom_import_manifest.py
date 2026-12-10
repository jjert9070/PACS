"""Persist expected DICOM originals alongside the existing host-local store."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

MAX_IMPORT_FILES = 4096


class ImportManifestConflict(ValueError):
    pass


def import_manifest(root: Path, scope: tuple[str, ...],
                    expected: dict[str, str] | None = None) -> dict[str, str]:
    key = sha256(json.dumps(scope, ensure_ascii=False).encode("utf-8")).hexdigest()
    database = root / "dicom-imports.sqlite3"
    if expected is None and not database.exists():
        return {}
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE IF NOT EXISTS imports (scope TEXT PRIMARY KEY, expected TEXT NOT NULL)")
        if expected is not None:
            connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT expected FROM imports WHERE scope = ?", (key,)).fetchone()
        files = json.loads(row[0]) if row else {}
        if expected is not None:
            if any(uid in files and files[uid] != digest for uid, digest in expected.items()):
                raise ImportManifestConflict("같은 SOP UID에 다른 원본을 등록할 수 없습니다.")
            files.update(expected)
            if len(files) > MAX_IMPORT_FILES:
                raise ValueError(f"시리즈당 DICOM 파일은 {MAX_IMPORT_FILES}개까지 등록할 수 있습니다.")
            connection.execute(
                "INSERT INTO imports VALUES (?, ?) ON CONFLICT(scope) DO UPDATE SET expected = excluded.expected",
                (key, json.dumps(files)),
            )
    return files
