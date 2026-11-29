"""#49 B-D06: de-identified DICOM/PNG export. Synthetic data only."""

from io import BytesIO
import json
import unittest

import numpy as np
from PIL import Image
from pydicom import dcmread
from pydicom.dataset import Dataset
from pydicom.filewriter import dcmwrite
from pydicom.uid import JPEGLSLossless

from dicom_anonymize import IDENTIFYING, anonymize_dicom, anonymized_png, derived_uid, png_chunk_types
from dicom_input import DicomCorruptError, DicomInvalidValueError, DicomUnsupportedError, read_dicom, read_dicom_frame
import tests.test_dicom_input as samples
from tests.test_dicom_multiframe import multiframe

SALT = b"test-salt-0123456789abcdef"
SECRET_VALUES = ("Hong^Gildong", "19800101", "Seoul General Hospital", "Dr^Kim", "ACC-778899",
                 "Gangnam-gu 1", "010-1234-5678", "secret private note", "Nested^Person", "OVERLAY")


def with_identifiers(data: bytes, burned=None) -> bytes:
    ds = dcmread(BytesIO(data))
    ds.PatientName = "Hong^Gildong"
    ds.PatientBirthDate = "19800101"
    ds.PatientSex = "M"
    ds.PatientAge = "045Y"
    ds.PatientAddress = "Gangnam-gu 1"
    ds.PatientTelephoneNumbers = "010-1234-5678"
    ds.OtherPatientIDs = "OTHER-1"
    ds.InstitutionName = "Seoul General Hospital"
    ds.ReferringPhysicianName = "Dr^Kim"
    ds.OperatorsName = "Dr^Kim"
    ds.AccessionNumber = "ACC-778899"
    ds.StudyID = "S-1"
    ds.StudyDate, ds.StudyTime, ds.SeriesDate = "20261119", "101500", "20261119"
    ds.StudyDescription = "Head CT for Hong"
    ds.FrameOfReferenceUID = "2.25.555"
    ds.PixelSpacing = [0.5, 0.8]
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [-64, -64, 10]
    ds.SliceThickness = 2.5
    ds.add_new((0x0009, 0x0010), "LO", "ACME")
    ds.add_new((0x0009, 0x1001), "LO", "secret private note")
    item = Dataset()
    item.PatientName = "Nested^Person"
    ds.RequestAttributesSequence = [item]
    ds.add_new((0x6000, 0x0010), "US", 8)
    ds.add_new((0x6000, 0x3000), "OW", b"OVERLAY\0")
    if burned is not None:
        ds.BurnedInAnnotation = burned
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue()


def export(data, **options):
    return anonymize_dicom(data, pseudonym=options.pop("pseudonym", "DEID-0001"), salt=options.pop("salt", SALT),
                           **options)


