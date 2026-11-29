"""#49 B-D09: line profile on original pixel coordinates. Synthetic data only."""

import copy
import json
import unittest

import numpy as np
from PIL import Image

from dicom_input import read_dicom, read_dicom_frame
from dicom_window import apply_window_preset
from line_profile import line_profile, line_samples
from measurement_tools import MeasurementInputError
import tests.test_dicom_input as samples
from tests.test_dicom_multiframe import multiframe


def ref_for(imported=None, *, width=None, height=None, file_format="DICOM", source_id=None, frame_index=0):
    return {
        "schema": "pacs_source_ref_v1", "owner_uid": "u", "project_id": "p", "patient_issuer": "i",
        "patient_id": "x", "study_id": "2.25.1", "series_id": "2.25.2", "object_id": "2.25.3",
        "source_id": source_id or (imported.source_id if imported else "a" * 64), "file_format": file_format,
        "frame_index": frame_index, "width": width or imported.columns, "height": height or imported.rows,
        "coordinate_space": "exif_transposed_original_pixels_v1",
    }


def line(p1, p2):
    return {"kind": "line", "points": [list(p1), list(p2)]}


class SampleTests(unittest.TestCase):
    def test_horizontal_vertical_and_diagonal_lines(self):
        self.assertEqual(line_samples(2, 5, 6, 5), [(2, 5), (3, 5), (4, 5), (5, 5), (6, 5)])
        self.assertEqual(line_samples(3, 7, 3, 4), [(3, 7), (3, 6), (3, 5), (3, 4)])
        self.assertEqual(line_samples(0, 0, 3, 3), [(0, 0), (1, 1), (2, 2), (3, 3)])

    def test_both_ends_one_step_per_pixel_and_reversal(self):
        # (0,0)-(2,1) and (0,0)-(4,1) put a sample exactly halfway between two pixels.
        for p1, p2 in (((0, 0), (7, 3)), ((10, 2), (1, 9)), ((5, 5), (5, 6)), ((0, 9), (9, 0)),
                       ((0, 0), (2, 1)), ((0, 0), (4, 1)), ((3, 0), (0, 3)), ((2, 7), (0, 0))):
            with self.subTest(p1=p1, p2=p2):
                forward = line_samples(*p1, *p2)
                self.assertEqual((forward[0], forward[-1]), (p1, p2))
                self.assertEqual(len(forward), max(abs(p2[0] - p1[0]), abs(p2[1] - p1[1])) + 1)
                steps = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(forward, forward[1:])]
                self.assertTrue(all(max(abs(sx), abs(sy)) == 1 for sx, sy in steps))
                self.assertEqual(line_samples(*p2, *p1), forward[::-1])


    def test_exhaustive_small_lines(self):
        """Every line with both ends in [-4, 4]^2: ends included, unit steps, exact reversal."""
        import itertools
        for x1, y1, x2, y2 in itertools.product(range(-4, 5), repeat=4):
            forward = line_samples(x1, y1, x2, y2)
            self.assertEqual(forward, line_samples(x2, y2, x1, y1)[::-1])
            self.assertEqual((forward[0], forward[-1]), ((x1, y1), (x2, y2)))
            self.assertEqual(len(forward), max(abs(x2 - x1), abs(y2 - y1)) + 1)


