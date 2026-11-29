"""#49 B-1: multi-frame DICOM reading (B-D01), frame limits (B-D05) and frame-aware measurement (B-D02).

Synthetic data only. Each frame carries different values so that reading frame k is checked
against frame k, not against a copy of frame 0.
"""

from hashlib import sha256
from io import BytesIO
import math
import unittest
from unittest.mock import patch

import numpy as np
from pydicom import dcmread
from pydicom.dataset import Dataset
from pydicom.encaps import encapsulate, generate_frames
from pydicom.filewriter import dcmwrite
from pydicom.uid import EnhancedCTImageStorage, JPEG2000Lossless, RLELossless

import dicom_input
from dicom_input import (
    DicomCorruptError,
    DicomInvalidValueError,
    DicomUnsupportedError,
    read_dicom,
    read_dicom_frame,
    storage_metadata_multiframe,
)
from dicom_window import apply_window_preset, modality_values
from line_profile import line_profile
from measurement_tools import MeasurementInputError, calibration_from_metadata, measure_annotation
import tests.test_dicom_input as samples

FRAMES = 4


def multiframe(frames=FRAMES, syntax=None, spacing=None, name="ct_phantom.dcm"):
    """A multi-frame copy of a sample; frame k = base + 100 * k. Returns (bytes, expected frames)."""
    ds = dcmread(BytesIO(samples.sample(name)))
    base = ds.pixel_array.astype(np.int64)
    stack = np.stack([base + 100 * k for k in range(frames)])
    limit = (1 << int(ds.BitsStored)) - 1
    stack = np.clip(stack, 0, limit).astype(ds.pixel_array.dtype)
    ds.NumberOfFrames = frames
    ds.PixelData = stack.tobytes()
    if spacing is not None:
        ds.PixelSpacing = spacing
    if syntax is not None:
        ds.compress(syntax, encoding_plugin="pydicom" if syntax == RLELossless else "pylibjpeg",
                    generate_instance_uid=False)
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue(), stack


def ref_for(imported, frame_index):
    return {
        "schema": "pacs_source_ref_v1", "owner_uid": "user-1", "project_id": "project-1",
        "patient_issuer": imported.patient_issuer, "patient_id": imported.patient_id,
        "study_id": imported.study_uid, "series_id": imported.series_uid, "object_id": imported.sop_uid,
        "source_id": imported.source_id, "file_format": "DICOM", "frame_index": frame_index,
        "width": imported.columns, "height": imported.rows,
        "coordinate_space": "exif_transposed_original_pixels_v1",
    }


