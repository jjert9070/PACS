"""The committed SaveResult/LoadResult examples for A match the service (#39 C17)."""

import json
import unittest

from experiments import review_examples as examples

SAVE_FIELDS = {"status", "code", "stage", "operation_id", "snapshot", "current_version", "file_saved", "retryable"}
LOAD_FIELDS = {"status", "code", "snapshot", "source", "processing_record"}


class ReviewExampleTests(unittest.TestCase):
    def test_committed_file_matches_the_service(self):
        committed = examples.OUTPUT.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(committed, examples.render(), "Run: uv run --locked python experiments/review_examples.py")

    def test_examples_use_the_contract_fields_and_statuses(self):
        data = json.loads(examples.OUTPUT.read_text(encoding="utf-8"))
        saves, loads = data["save_review"].values(), data["load_review"].values()
        for result in saves:
            self.assertEqual(set(result), SAVE_FIELDS)
            self.assertEqual(result["snapshot"] is None, result["status"] not in ("saved", "reused"))
        self.assertEqual({r["status"] for r in saves}, {"saved", "reused", "conflict", "rejected", "failed"})
        self.assertEqual({r["code"] for r in saves if r["status"] == "conflict"},
                         {"stale_version", "operation_payload_mismatch"})
        for result in loads:
            self.assertEqual(set(result), LOAD_FIELDS)
            if result["status"] != "ok":
                self.assertIsNone(result["source"])
                self.assertIsNone(result["processing_record"])
        self.assertEqual({r["status"] for r in loads}, {"ok", "not_found", "failed"})


if __name__ == "__main__":
    unittest.main()
