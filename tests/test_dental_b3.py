"""#105 B3 / BT-06: an AI box and its manual edit are stored side by side, with the reason, through the real API."""

import unittest

from tests.test_plugins_api import BOTH, PluginApiCase


def setUpModule():
    # PluginApiCase caches its registered originals in a folder removed when the module that made it ends.
    # Forget the cache on both sides so no module reuses a folder another module already removed.
    PluginApiCase.registered = None


def tearDownModule():
    PluginApiCase.registered = None


class ReviewStorageTests(PluginApiCase):
    def test_ai_original_and_manual_edit_survive_save_and_reopen_with_their_sources(self):
        mock = self.app(BOTH, dental_ai_mode="mock")
        original = self.post("dental-measurement/analyze", {"mode": "ai"}, mock)["cards"][0]["finding"]
        edited = self.manual(center_mm=original["center_mm"], size_mm=[original["size_mm"][0] - 1,
                                                                        *original["size_mm"][1:]])[0]["finding"]
        saved = self.save(mock, findings=[original, edited], reason="축1을 1mm 줄여 확정")
        reopened = self.post("findings/load", client=mock)
        self.assertEqual((reopened["revision"], reopened["reason"]), (saved["revision"], "축1을 1mm 줄여 확정"))
        by_source = {c["finding"]["source"]: c for c in reopened["cards"]}
        self.assertEqual(set(by_source), {"ai_prediction", "manual"})
        self.assertEqual(by_source["ai_prediction"]["finding"], original)     # model version and score kept
        self.assertTrue(by_source["ai_prediction"]["simulated"])
        self.assertEqual((by_source["manual"]["finding"]["model_version"], by_source["manual"]["simulated"]),
                         (None, False))
        self.assertEqual(by_source["manual"]["measurement"]["axis_lengths_mm"][0], original["size_mm"][0] - 1)

    def test_a_manual_edit_cannot_be_saved_as_an_ai_result_and_conflicts_are_reported(self):
        mock = self.app(BOTH, dental_ai_mode="mock")
        original = self.post("dental-measurement/analyze", {"mode": "ai"}, mock)["cards"][0]["finding"]
        relabelled = {**self.manual()[0]["finding"], "source": "ai_prediction",
                      "model_version": original["model_version"], "detector_score": original["detector_score"]}
        self.assertEqual(self.save(mock, findings=[relabelled], status=422)["detail"]["code"], "invalid_source")
        first = self.save(mock, findings=[original])
        stale = self.save(mock, findings=[], operation_id="2" * 32, status=409)["detail"]
        self.assertEqual((stale["code"], stale["current_version"]), ("stale_version", first["version_token"]))

    def test_another_user_cannot_read_or_overwrite_the_review(self):
        findings = [c["finding"] for c in self.manual()]
        first = self.save(findings=findings, reason="확정")
        other = {"Authorization": "Bearer other"}
        load = self.client.post("/api/v1/plugins/findings/load", headers=other, json=self.ids)
        self.assertIn(load.status_code, (403, 404))
        body = {**self.ids, "source_snapshot_id": first["source_snapshot_id"] if "source_snapshot_id" in first
                else self.post("source")["source_snapshot_id"], "findings": [], "arch": None, "reason": "덮어쓰기",
                "expected_version": first["version_token"], "operation_id": "9" * 32}
        overwrite = self.client.post("/api/v1/plugins/findings/save", headers=other, json=body)
        self.assertIn(overwrite.status_code, (403, 404))
        kept = self.post("findings/load")
        self.assertEqual((kept["findings"], kept["revision"], kept["reason"]), (findings, 1, "확정"))


if __name__ == "__main__":
    unittest.main()