class FrameReadingTests(unittest.TestCase):  # B-D01, B-T01
    def test_enhanced_ct_uses_frame_hu_for_display_presets_and_profile(self):
        original, stack = multiframe(frames=2)

        def enhance(ds):
            ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = EnhancedCTImageStorage
            del ds.RescaleIntercept, ds.RescaleSlope, ds.WindowCenter, ds.WindowWidth
            frames = []
            for slope, intercept in ((1, -1024), (2, 0)):
                frame = Dataset()
                values = Dataset()
                values.RescaleSlope = slope
                values.RescaleIntercept = intercept
                values.RescaleType = "HU"
                frame.PixelValueTransformationSequence = [values]
                window = Dataset()
                window.WindowCenter = -400
                window.WindowWidth = 800
                frame.FrameVOILUTSequence = [window]
                frames.append(frame)
            ds.PerFrameFunctionalGroupsSequence = frames

        data = samples.rewrite(original, enhance)
        self.assertEqual(storage_metadata_multiframe(data).frame_count, 2)
        for index, (slope, intercept) in enumerate(((1, -1024), (2, 0))):
            with self.subTest(frame=index):
                imported = read_dicom_frame("enhanced.dcm", data, index)
                expected = stack[index].astype(np.float64) * slope + intercept
                self.assertEqual((imported.rescale_slope, imported.rescale_intercept), (slope, intercept))
                self.assertEqual((imported.display.center, imported.display.width), (-400, 800))
                np.testing.assert_array_equal(imported.stored_pixels, stack[index])
                np.testing.assert_array_equal(modality_values(imported), expected)
                rendered = apply_window_preset(imported, "lung")
                gray, _ = dicom_input.display_values(expected, -600, 1500, False)
                np.testing.assert_array_equal(np.asarray(rendered.display_image)[:, :, 0], gray)
                result = line_profile(ref_for(imported, index), {"kind": "line", "points": [[0, 0], [3, 0]]},
                                      imported, frame_count=2)
                self.assertEqual((result["unit"], result["values"]), ("HU", expected[0, :4].tolist()))

        def remove_transform(ds):
            del ds.PerFrameFunctionalGroupsSequence[1].PixelValueTransformationSequence

        incomplete = samples.rewrite(data, remove_transform)
        with self.assertRaisesRegex(DicomInvalidValueError, "PixelValueTransformationSequence"):
            storage_metadata_multiframe(incomplete)
        with self.assertRaisesRegex(DicomInvalidValueError, "PixelValueTransformationSequence"):
            read_dicom_frame("enhanced.dcm", incomplete, 1)

    def test_first_and_last_frames_are_the_requested_frames(self):
        data, stack = multiframe()
        first, last = read_dicom_frame("m.dcm", data, 0), read_dicom_frame("m.dcm", data, FRAMES - 1)
        np.testing.assert_array_equal(first.stored_pixels, stack[0])
        np.testing.assert_array_equal(last.stored_pixels, stack[-1])
        self.assertNotEqual(first.display_image.tobytes(), last.display_image.tobytes())
        for imported, index in ((first, 0), (last, FRAMES - 1)):
            with self.subTest(index=index):
                self.assertEqual((imported.frame_count, imported.frame_index), (FRAMES, index))
                self.assertEqual(imported.provenance()["frame_index"], index)
                self.assertEqual(imported.pixel_geometry["frame_index"], index)
                self.assertEqual(imported.display_image.size, (imported.columns, imported.rows))
                # The source is the whole file, never one frame.
                self.assertIs(imported.original_bytes, data)
                self.assertEqual(imported.source_id, sha256(data).hexdigest())
                self.assertFalse(imported.stored_pixels.flags.writeable)

    def test_every_frame_and_numpy_integer_index(self):
        data, stack = multiframe()
        for index in range(FRAMES):
            with self.subTest(index=index):
                np.testing.assert_array_equal(read_dicom_frame("m.dcm", data, np.int64(index)).stored_pixels,
                                              stack[index])

    def test_out_of_range_boolean_and_fractional_indexes_are_rejected(self):
        data, _ = multiframe()
        for index, error in ((FRAMES, DicomUnsupportedError), (-1, DicomUnsupportedError), (10 ** 6, DicomUnsupportedError),
                             (True, DicomInvalidValueError), (np.bool_(False), DicomInvalidValueError),
                             (1.0, DicomInvalidValueError), ("1", DicomInvalidValueError)):
            with self.subTest(index=index), self.assertRaises(error):
                read_dicom_frame("m.dcm", data, index)

    def test_existing_single_frame_contract_is_unchanged(self):
        single = samples.sample("ct_phantom.dcm")
        old, new = read_dicom("ct.dcm", single), read_dicom_frame("ct.dcm", single, 0)
        self.assertEqual(old.provenance(), new.provenance())
        self.assertNotIn("frame_index", old.provenance())
        self.assertNotIn("frame_index", old.pixel_geometry)
        self.assertEqual(old.pixel_geometry, new.pixel_geometry)
        self.assertEqual(old.display_image.tobytes(), new.display_image.tobytes())
        with self.assertRaises(DicomUnsupportedError):
            read_dicom_frame("ct.dcm", single, 1)
        # read_dicom and C's storage_metadata still accept single-frame objects only.
        data, _ = multiframe()
        with self.assertRaises(DicomUnsupportedError):
            read_dicom("m.dcm", data)

    def test_compressed_multiframe_decodes_the_requested_frame(self):
        for syntax in (RLELossless, JPEG2000Lossless):
            data, stack = multiframe(syntax=syntax)
            for index in (0, FRAMES - 1):
                with self.subTest(syntax=str(syntax), index=index):
                    imported = read_dicom_frame("m.dcm", data, index)
                    self.assertEqual(imported.transfer_syntax_uid, str(syntax))
                    np.testing.assert_array_equal(imported.stored_pixels, stack[index])

    def test_encapsulated_frame_count_must_match_number_of_frames(self):
        data, _ = multiframe(syntax=RLELossless)

        def drop_last(ds):
            frames = list(generate_frames(ds.PixelData, number_of_frames=FRAMES))
            ds.PixelData = encapsulate(frames[:-1])
        with self.assertRaises(DicomReadError):
            read_dicom_frame("m.dcm", samples.rewrite(data, drop_last), 0)


DicomReadError = dicom_input.DicomReadError


