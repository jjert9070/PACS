import unittest
import numpy as np
from ml_training.evaluate import axis_mae
from ml_training.dental_data import CaseScore


class AxisReportTests(unittest.TestCase):
    def test_axis_means_use_complete_matched_reference_triples(self):
        a = CaseScore(2, 1, 0, (), (1, 2, 3, 3, 4, 5), 0)
        b = CaseScore(0, 2, 1, (), (), 0)
        np.testing.assert_allclose(axis_mae([a, b]), [2, 3, 4])
        self.assertIsNone(axis_mae([b]))

    def test_incomplete_triplets_are_rejected(self):
        with self.assertRaises(ValueError):
            axis_mae([CaseScore(1, 0, 0, (), (1, 2), 0)])


if __name__ == "__main__":
    unittest.main()
