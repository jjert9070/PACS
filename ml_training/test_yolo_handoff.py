"""Independent geometry and trust-boundary checks for the YOLO research handoff."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from ml_training.yolo_rows import centre_rows

HAS_TORCH = importlib.util.find_spec("torch") is not None


class HandoffTests(unittest.TestCase):
    def test_yolo_edges_convert_to_centre_index_coordinates(self):
        rows = centre_rows([[0, 0, 20, 10, 0.8]], 2, 20, 10)
        np.testing.assert_allclose(rows, [[2, -0.5, -0.5, 9.5, 19.5, 0.8]])
        self.assertEqual(centre_rows([], 0, 20, 10), [])

    def test_invalid_geometry_is_rejected(self):
        for boxes, k in (
            ([[0, 0, 21, 10, 0.8]], 0),
            ([[-1, 0, 10, 10, 0.8]], 0),
            ([[0, 0, 10, 10, float("nan")]], 0),
            ([], 1.5),
        ):
            with self.assertRaises(ValueError):
                centre_rows(boxes, k, 20, 10)

    @unittest.skipUnless(HAS_TORCH, "optional torch environment unavailable")
    def test_untrusted_checkpoint_is_rejected_before_loading(self):
        from ml_training.yolo_package import export

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            weights = root / "unknown.pt"
            weights.write_bytes(b"not a trusted checkpoint")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                export(weights, "0" * 64, root / "out")
            self.assertFalse((root / "out").exists())

    @unittest.skipUnless(HAS_TORCH, "optional torch environment unavailable")
    def test_unknown_package_schema_is_rejected(self):
        from ml_training.yolo_package import load

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "run.json").write_text(json.dumps({"schema": "unknown"}))
            with self.assertRaisesRegex(ValueError, "schema"):
                load(root)


if __name__ == "__main__":
    unittest.main()