class FrameLimitTests(unittest.TestCase):  # B-D05
    def test_only_the_requested_frame_is_decoded(self):
        data, _ = multiframe()
        calls = []
        original = dicom_input.pixel_array

        def spy(*args, **kwargs):
            calls.append(kwargs.get("index"))
            return original(*args, **kwargs)
        with patch("dicom_input.pixel_array", side_effect=spy):
            read_dicom_frame("m.dcm", data, 2)
        self.assertEqual(calls, [2])

    def test_too_many_frames_are_rejected_before_decoding(self):
        data, _ = multiframe()
        huge = samples.rewrite(data, lambda ds: setattr(ds, "NumberOfFrames", dicom_input.MAX_FRAMES + 1))
        with patch("dicom_input.pixel_array") as decode, self.assertRaises(DicomUnsupportedError):
            read_dicom_frame("m.dcm", huge, 0)
        decode.assert_not_called()

    def test_total_pixel_budget_is_checked_before_decoding(self):
        data, _ = multiframe()
        with patch("dicom_input.MAX_TOTAL_PIXELS", 256 * 256 * (FRAMES - 1)), \
                patch("dicom_input.pixel_array") as decode, self.assertRaises(DicomUnsupportedError):
            read_dicom_frame("m.dcm", data, 0)
        decode.assert_not_called()

    def test_truncated_native_frames_and_zero_frames(self):
        data, stack = multiframe()
        short = samples.rewrite(data, lambda ds: setattr(ds, "PixelData", stack[:-1].tobytes()))
        with self.assertRaises(DicomCorruptError):
            read_dicom_frame("m.dcm", short, 0)
        zero = samples.rewrite(data, lambda ds: setattr(ds, "NumberOfFrames", 0))
        with self.assertRaises(DicomInvalidValueError):
            read_dicom_frame("m.dcm", zero, 0)


class FrameMeasurementTests(unittest.TestCase):  # B-D02
    def setUp(self):
        self.data, _ = multiframe(spacing=[0.5, 0.8])

    def test_frames_inside_the_count_are_measured(self):
        last = read_dicom_frame("m.dcm", self.data, FRAMES - 1)
        ref = ref_for(last, FRAMES - 1)
        calibration = calibration_from_metadata(ref, last.pixel_geometry)
        result = measure_annotation(ref, {"kind": "line", "points": [[10, 20], [13, 24]]}, calibration,
                                    frame_count=last.frame_count)
        self.assertEqual(result["pixel_value"], 5.0)
        # Classic CT spacing is not taken as verified for a multi-frame object: pixels only.
        self.assertEqual((calibration["status"], calibration["reason"]),
                         ("unverified", "multiframe_spacing_not_verified"))
        self.assertIsNone(result["physical_value"])

    def test_out_of_range_or_unknown_count_frames_are_unsupported(self):
        imported = read_dicom_frame("m.dcm", self.data, 0)
        geometry = {"kind": "rectangle", "bounds": [0, 0, 5, 5]}
        for index, count in ((FRAMES, FRAMES), (-1, FRAMES), (1, None), (0, 0), (0, True)):
            with self.subTest(index=index, count=count), self.assertRaises(MeasurementInputError) as caught:
                measure_annotation(ref_for(imported, index), geometry, frame_count=count)
            self.assertEqual(caught.exception.code, "unsupported_frame")
        self.assertEqual(measure_annotation(ref_for(imported, 0), geometry)["pixel_value"], 25)

    def test_metadata_of_another_frame_is_rejected(self):
        first = read_dicom_frame("m.dcm", self.data, 0)
        with self.assertRaises(MeasurementInputError) as caught:
            calibration_from_metadata(ref_for(first, 1), first.pixel_geometry)
        self.assertEqual(caught.exception.code, "source_mismatch")
        with self.assertRaises(MeasurementInputError) as caught:
            calibration_from_metadata(ref_for(first, FRAMES), first.pixel_geometry)
        self.assertEqual(caught.exception.code, "unsupported_frame")

    def test_single_frame_ct_mm_is_unchanged(self):
        def spaced(ds):
            ds.PixelSpacing = [0.5, 0.8]
        single = read_dicom("ct.dcm", samples.rewrite(samples.sample("ct_phantom.dcm"), spaced))
        ref = ref_for(single, 0)
        calibration = calibration_from_metadata(ref, single.pixel_geometry)
        self.assertEqual(calibration["status"], "verified")
        result = measure_annotation(ref, {"kind": "line", "points": [[10, 20], [13, 24]]}, calibration)
        self.assertTrue(math.isclose(result["physical_value"], 3.124099870362662, rel_tol=1e-9))


if __name__ == "__main__":
    unittest.main()
