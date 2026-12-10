"""Write docs/handoff/c-review-results-examples.json: real SaveResult and LoadResult shapes for A (#39 C17).

The responses come from save_review and load_review on synthetic originals with a mocked Firestore,
the same fixture as test_review_store. Opaque tokens and times are replaced by placeholders, and
PIL images and bytes are described instead of serialised.
Run: uv run --locked python experiments/review_examples.py
"""

from dataclasses import replace
import json
import re
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from local_storage import LocalStorageError  # noqa: E402
from review_store import load_review, save_review  # noqa: E402
from tests import test_review_store  # noqa: E402

OUTPUT = ROOT / "docs" / "handoff" / "c-review-results-examples.json"


class _Fixture(unittest.TestCase):
    setUp = test_review_store.ReviewStoreTests.setUp
    history = test_review_store.ReviewStoreTests.history

    def runTest(self):  # pragma: no cover - not run as a test
        pass


def _clean(value):
    """JSON-ready copy: images and records summarised, opaque server values replaced."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in ("version_token", "current_version") and isinstance(item, str):
                out[key] = "<opaque version token>"
            elif key == "saved_at" and isinstance(item, str):
                out[key] = "<server time>"
            elif key == "result_key" and isinstance(item, str):
                if not re.fullmatch(r"[0-9a-f]{64}[.]png", item):
                    raise ValueError(f"unexpected result_key format: {item!r}")
                out[key] = "<sha256 of encoded result png>.png"
            else:
                out[key] = _clean(item)
        return out
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if hasattr(value, "image") and hasattr(value, "source_id"):            # ViewerSource
        return {"type": "ViewerSource", "source_id": value.source_id, "file_format": value.file_format,
                "size": list(value.image.size)}
    if hasattr(value, "result") and hasattr(value, "algorithm_id"):        # ProcessingRecord
        return {"type": "ProcessingRecord", "algorithm_id": value.algorithm_id,
                "algorithm_version": value.algorithm_version, "parameters": value.parameters,
                "roi": list(value.roi) if value.roi else None, "environment": value.environment,
                "result_size": list(value.result.size)}
    return value


def build() -> dict:
    fixture = _Fixture()
    fixture.setUp()
    try:
        args, draft, ref, key = fixture.args, fixture.draft, fixture.ref, fixture.key
        examples = {}
        saved = save_review(*args, draft, None, "b" * 32)
        examples["saved"] = saved
        examples["reused (same operation_id and same draft resent)"] = save_review(*args, draft, None, "b" * 32)
        examples["conflict: stale_version (saved from an older version_token)"] = save_review(
            *args, dict(draft, annotations=[]), None, "c" * 32)
        examples["conflict: operation_payload_mismatch (same operation_id, different draft)"] = save_review(
            *args, dict(draft, processing=None, roi=None, roi_statistics=None), None, "b" * 32)
        examples["rejected: source_mismatch (other owner)"] = save_review(
            *args, dict(draft, source_ref=dict(ref, owner_uid="someone-else")), None, "d" * 32)
        with patch("review_storage.save_original", side_effect=LocalStorageError("disk")):
            examples["failed: result file not written"] = save_review(
                *args, dict(draft, processing=replace(draft["processing"], parameters={"radius": 3})),
                saved["snapshot"]["version_token"], "e" * 32)
        fixture.store.error = 503
        examples["failed: metadata after the result file (retry with retry_review)"] = save_review(
            *args, dict(draft, annotations=[]), saved["snapshot"]["version_token"], "f" * 32)
        fixture.store.error = None
        loads = {
            "ok": load_review(*args, ref, key),
            "not_found": load_review(*args, ref, "9" * 32),
        }
        (original,) = sorted(args[2].rglob(ref["source_id"] + ".dcm"))
        original.rename(original.with_suffix(".moved"))
        loads["failed: original_unavailable"] = load_review(*args, ref, key)
        return {
            "note": ("Synthetic data, mocked Firestore. Tokens and times are opaque placeholders. "
                     "Pass snapshot.version_token as expected_version on the next save."),
            "save_review": _clean(examples),
            "load_review": _clean(loads),
        }
    finally:
        fixture.doCleanups()


def render() -> str:
    return json.dumps(build(), ensure_ascii=False, indent=2, allow_nan=False, sort_keys=False) + "\n"


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
