"""#49 B-2: JPEG Baseline, JPEG-LS and color DICOM (B-D03, B-T01). Synthetic data only."""

from hashlib import sha256
from io import BytesIO
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS

import numpy as np
from PIL import Image
from pydicom import dcmread
from pydicom.encaps import encapsulate
from pydicom.filewriter import dcmwrite
from pydicom.pixels import convert_color_space
from pydicom.uid import (
    ExplicitVRLittleEndian,
    JPEG2000,
    JPEG2000Lossless,
    JPEGBaseline8Bit,
    JPEGLSLossless,
    JPEGLSNearLossless,
    RLELossless,
)

import dicom_input
from dicom_input import (
    DicomCorruptError,
    DicomInvalidValueError,
    DicomUnsupportedError,
    load_dicom_source,
    read_dicom,
    read_dicom_frame,
)
from dicom_window import apply_dicom_window
from measurement_tools import calibration_from_metadata
from roi import compare_roi
import tests.test_dicom_input as samples
from tests.test_dicom_multiframe import multiframe


def write(ds) -> bytes:
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue()


def gradient_rgb(rows=48, columns=64) -> np.ndarray:
    y, x = np.mgrid[0:rows, 0:columns]
    return np.stack([x * 255 // (columns - 1), y * 255 // (rows - 1), (x + y) * 255 // (rows + columns - 2)],
                    axis=-1).astype(np.uint8)


def color_dataset(rgb: np.ndarray):
    ds = dcmread(BytesIO(samples.sample("unsupported_rgb.dcm")))
    ds.Rows, ds.Columns = rgb.shape[:2]
    ds.PlanarConfiguration = 0
    ds.PixelData = rgb.tobytes()
    return ds


def jpeg_baseline_color(rgb: np.ndarray) -> tuple[bytes, bytes]:
    """Color JPEG Baseline stored as YBR_FULL_422 (Pillow 4:2:2). Returns (dicom, jpeg)."""
    stream = BytesIO()
    Image.fromarray(rgb, "RGB").save(stream, "JPEG", quality=95, subsampling=1)
    jpeg = stream.getvalue()
    ds = color_dataset(rgb)
    ds.PhotometricInterpretation = "YBR_FULL_422"
    ds.PixelData = encapsulate([jpeg])
    ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
    ds.LossyImageCompression = "01"
    return write(ds), jpeg


def jpeg_baseline_gray() -> tuple[bytes, bytes]:
    """8-bit MONOCHROME1 CR sample as JPEG Baseline. Returns (dicom, jpeg)."""
    ds = dcmread(BytesIO(samples.sample("cr_monochrome1.dcm")))
    stream = BytesIO()
    Image.fromarray(ds.pixel_array.astype(np.uint8), "L").save(stream, "JPEG", quality=95)
    jpeg = stream.getvalue()
    ds.PixelData = encapsulate([jpeg])
    ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
    return write(ds), jpeg


def compressed(name, syntax, **options):
    ds = dcmread(BytesIO(samples.sample(name)))
    expected = ds.pixel_array.copy()
    ds.compress(syntax, encoding_plugin="pyjpegls", generate_instance_uid=False, **options)
    return write(ds), expected


class JpegBaselineTests(unittest.TestCase):
    def test_gray_baseline_decodes_like_the_jpeg_itself(self):
        data, jpeg = jpeg_baseline_gray()
        imported = read_dicom("cr.dcm", data)
        np.testing.assert_array_equal(imported.stored_pixels, np.asarray(Image.open(BytesIO(jpeg))))
        self.assertIn(imported.display.method, ("dicom_window", "min_max"))   # grayscale VOI path, not color
        self.assertTrue(imported.display.inverted)          # MONOCHROME1 rule still applies
        self.assertEqual(imported.provenance()["compression"]["lossy"], True)
        self.assertIs(imported.original_bytes, data)
        self.assertEqual(imported.source_id, sha256(data).hexdigest())

    def test_color_baseline_converts_ybr_to_rgb(self):
        rgb = gradient_rgb()
        data, jpeg = jpeg_baseline_color(rgb)
        imported = read_dicom("color.dcm", data)
        shown = np.asarray(imported.display_image)
        reference = np.asarray(Image.open(BytesIO(jpeg)).convert("RGB")).astype(int)
        self.assertEqual(shown.shape, rgb.shape)
        self.assertLessEqual(int(np.abs(shown.astype(int) - reference).max()), 2)
        self.assertLessEqual(int(np.abs(shown.astype(int) - rgb.astype(int)).mean()), 3)   # lossy but close
        self.assertEqual(imported.display.method, "color_direct")
        record = imported.provenance()["compression"]
        self.assertEqual((record["lossy"], record["lossy_transfer_syntax"], record["lossy_image_compression"]),
                         (True, True, "01"))

    def test_baseline_must_be_8_bit_and_match_its_header(self):
        data, _ = jpeg_baseline_gray()
        for field, value in (("Rows", 64), ("Columns", 64)):
            with self.subTest(field=field), patch("dicom_input.pixel_array") as decode:
                changed = samples.rewrite(data, lambda ds: setattr(ds, field, value))
                with self.assertRaises(DicomInvalidValueError):
                    read_dicom("cr.dcm", changed)
                decode.assert_not_called()
        with self.assertRaises(DicomUnsupportedError) as caught:
            read_dicom("jpeg16.dcm", samples.sample("unsupported_jpeg_baseline.dcm"))
        self.assertIn("1.2.840.10008.1.2.4.50", str(caught.exception))

    def test_broken_jpeg_payload_is_corrupt(self):
        data, jpeg = jpeg_baseline_gray()
        for payload in (b"\xff\xd8\xff\xd9", jpeg[:40], b"not a jpeg at all"):
            with self.subTest(size=len(payload)), self.assertRaises(DicomCorruptError):
                read_dicom("cr.dcm", samples.rewrite(data, lambda ds: setattr(ds, "PixelData", encapsulate([payload]))))


class JpegLsTests(unittest.TestCase):
    def test_lossless_16_bit_pixels_are_identical(self):
        for name in ("ct_phantom.dcm", "mr_phantom.dcm", "cr_monochrome1.dcm"):
            with self.subTest(name=name):
                data, expected = compressed(name, JPEGLSLossless)
                imported = read_dicom(name, data)
                np.testing.assert_array_equal(imported.stored_pixels, expected)
                native = read_dicom(name, samples.sample(name))
                self.assertEqual(imported.display_image.tobytes(), native.display_image.tobytes())
                self.assertEqual(imported.provenance()["compression"]["lossy"], False)

    def test_near_lossless_stays_within_the_error_bound_and_is_marked_lossy(self):
        data, expected = compressed("ct_phantom.dcm", JPEGLSNearLossless, jls_error=2)
        imported = read_dicom("ct.dcm", data)
        difference = np.abs(imported.stored_pixels.astype(int) - expected.astype(int))
        self.assertLessEqual(int(difference.max()), 2)
        self.assertTrue(imported.provenance()["compression"]["lossy"])

    def test_multiframe_jpeg_ls_reads_the_requested_frame(self):
        data, stack = multiframe(syntax=None)
        ds = dcmread(BytesIO(data))
        ds.compress(JPEGLSLossless, encoding_plugin="pyjpegls", generate_instance_uid=False)
        encoded = write(ds)
        for index in (0, len(stack) - 1):
            with self.subTest(index=index):
                np.testing.assert_array_equal(read_dicom_frame("m.dcm", encoded, index).stored_pixels, stack[index])

    def test_header_mismatch_and_missing_decoder(self):
        data, _ = compressed("ct_phantom.dcm", JPEGLSLossless)
        with patch("dicom_input.pixel_array") as decode, self.assertRaises(DicomInvalidValueError):
            read_dicom("ct.dcm", samples.rewrite(data, lambda ds: setattr(ds, "Columns", 128)))
        decode.assert_not_called()
        with patch("dicom_input.get_decoder", return_value=NS(available_plugins=())), \
                self.assertRaises(DicomUnsupportedError):
            read_dicom("ct.dcm", data)

    def test_color_jpeg_ls_lossless(self):
        rgb = gradient_rgb()
        ds = color_dataset(rgb)
        ds.compress(JPEGLSLossless, encoding_plugin="pyjpegls", generate_instance_uid=False)
        imported = read_dicom("color.dcm", write(ds))
        np.testing.assert_array_equal(np.asarray(imported.display_image), rgb)


class NativeColorTests(unittest.TestCase):
    def test_rgb_sample_is_supported_and_shown_as_stored(self):
        data = samples.sample("unsupported_rgb.dcm")
        imported = read_dicom("rgb.dcm", data)
        np.testing.assert_array_equal(np.asarray(imported.display_image), imported.stored_pixels)
        self.assertEqual(imported.stored_pixels.shape, (imported.rows, imported.columns, 3))
        self.assertNotIn("compression", imported.provenance())
        self.assertEqual(load_dicom_source("rgb.dcm", data).image.mode, "RGB")

    def test_planar_configuration_one_and_ybr_full(self):
        rgb = gradient_rgb()
        planar = color_dataset(rgb)
        planar.PlanarConfiguration = 1
        planar.PixelData = np.moveaxis(rgb, -1, 0).tobytes()
        np.testing.assert_array_equal(np.asarray(read_dicom("p.dcm", write(planar)).display_image), rgb)
        ybr = color_dataset(rgb)
        ybr.PhotometricInterpretation = "YBR_FULL"
        ybr.PixelData = np.asarray(convert_color_space(rgb, "RGB", "YBR_FULL"), dtype=np.uint8).tobytes()
        shown = np.asarray(read_dicom("y.dcm", write(ybr)).display_image).astype(int)
        self.assertLessEqual(int(np.abs(shown - rgb.astype(int)).max()), 2)

    def test_unsupported_color_layouts_are_rejected(self):
        base = samples.sample("unsupported_rgb.dcm")
        cases = (
            (lambda ds: (setattr(ds, "BitsAllocated", 16), setattr(ds, "BitsStored", 16), setattr(ds, "HighBit", 15)),
             DicomUnsupportedError),
            (lambda ds: setattr(ds, "PhotometricInterpretation", "YBR_FULL_422"), DicomUnsupportedError),
            (lambda ds: setattr(ds, "RescaleSlope", 2), DicomUnsupportedError),
            (lambda ds: setattr(ds, "PlanarConfiguration", 2), DicomInvalidValueError),
            (lambda ds: setattr(ds, "SamplesPerPixel", 4), DicomUnsupportedError),
            (lambda ds: setattr(ds, "PhotometricInterpretation", "PALETTE COLOR"), DicomUnsupportedError),
        )
        for change, error in cases:
            with self.subTest(error=error.__name__), self.assertRaises(error):
                read_dicom("c.dcm", samples.rewrite(base, change))

    def test_color_in_viewer_roi_window_and_measurement_contracts(self):
        imported = read_dicom("rgb.dcm", samples.sample("unsupported_rgb.dcm"))
        stats = compare_roi(imported.display_image, None, (0, 0, 8, 8))
        self.assertEqual(stats["original"]["pixel_count"], 64)
        with self.assertRaises(DicomUnsupportedError):
            apply_dicom_window(imported, 128, 256)
        ref = {"schema": "pacs_source_ref_v1", "owner_uid": "u", "project_id": "p", "patient_issuer": "i",
               "patient_id": "x", "study_id": "2.25.1", "series_id": "2.25.2", "object_id": "2.25.3",
               "source_id": imported.source_id, "file_format": "DICOM", "frame_index": 0,
               "width": imported.columns, "height": imported.rows,
               "coordinate_space": "exif_transposed_original_pixels_v1"}
        self.assertEqual(calibration_from_metadata(ref, imported.pixel_geometry)["status"], "unsupported")


class CompressionRecordTests(unittest.TestCase):
    def test_every_syntax_records_whether_it_may_be_lossy(self):
        ct = dcmread(BytesIO(samples.sample("ct_phantom.dcm")))
        expectations = {JPEG2000Lossless: False, JPEG2000: True, RLELossless: False, JPEGLSLossless: False,
                        JPEGLSNearLossless: True}
        for syntax, lossy in expectations.items():
            with self.subTest(syntax=str(syntax)):
                ds = dcmread(BytesIO(samples.sample("ct_phantom.dcm")))
                plugin = {RLELossless: "pydicom", JPEG2000Lossless: "pylibjpeg", JPEG2000: "pylibjpeg"}.get(syntax, "pyjpegls")
                options = {"j2k_cr": [8]} if syntax == JPEG2000 else {"jls_error": 2} if syntax == JPEGLSNearLossless else {}
                ds.compress(syntax, encoding_plugin=plugin, generate_instance_uid=False, **options)
                record = read_dicom("ct.dcm", write(ds)).provenance()["compression"]
                self.assertEqual((record["lossy"], record["lossy_transfer_syntax"]), (lossy, lossy))
                self.assertEqual(record["transfer_syntax"], dicom_input.SUPPORTED_TRANSFER_SYNTAXES[str(syntax)])
        self.assertEqual(str(ct.file_meta.TransferSyntaxUID), str(ExplicitVRLittleEndian))
        self.assertNotIn("compression", read_dicom("ct.dcm", samples.sample("ct_phantom.dcm")).provenance())

    def test_lossy_image_compression_tag_marks_an_uncompressed_file(self):
        tagged = samples.rewrite(samples.sample("ct_phantom.dcm"), lambda ds: setattr(ds, "LossyImageCompression", "01"))
        record = read_dicom("ct.dcm", tagged).provenance()["compression"]
        self.assertEqual((record["lossy"], record["lossy_transfer_syntax"], record["lossy_image_compression"]),
                         (True, False, "01"))


if __name__ == "__main__":
    unittest.main()
