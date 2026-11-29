"""#49 B-3: window presets, manual window and auto window/level (B-D04, B-D07, B-T02). Synthetic data only."""

import json
import math
import unittest

import numpy as np

import dicom_input
from dicom_input import DicomInvalidValueError, DicomUnsupportedError, read_dicom, read_dicom_frame
from dicom_window import (
    WINDOW_PRESETS,
    apply_auto_window,
    apply_dicom_window,
    apply_window_preset,
    auto_window_values,
    modality_values,
    reset_window,
)
import tests.test_dicom_input as samples
from tests.test_dicom_multiframe import multiframe


def ct(change=None):
    data = samples.sample("ct_phantom.dcm") if change is None else samples.rewrite(samples.sample("ct_phantom.dcm"), change)
    return read_dicom("ct.dcm", data)


def gray(imported):
    rgb = np.asarray(imported.display_image)
    np.testing.assert_array_equal(rgb[..., 0], rgb[..., 1])
    np.testing.assert_array_equal(rgb[..., 0], rgb[..., 2])
    return rgb[..., 0]


def lean_unit_window(value: int, center: int) -> int:
    """verification/lean/BRules.lean: unitWindow value center = if 2*value <= 2*center - 1 then 0 else 255."""
    return 0 if 2 * value <= 2 * center - 1 else 255


def lean_accept_width(width: int) -> bool:
    """verification/lean/BRules.lean: acceptWidth width = if 1 <= width then some width else none."""
    return 1 <= width


class ManualWindowTests(unittest.TestCase):  # B-D04
    def test_same_numbers_as_the_file_window_give_the_same_pixels(self):
        imported = ct(lambda ds: (setattr(ds, "WindowCenter", 300), setattr(ds, "WindowWidth", 1200)))
        manual = apply_dicom_window(imported, 300, 1200)
        np.testing.assert_array_equal(gray(manual), gray(imported))
        self.assertEqual((manual.display.method, imported.display.method), ("manual_window", "dicom_window"))

    def test_known_edges_of_a_linear_window(self):
        imported = ct()
        values = modality_values(imported)
        center, width = float(np.median(values)), 401.0
        shown = gray(apply_dicom_window(imported, center, width)).astype(int)
        low_edge, high_edge = center - 0.5 - (width - 1) / 2, center - 0.5 + (width - 1) / 2
        self.assertTrue((shown[values <= low_edge] == 0).all())
        self.assertTrue((shown[values >= high_edge] == 255).all())
        inside = (values > low_edge) & (values < high_edge)
        expected = np.rint(((values[inside] - center) + 0.5) / (width - 1) * 255 + 127.5)
        np.testing.assert_array_equal(shown[inside], np.clip(expected, 0, 255))

    def test_invalid_center_and_width_are_rejected(self):
        imported = ct()
        for center, width in ((40, 0), (40, -10), (40, 0.5), (40, float("nan")), (40, float("inf")),
                              (float("nan"), 400), (float("-inf"), 400), (True, 400), (40, False),
                              ("40", 400), (40, None), (None, 400)):
            with self.subTest(center=center, width=width), self.assertRaises(DicomInvalidValueError):
                apply_dicom_window(imported, center, width)

    def test_inversion_follows_monochrome1_unless_given(self):
        cr = read_dicom("cr.dcm", samples.sample("cr_monochrome1.dcm"))
        center = float(np.median(modality_values(cr)))
        default, plain = apply_dicom_window(cr, center, 200), apply_dicom_window(cr, center, 200, inverted=False)
        self.assertTrue(default.display.inverted)
        np.testing.assert_array_equal(gray(default), 255 - gray(plain))
        with self.assertRaises(DicomInvalidValueError):
            apply_dicom_window(cr, center, 200, inverted="yes")


class LeanCorrespondenceTests(unittest.TestCase):  # B-T02: Python agrees with BRules.lean definitions
    def test_width_acceptance_matches_accept_width(self):
        imported = ct()
        for width in range(-3, 4):
            with self.subTest(width=width):
                if lean_accept_width(width):
                    apply_dicom_window(imported, 0, width)
                else:
                    with self.assertRaises(DicomInvalidValueError):
                        apply_dicom_window(imported, 0, width)

    def test_width_one_matches_unit_window_on_integer_values(self):
        imported = ct()
        values = modality_values(imported)
        self.assertTrue(np.array_equal(values, np.rint(values)))  # integer modality values
        for center in (int(values.min()), int(np.median(values)), int(values.max()), int(values.max()) + 1):
            with self.subTest(center=center):
                shown = gray(apply_dicom_window(imported, center, 1))
                expected = np.vectorize(lean_unit_window)(values.astype(int), center)
                np.testing.assert_array_equal(shown, expected)


