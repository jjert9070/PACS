"""Read members of the (possibly still downloading) dataset zip in place, checking every CRC. Nothing is extracted.

The listing is the zip's central directory saved as JSON rows [name, header offset, compressed size, size, method, crc].
"""

import json
import os
from pathlib import Path
import re
import zlib

CASE = re.compile(r"Dataset/annotated/image/(Kavo|Meyer|Newtom)/([KMN]\d\d)/[^/]+\.dcm")
LABEL = re.compile(r"([KMN]\d\d)__[KMN]\d\d_R0([1-4])(?:\(\d\))?\.mrk\.json")
MAX_MEMBER = 20_000_000


class Archive:
    def __init__(self, path: Path, listing: Path):
        self.path = path
        available = float("inf") if path.is_dir() else os.path.getsize(path)
        cases: dict[str, list[list]] = {}
        self.vendor: dict[str, str] = {}
        complete: dict[str, bool] = {}
        for row in json.loads(listing.read_text(encoding="utf-8")):
            match = CASE.fullmatch(row[0])
            if match:
                vendor, case = match.groups()
                cases.setdefault(case, []).append(row)
                self.vendor[case] = vendor
                complete[case] = (
                    complete.get(case, True) and row[1] + row[2] + 1024 < available
                )
        self.all_cases = sorted(cases)
        self._rows = {
            case: sorted(rows) for case, rows in cases.items() if complete[case]
        }

    @property
    def cases(self) -> list[str]:
        return sorted(self._rows)

    def members(self, case: str):
        """(short name, bytes) of every DICOM of a case, verified against the archive CRC."""
        if self.path.is_dir():
            for name, _, _, size, _, crc in self._rows[case]:
                # CASE.fullmatch in __init__ limits paths to the known dataset layout.
                target = (self.path / name).resolve()
                if (
                    not target.is_relative_to(self.path.resolve())
                    or size > MAX_MEMBER
                    or target.stat().st_size != size
                ):
                    raise ValueError("invalid member path or size")
                raw = target.read_bytes()
                if size > MAX_MEMBER or len(raw) != size or zlib.crc32(raw) != crc:
                    raise ValueError("size or CRC mismatch")
                yield name.rsplit("/", 1)[1], raw
            return
        with self.path.open("rb") as stream:
            for name, offset, packed, size, method, crc in self._rows[case]:
                if size > MAX_MEMBER or method not in (0, 8):
                    raise ValueError("unexpected member")
                stream.seek(offset)
                head = stream.read(30)
                if head[:4] != b"PK\x03\x04":
                    raise ValueError("not a zip member")
                stream.seek(
                    int.from_bytes(head[26:28], "little")
                    + int.from_bytes(head[28:30], "little"),
                    1,
                )
                raw = stream.read(packed)
                if method == 8:
                    unpack = zlib.decompressobj(-15)
                    raw = unpack.decompress(raw, size + 1)
                if len(raw) != size or zlib.crc32(raw) != crc:
                    raise ValueError("CRC mismatch")
                yield name.rsplit("/", 1)[1], raw


def label_files(folder: Path) -> dict[str, list[tuple[str, Path]]]:
    """case -> [(region, file)]. The region comes from the file name; it is not checked against the anatomy."""
    found: dict[str, list[tuple[str, Path]]] = {}
    for path in sorted(folder.iterdir()):
        match = LABEL.fullmatch(path.name)
        if match is None:
            raise ValueError("unexpected label file name")
        found.setdefault(match.group(1), []).append(("R0" + match.group(2), path))
    return found
