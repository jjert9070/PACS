"""Synthetic properties for the existing PACS Volume affine contract.

Run explicitly via the property-test workflow; no private DICOM is needed.
"""
import unittest

import numpy as np
from hypothesis import given, settings, strategies as st

from mpr_volume import Volume


class VolumeAffineProperties(unittest.TestCase):
    @settings(max_examples=100, deadline=None, derandomize=True)
    @given(
        spacing=st.tuples(*(st.floats(min_value=0.05, max_value=5,
                                      allow_nan=False, allow_infinity=False)
                            for _ in range(3))),
        origin=st.tuples(*(st.floats(min_value=-500, max_value=500,
                                     allow_nan=False, allow_infinity=False)
                           for _ in range(3))),
        k=st.integers(0, 2), i=st.integers(0, 3), j=st.integers(0, 4),
        angle=st.floats(min_value=-3.14, max_value=3.14,
                        allow_nan=False, allow_infinity=False),
    )
    def test_index_world_roundtrip(self, spacing, origin, k, i, j, angle):
        c, s = float(np.cos(angle)), float(np.sin(angle))
        row = (c, s, 0.0)
        column = (-s, c, 0.0)
        voxels = np.zeros((3, 4, 5), dtype=np.float64)
        voxels.setflags(write=False)
        volume = Volume(voxels, spacing, origin, row, column,
                        (0.0, 0.0, 1.0), ("a", "b", "c"), "1.2.3", "1.2.4")
        index = np.array([k, i, j, 1.0])
        affine = volume.affine()
        expected = (np.asarray(origin) + k * spacing[0] * np.array([0, 0, 1])
                    + i * spacing[1] * np.asarray(column)
                    + j * spacing[2] * np.asarray(row))
        world = affine @ index
        np.testing.assert_allclose(world[:3], expected, atol=1e-9, rtol=0)
        np.testing.assert_allclose(np.linalg.solve(affine, world), index,
                                   atol=1e-9, rtol=0)
        np.testing.assert_allclose(np.linalg.norm(affine[:3, :3], axis=0),
                                   spacing, atol=1e-9, rtol=0)


if __name__ == "__main__":
    unittest.main()