class PresetTests(unittest.TestCase):  # B-D04
    def test_every_preset_equals_its_manual_window(self):
        imported = ct()
        for name, (center, width) in WINDOW_PRESETS.items():
            with self.subTest(preset=name):
                preset = apply_window_preset(imported, name)
                np.testing.assert_array_equal(gray(preset), gray(apply_dicom_window(imported, center, width)))
                record = preset.provenance()["display_mapping"]
                self.assertEqual((record["method"], record["preset"], record["center"], record["width"]),
                                 ("preset_window", name, center, width))

    def test_presets_need_ct_and_a_known_name(self):
        mr = read_dicom("mr.dcm", samples.sample("mr_phantom.dcm"))
        with self.assertRaises(DicomUnsupportedError):
            apply_window_preset(mr, "brain")
        for name in ("Lung", "", None, "liver"):
            with self.subTest(name=name), self.assertRaises(DicomInvalidValueError):
                apply_window_preset(ct(), name)

    def test_lung_and_bone_presets_order_air_and_bone(self):
        imported = ct(lambda ds: setattr(ds, "RescaleIntercept", -1024))
        values = modality_values(imported)
        lung, bone = gray(apply_window_preset(imported, "lung")), gray(apply_window_preset(imported, "bone"))
        darkest, brightest = values == values.min(), values == values.max()
        self.assertLessEqual(int(lung[darkest].max()), int(lung[brightest].min()))
        self.assertLessEqual(int(bone[darkest].max()), int(bone[brightest].min()))


class AutoWindowTests(unittest.TestCase):  # B-D07
    def test_percentile_edges_and_record(self):
        imported = ct()
        values = modality_values(imported)
        low, high = np.percentile(values, [1, 99])
        center, width = auto_window_values(imported)
        self.assertTrue(math.isclose(center, (low + high) / 2))
        self.assertTrue(math.isclose(width, max(high - low, 1.0)))
        result = apply_auto_window(imported)
        record = result.provenance()["display_mapping"]
        self.assertEqual((record["method"], record["auto_percentiles"]), ("auto_window", [1.0, 99.0]))
        self.assertEqual(gray(apply_auto_window(imported)).tobytes(), gray(result).tobytes())  # deterministic

    def test_custom_percentiles_and_constant_image(self):
        imported = ct()
        wide = auto_window_values(imported, (0, 100))
        values = modality_values(imported)
        self.assertTrue(math.isclose(wide[1], max(values.max() - values.min(), 1.0)))
        flat = ct(lambda ds: setattr(ds, "PixelData", np.full((ds.Rows, ds.Columns), 100, np.uint16).tobytes()))
        self.assertEqual(auto_window_values(flat)[1], 1.0)
        apply_auto_window(flat)

    def test_invalid_percentiles_are_rejected(self):
        for percentiles in ((50, 50), (60, 40), (-1, 99), (1, 101), (True, 99), (1,), "1,99", (float("nan"), 99)):
            with self.subTest(percentiles=percentiles), self.assertRaises(DicomInvalidValueError):
                auto_window_values(ct(), percentiles)


class IntegrityTests(unittest.TestCase):
    def test_original_record_bytes_and_pixels_are_not_changed(self):
        imported = ct()
        before = (imported.display_image.tobytes(), imported.provenance(), imported.stored_pixels.copy())
        for result in (apply_dicom_window(imported, 100, 300), apply_window_preset(imported, "lung"),
                       apply_auto_window(imported)):
            self.assertIs(result.original_bytes, imported.original_bytes)
            self.assertEqual(result.source_id, imported.source_id)
            self.assertIs(result.stored_pixels, imported.stored_pixels)
            self.assertEqual(result.display_image.size, imported.display_image.size)
            self.assertEqual(result.display_image.mode, "RGB")
        self.assertEqual(imported.display_image.tobytes(), before[0])
        self.assertEqual(imported.provenance(), before[1])
        np.testing.assert_array_equal(imported.stored_pixels, before[2])

    def test_file_window_records_keep_the_second_round_shape(self):
        mapping = ct().provenance()["display_mapping"]
        self.assertEqual(set(mapping), {"method", "center", "width", "inverted", "version"})
        manual = apply_dicom_window(ct(), 40, 400).provenance()["display_mapping"]
        self.assertEqual(set(manual), {"method", "center", "width", "inverted", "version"})
        for result in (apply_window_preset(ct(), "lung"), apply_auto_window(ct())):
            json.dumps(result.provenance(), allow_nan=False)

    def test_reset_returns_the_file_window(self):
        imported = ct()
        changed = apply_window_preset(imported, "bone")
        back = reset_window(changed)
        self.assertEqual(back.provenance(), imported.provenance())
        self.assertEqual(back.display_image.tobytes(), imported.display_image.tobytes())

    def test_windowing_a_frame_keeps_the_frame(self):
        data, _ = multiframe()
        frame = read_dicom_frame("m.dcm", data, 2)
        windowed = apply_dicom_window(frame, 300, 600)
        self.assertEqual(windowed.provenance()["frame_index"], 2)
        self.assertEqual(reset_window(windowed).frame_index, 2)

    def test_only_dicom_imports_are_accepted(self):
        with self.assertRaises(TypeError):
            apply_dicom_window({"stored_pixels": np.zeros((2, 2))}, 0, 10)
        self.assertIsNotNone(dicom_input.DisplayMapping)


if __name__ == "__main__":
    unittest.main()