class DicomProfileTests(unittest.TestCase):
    def test_ct_profile_is_in_hu_and_matches_the_stored_pixels(self):
        imported = read_dicom("ct.dcm", samples.sample("ct_phantom.dcm"))
        ref = ref_for(imported)
        result = line_profile(ref, line((0, 128), (255, 128)), imported)
        expected = imported.stored_pixels[128, :].astype(float) - 1024
        self.assertEqual(result["values"], expected.tolist())
        self.assertEqual((result["unit"], result["value_source"]), ("HU", "dicom_modality_value"))
        self.assertEqual((result["minimum"], result["maximum"]), (expected.min(), expected.max()))
        self.assertAlmostEqual(result["mean"], expected.mean())
        self.assertEqual((result["sample_count"], result["length_px"]), (256, 255.0))
        json.dumps(result, allow_nan=False)

    def test_profile_does_not_depend_on_the_display_window(self):
        imported = read_dicom("ct.dcm", samples.sample("ct_phantom.dcm"))
        ref = ref_for(imported)
        geometry = line((10, 10), (200, 150))
        self.assertEqual(line_profile(ref, geometry, imported),
                         line_profile(ref, geometry, apply_window_preset(imported, "lung")))

    def test_mr_values_and_frame_selection(self):
        mr = read_dicom("mr.dcm", samples.sample("mr_phantom.dcm"))
        self.assertEqual(line_profile(ref_for(mr), line((0, 0), (5, 0)), mr)["unit"], "modality_value")
        data, stack = multiframe()
        frame = read_dicom_frame("m.dcm", data, 3)
        result = line_profile(ref_for(frame, frame_index=3), line((0, 100), (9, 100)), frame, frame_count=4)
        self.assertEqual(result["values"], (stack[3][100, :10].astype(float) - 1024).tolist())

    def test_color_dicom_uses_display_brightness(self):
        imported = read_dicom("rgb.dcm", samples.sample("unsupported_rgb.dcm"))
        result = line_profile(ref_for(imported), line((0, 0), (31, 31)), imported)
        brightness = np.asarray(imported.display_image.convert("L"))
        self.assertEqual(result["values"], [float(brightness[i, i]) for i in range(32)])
        self.assertEqual(result["unit"], "display_L")


class RasterProfileTests(unittest.TestCase):
    def test_png_profile_uses_pillow_l(self):
        image = Image.fromarray(np.tile(np.arange(64, dtype=np.uint8)[None, :, None] * 4, (8, 1, 3)), "RGB")
        result = line_profile(ref_for(width=64, height=8, file_format="PNG"), line((0, 4), (63, 4)), image)
        self.assertEqual(result["values"], [float(v * 4) for v in range(64)])


class RejectionTests(unittest.TestCase):
    def setUp(self):
        self.imported = read_dicom("ct.dcm", samples.sample("ct_phantom.dcm"))
        self.ref = ref_for(self.imported)

    def test_invalid_lines_and_shapes(self):
        for geometry in (line((5, 5), (5, 5)), line((0, 0), (256, 0)), line((0.0, 0), (5, 5)),
                         {"kind": "rectangle", "bounds": [0, 0, 5, 5]}):
            with self.subTest(geometry=geometry), self.assertRaises(MeasurementInputError) as caught:
                line_profile(self.ref, geometry, self.imported)
            self.assertEqual(caught.exception.code, "invalid_geometry")

    def test_other_original_size_frame_or_type(self):
        other = read_dicom("mr.dcm", samples.sample("mr_phantom.dcm"))
        for ref, data in ((self.ref, other), (dict(self.ref, frame_index=1), self.imported),
                          (dict(self.ref, file_format="PNG"), self.imported),
                          (ref_for(width=256, height=256, file_format="PNG"), Image.new("RGB", (10, 10)))):
            with self.subTest(ref=ref["file_format"]), self.assertRaises(MeasurementInputError):
                line_profile(ref, line((0, 0), (5, 5)), data)
        with self.assertRaises(TypeError):
            line_profile(self.ref, line((0, 0), (5, 5)), self.imported.stored_pixels)

    def test_inputs_are_not_modified(self):
        geometry = line((0, 0), (100, 50))
        before = (copy.deepcopy(self.ref), copy.deepcopy(geometry), self.imported.stored_pixels.copy(),
                  self.imported.display_image.tobytes())
        line_profile(self.ref, geometry, self.imported)
        self.assertEqual((self.ref, geometry), before[:2])
        np.testing.assert_array_equal(self.imported.stored_pixels, before[2])
        self.assertEqual(self.imported.display_image.tobytes(), before[3])


if __name__ == "__main__":
    unittest.main()
