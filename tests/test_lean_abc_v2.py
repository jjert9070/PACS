"""Exhaustive ABC v2 Lean correspondence tests for view_coordinates, comparison_state, and study_filters."""

from copy import deepcopy
from itertools import product
import unittest

import comparison_state as cstate
import study_filters as sfilters
import view_coordinates as vcoords
from viewer import ViewTransform, load_image, sample_image_bytes


class LeanABCv2IntegrationTests(unittest.TestCase):
    def test_same_patient_matches_lean_scope_equivalence(self):
        base = {
            "owner_uid": "u1",
            "project_id": "p1",
            "patient_issuer": "iss1",
            "patient_id": "pat1",
            "study_id": "s1",
        }
        # Different study_id of same patient is allowed
        same = dict(base, study_id="s2")
        self.assertTrue(cstate.same_patient(base, base))
        self.assertTrue(cstate.same_patient(base, same))
        self.assertTrue(cstate.same_patient(same, base))
        # Differing in any of the 4 scope keys is rejected
        for field in ("owner_uid", "project_id", "patient_issuer", "patient_id"):
            with self.subTest(field=field):
                other = dict(base, **{field: "other"})
                self.assertFalse(cstate.same_patient(base, other))
                self.assertFalse(cstate.same_patient(other, base))

    def test_study_filter_matches_lean_model_exhaustively(self):
        summaries = [
            ("missing", None),
            ("failed", {"error": "permission_denied", "acquired_on": "2026-11-01", "modalities": ["CT"]}),
            ("unknown_date_ct", {"error": None, "acquired_on": "", "modalities": ["CT"]}),
            ("in_range_ct", {"error": None, "acquired_on": "2026-11-10", "modalities": ["CT"]}),
            ("out_of_range_ct", {"error": None, "acquired_on": "2026-10-01", "modalities": ["CT"]}),
            ("in_range_mr", {"error": None, "acquired_on": "2026-11-10", "modalities": ["MR"]}),
        ]
        filters = [
            ("", "", "", True),
            ("2026-11-01", "2026-11-30", "", True),
            ("2026-11-01", "2026-11-30", "", False),
            ("", "", "CT", True),
            ("2026-11-01", "2026-11-30", "CT", False),
        ]
        for (label, summary), (start, end, mod, inc_unk) in product(summaries, filters):
            with self.subTest(summary=label, start=start, end=end, mod=mod, inc_unk=inc_unk):
                active = bool(start or end or mod or not inc_unk)
                actual = sfilters.matches(summary, start, end, mod, inc_unk)
                if not active:
                    expected = True
                elif label in ("missing", "failed"):
                    expected = False
                else:
                    has_date = bool(summary["acquired_on"])
                    date_ok = (
                        (not start or summary["acquired_on"] >= start)
                        and (not end or summary["acquired_on"] <= end)
                    ) if has_date else inc_unk
                    mod_ok = (not mod) or (mod in summary["modalities"])
                    expected = date_ok and mod_ok
                self.assertEqual(actual, expected)

    def test_view_coordinates_inverse_matches_lean_all_16_orientations(self):
        crop_left, crop_top, w, h = 5, 7, 6, 4
        box = (crop_left, crop_top, crop_left + w, crop_top + h)
        for turns, flip_h, flip_v in product(range(4), (False, True), (False, True)):
            tf = ViewTransform(box, turns, flip_h, flip_v)
            rw, rh = vcoords.transformed_size(tf)
            rect = (10.0, 20.0, float(rw * 4), float(rh * 4))
            for lx, ly in product(range(w), range(h)):
                # Mirror Lean forwardPixel
                if turns == 1:
                    u0, v0 = h - 1 - ly, lx
                elif turns == 2:
                    u0, v0 = w - 1 - lx, h - 1 - ly
                elif turns == 3:
                    u0, v0 = ly, w - 1 - lx
                else:
                    u0, v0 = lx, ly
                u = (rw - 1 - u0) if flip_h else u0
                v = (rh - 1 - v0) if flip_v else v0
                px = rect[0] + (u + 0.5) * 4.0
                py = rect[1] + (v + 0.5) * 4.0
                got = vcoords.original_pixel((px, py), rect, tf)
                self.assertEqual(got, (crop_left + lx, crop_top + ly))

    def test_accept_save_monotonic_and_pending_guard_matches_lean(self):
        source = load_image("sample.png", sample_image_bytes())
        ctx = {
            "issuer": "iss", "patient_id": "pat", "study_id": "s1",
            "series_id": "ser1", "object_id": "obj1",
            "source_id": source.source_id, "frame_index": 0,
        }
        ref = {
            "schema": "pacs_source_ref_v1", "owner_uid": "u1", "project_id": "p1",
            "patient_issuer": "iss", "patient_id": "pat", "study_id": "s1",
            "series_id": "ser1", "object_id": "obj1", "source_id": source.source_id,
            "file_format": source.file_format, "frame_index": 0,
            "width": source.image.width, "height": source.image.height,
            "coordinate_space": "exif_transposed_original_pixels_v1",
        }
        for status in ("saved", "reused", "conflict", "rejected", "failed"):
            for cur_rev, inc_rev in ((2, 1), (2, 2), (2, 3)):
                with self.subTest(status=status, cur_rev=cur_rev, inc_rev=inc_rev):
                    pane = cstate.new_pane(source, ref, ctx)
                    pane["saved_revision"] = cur_rev
                    pane["expected_version"] = "tok-cur"
                    req = cstate.freeze_request(pane)
                    snap = dict(
                        deepcopy(req["draft"]),
                        revision=inc_rev,
                        version_token="tok-new",
                    )
                    res = {
                        "status": status,
                        "operation_id": req["operation_id"],
                        "snapshot": snap if status in ("saved", "reused") else None,
                    }
                    cstate.accept_save(pane, res, req)
                    if status in ("saved", "reused"):
                        self.assertIsNone(pane["pending"])
                        self.assertGreaterEqual(pane["saved_revision"], cur_rev)
                        if inc_rev >= cur_rev:
                            self.assertEqual(pane["saved_revision"], inc_rev)
                            self.assertEqual(pane["expected_version"], "tok-new")
                        else:
                            self.assertEqual(pane["saved_revision"], cur_rev)
                            self.assertEqual(pane["expected_version"], "tok-cur")
                    else:
                        self.assertIsNotNone(pane["pending"])
                        self.assertEqual(pane["saved_revision"], cur_rev)
                        self.assertEqual(pane["expected_version"], "tok-cur")


if __name__ == "__main__":
    unittest.main()