class IdentifierRemovalTests(unittest.TestCase):
    def setUp(self):
        self.source = with_identifiers(samples.sample("ct_phantom.dcm"), burned="NO")
        self.result = export(self.source)
        self.out = dcmread(BytesIO(self.result.data))

    def test_no_identifying_private_nested_or_overlay_data_remains(self):
        for keyword in IDENTIFYING:
            if keyword != "PatientName":
                self.assertNotIn(keyword, self.out, keyword)
        self.assertEqual((str(self.out.PatientName), self.out.PatientID), ("DEID-0001", "DEID-0001"))
        self.assertFalse([element for element in self.out if element.tag.is_private])
        self.assertFalse([element for element in self.out if element.VR == "SQ"])
        self.assertFalse([element for element in self.out if element.tag.group & 0xFF00 == 0x6000])
        raw = self.result.data
        for secret in SECRET_VALUES:
            self.assertNotIn(secret.encode(), raw, secret)
        self.assertEqual((self.out.PatientIdentityRemoved, self.out.IssuerOfPatientID), ("YES", "PACS-EDU-DEID"))

    def test_uids_are_replaced_deterministically_by_salt(self):
        original = dcmread(BytesIO(self.source))
        for keyword in ("StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID", "FrameOfReferenceUID"):
            new = str(self.out[keyword].value)
            self.assertNotEqual(new, str(original[keyword].value))
            self.assertEqual(new, derived_uid(str(original[keyword].value), SALT))
            self.assertTrue(new.startswith("2.25.") and len(new) <= 64)
            self.assertNotIn(str(original[keyword].value).encode(), self.result.data)
        self.assertEqual(self.out.file_meta.MediaStorageSOPInstanceUID, self.out.SOPInstanceUID)
        again = dcmread(BytesIO(export(self.source).data))
        other = dcmread(BytesIO(export(self.source, salt=b"another-salt-0123456789").data))
        self.assertEqual(again.SeriesInstanceUID, self.out.SeriesInstanceUID)
        self.assertNotEqual(other.SeriesInstanceUID, self.out.SeriesInstanceUID)

    def test_pixels_geometry_and_display_are_kept(self):
        original = dcmread(BytesIO(self.source))
        self.assertEqual(self.out.PixelData, original.PixelData)
        for keyword in ("PixelSpacing", "ImageOrientationPatient", "ImagePositionPatient", "SliceThickness",
                        "Rows", "Columns", "RescaleIntercept", "WindowCenter", "Modality", "SOPClassUID"):
            self.assertEqual(self.out[keyword].value, original[keyword].value, keyword)
        before, after = read_dicom("a.dcm", self.source), read_dicom("b.dcm", self.result.data)
        self.assertEqual(before.display_image.tobytes(), after.display_image.tobytes())
        self.assertEqual(after.pixel_geometry["pixel_spacing"]["values_mm"], [0.5, 0.8])

    def test_report_names_what_changed_but_no_original_value(self):
        report = self.result.report
        self.assertEqual(report["burned_in_annotation"], "NO")
        self.assertFalse(report["requires_visual_review"])
        self.assertIn("PixelSpacing", report["kept"])
        self.assertIn("StudyInstanceUID", report["replaced"])
        self.assertGreater(report["removed_count"], 15)
        text = json.dumps(report, ensure_ascii=False)
        original = dcmread(BytesIO(self.source))
        for secret in SECRET_VALUES + (str(original.StudyInstanceUID), str(original.PatientID)):
            self.assertNotIn(secret, text)

    def test_original_bytes_are_not_modified(self):
        copy = bytes(self.source)
        export(self.source)
        self.assertEqual(self.source, copy)


class BurnedInAnnotationTests(unittest.TestCase):
    def test_yes_is_refused_and_unrecorded_needs_review(self):
        with self.assertRaises(DicomUnsupportedError):
            export(with_identifiers(samples.sample("ct_phantom.dcm"), burned="YES"))
        unknown = export(with_identifiers(samples.sample("ct_phantom.dcm")))
        self.assertEqual(unknown.report["burned_in_annotation"], "not_recorded")
        self.assertTrue(unknown.report["requires_visual_review"])


class FormatTests(unittest.TestCase):
    def test_compressed_multiframe_and_color_exports(self):
        ds = dcmread(BytesIO(samples.sample("ct_phantom.dcm")))
        ds.compress(JPEGLSLossless, encoding_plugin="pyjpegls", generate_instance_uid=False)
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        frames, _ = multiframe()
        for name, data in (("jpeg-ls", stream.getvalue()), ("multiframe", frames),
                           ("rgb", samples.sample("unsupported_rgb.dcm"))):
            with self.subTest(name=name):
                out = export(with_identifiers(data))
                before, after = read_dicom_frame("a", data, 0), read_dicom_frame("b", out.data, 0)
                self.assertEqual(before.display_image.tobytes(), after.display_image.tobytes())
                self.assertEqual(before.transfer_syntax_uid, after.transfer_syntax_uid)
                self.assertEqual(before.frame_count, after.frame_count)

    def test_invalid_inputs_are_rejected(self):
        data = samples.sample("ct_phantom.dcm")
        for options in ({"pseudonym": ""}, {"pseudonym": "홍길동"}, {"pseudonym": "a b"}, {"pseudonym": "x" * 65},
                        {"salt": b"short"}, {"salt": "string-salt-0123456789"}, {"issuer": ""}):
            with self.subTest(options=options), self.assertRaises(DicomInvalidValueError):
                export(data, **options)
        with self.assertRaises(DicomCorruptError):
            export(samples.sample("truncated.dcm"))


class PngExportTests(unittest.TestCase):
    def test_png_has_only_pixel_chunks_and_the_display_pixels(self):
        imported = read_dicom("ct.dcm", with_identifiers(samples.sample("ct_phantom.dcm")))
        png = anonymized_png(imported)
        self.assertEqual(png_chunk_types(png), ["IHDR", "IDAT", "IEND"])
        self.assertEqual(Image.open(BytesIO(png)).convert("RGB").tobytes(), imported.display_image.tobytes())
        for secret in SECRET_VALUES:
            self.assertNotIn(secret.encode(), png)
        with self.assertRaises(TypeError):
            anonymized_png(np.zeros((2, 2)))


if __name__ == "__main__":
    unittest.main()
