"""#81/#82: archive reader, reduction, patient split with duplicates, working copy and prediction files (synthetic)."""

from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np
from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from dicom_input import read_dicom
from ml_training.archive import Archive, label_files
from ml_training.dental_data import slice_labels
from ml_training.predictions import findings_from_rows, reduce_volume, to_u8, write_predictions
from ml_training.prepare import load_case
from ml_training.split import build
from ml_training.working_copy import SAMPLE, working_copy
from mpr_volume import build_volume
from plugins.contracts import ContractError, OrientedBox, volume_snapshot_id
from plugins.dental_measurement.detector import DetectorUnavailable, PrecomputedDetector
from tests import dental_fixtures as fx

SHAPE, SPACING = (8, 12, 10), (0.5, 0.4, 0.3)


def dicom(k, series="2.25.7", vendor_tags=True, position=None, value=None):
    ds = dcmread(SAMPLE)
    for name in ("PatientID", "IssuerOfPatientID"):
        if name in ds:
            delattr(ds, name)
    ds.SeriesInstanceUID, ds.SOPInstanceUID = series, f"{series}.{k + 1}"
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    ds.Rows, ds.Columns = SHAPE[1:]
    ds.PixelSpacing, ds.ImageOrientationPatient = [SPACING[1], SPACING[2]], [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [1, 2, 3 + k * SPACING[0]] if position is None else position
    grid = np.arange(SHAPE[1] * SHAPE[2], dtype=np.uint16).reshape(SHAPE[1:]) + 1000 * k
    ds.PixelData = (grid if value is None else np.full(SHAPE[1:], value, np.uint16)).tobytes()
    ds.RescaleSlope, ds.RescaleIntercept = 2, -10
    if not vendor_tags:
        del ds.RescaleSlope, ds.RescaleIntercept
        if "FrameOfReferenceUID" in ds:
            del ds.FrameOfReferenceUID
    else:
        ds.FrameOfReferenceUID = "2.25.8"
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue()


class DatasetCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def pack(self, cases):
        path = self.root / "data.zip.part"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for (vendor, case), files in cases.items():
                for n, raw in enumerate(files):
                    z.writestr(f"Dataset/annotated/image/{vendor}/{case}/{n}.dcm", raw)
            z.writestr("Dataset/padding.bin", b"0" * 5000, zipfile.ZIP_STORED)
        rows = [[i.filename, i.header_offset, i.compress_size, i.file_size, i.compress_type, i.CRC]
                for i in zipfile.ZipFile(path).infolist()]
        listing = self.root / "listing.json"
        listing.write_text(json.dumps(rows), encoding="utf-8")
        return path, listing

    def labels(self, counts):
        folder = self.root / "labels"
        folder.mkdir()
        for case, count in counts.items():
            for n in range(count):
                (folder / f"{case}__{case}_R0{n + 1}.mrk.json").write_text("{}", encoding="utf-8")
        return folder


class ArchiveTests(DatasetCase):
    def test_members_match_and_damage_or_missing_tail_is_found(self):
        raw = [dicom(k) for k in range(3)]
        path, listing = self.pack({("Kavo", "K01"): raw, ("Meyer", "M01"): raw})
        archive = Archive(path, listing)
        self.assertEqual((archive.cases, archive.vendor["M01"]), (["K01", "M01"], "Meyer"))
        self.assertEqual([b for _, b in archive.members("K01")], raw)
        data = bytearray(path.read_bytes())
        offset = json.loads(listing.read_text(encoding="utf-8"))[0][1]
        data[offset + 200] ^= 0xFF
        path.write_bytes(data)
        with self.assertRaises(Exception):
            list(Archive(path, listing).members("K01"))
        path.write_bytes(bytes(data[:len(data) // 3]))
        partial = Archive(path, listing)
        self.assertEqual((partial.all_cases, "M01" in partial.cases), (["K01", "M01"], False))

    def test_unexpected_label_names_are_refused(self):
        folder = self.labels({"K01": 2})
        self.assertEqual([r for r, _ in label_files(folder)["K01"]], ["R01", "R02"])
        (folder / "other.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            label_files(folder)


class SplitBuildTests(DatasetCase):
    def test_identical_images_are_one_person_and_the_better_labelled_copy_is_used(self):
        cases = {("Meyer", f"M{n:02d}"): [dicom(0, f"2.25.{n + 10}")] for n in range(1, 21)}
        cases["Meyer", "M20"] = cases["Meyer", "M03"]
        _, listing = self.pack(cases)
        result = build(listing, self.labels({f"M{n:02d}": 2 if n == 20 else 1 for n in range(1, 21)}))
        self.assertEqual(result["identical_image_groups"], [["M03", "M20"]])
        a, b = result["cases"]["M03"], result["cases"]["M20"]
        self.assertEqual((a["person"], a["split"], a["used"], b["used"]), (b["person"], b["split"], False, True))
        self.assertEqual(sum(result["persons"].values()), 19)
        self.assertEqual(sum(result["expert_boxes"].values()), 20)


class PrepareTests(DatasetCase):
    def load(self, files, vendor="Kavo", case="K01", factor=2):
        return load_case(Archive(*self.pack({(vendor, case): files})), case, factor)

    def test_reduction_keeps_lps_and_averages_rescaled_values(self):
        item = self.load([dicom(k) for k in (3, 1, 0, 2, 5, 4, 7, 6)])
        self.assertEqual((item.full_shape, item.volume.voxels.shape, item.notes), (SHAPE, (4, 6, 5), ()))
        np.testing.assert_allclose(item.volume.affine()[:3] @ [0, 0, 0, 1], (1.15, 2.2, 3.25))
        np.testing.assert_allclose(item.volume.affine() @ [1, 2, 3, 1], item.full_affine @ [2.5, 4.5, 6.5, 1])
        block = [1000 * k + 10 * i + j for k in (2, 3) for i in (4, 5) for j in (6, 7)]
        self.assertAlmostEqual(item.volume.voxels[1, 2, 3], 2 * np.mean(block) - 10)

    def test_missing_vendor_tags_are_noted_not_hidden(self):
        item = self.load([dicom(k, vendor_tags=False) for k in range(8)])
        self.assertEqual(item.notes, ("no_frame_of_reference_uid", "no_rescale_values"))
        self.assertTrue(item.volume.frame_of_reference_uid.startswith("2.25."))
        self.assertLessEqual(len(item.volume.frame_of_reference_uid), 64)

    def test_mixed_or_irregular_series_are_rejected(self):
        good = [dicom(k) for k in range(8)]
        for bad in (good[:7] + [dicom(7, "2.25.99")], good[:7] + [dicom(7, position=[1, 2, 9])],
                    good[:7] + [dicom(7, position=[1.5, 2, 6.5])], good[:1]):
            with self.assertRaises(ValueError):
                self.load(bad)

    def test_working_copy_opens_in_core_with_new_identity_and_the_same_place(self):
        item = self.load([dicom(k) for k in range(8)])
        files = working_copy(item, "WC-K01")
        volume = build_volume([read_dicom("x.dcm", raw) for raw in files])
        np.testing.assert_allclose(volume.affine(), item.volume.affine(), atol=1e-6)
        np.testing.assert_array_equal(volume.voxels, np.rint(item.volume.voxels))
        self.assertNotEqual(volume.series_uid, item.volume.series_uid)
        self.assertNotEqual(volume.frame_of_reference_uid, item.volume.frame_of_reference_uid)
        ds = dcmread(BytesIO(files[0]))
        self.assertEqual((ds.ImageType[0], str(ds.PatientID)), ("DERIVED", "WC-K01"))
        self.assertEqual(files, working_copy(item, "WC-K01"))


class PredictionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.volume = fx.volume((60, 80, 100))
        self.box = OrientedBox((2.0, 1.0, -1.0), (6.0, 4.0, 5.0), fx.IDENTITY)

    def rows(self, score=0.8):
        small = reduce_volume(self.volume, 2)
        return [[k, *rect, score] for k, rect in slice_labels(self.box, small).items()]

    def test_reduced_volume_covers_the_same_space(self):
        small = reduce_volume(self.volume, 2)
        np.testing.assert_allclose(small.affine() @ [3, 4, 5, 1], self.volume.affine() @ [6.5, 8.5, 10.5, 1])
        self.assertEqual(small.voxels.shape, (30, 40, 50))
        self.assertIs(reduce_volume(self.volume, 1), self.volume)

    def test_detections_become_findings_of_the_opened_originals_and_reach_the_adapter(self):
        found = findings_from_rows(self.rows() + [[50 // 2, 1, 1, 3, 3, 0.01]], self.volume, 2, "m1", 0.3)
        self.assertEqual(len(found), 1)
        np.testing.assert_allclose(found[0].center_mm, self.box.center_mm, atol=0.6)
        np.testing.assert_allclose(found[0].size_mm, self.box.size_mm, atol=1.01)
        path = write_predictions(self.folder, self.volume, found, "m1")
        self.assertEqual(path.stem, volume_snapshot_id(self.volume)[7:])
        read = PrecomputedDetector(self.folder).detect(self.volume)
        self.assertEqual(read, found)
        with self.assertRaises(DetectorUnavailable):
            PrecomputedDetector(self.folder).detect(fx.volume((50, 80, 100)))

    def test_no_detection_is_an_empty_prediction_not_a_missing_one(self):
        write_predictions(self.folder, self.volume, findings_from_rows([], self.volume, 2, "m1", 0.3), "m1")
        self.assertEqual(PrecomputedDetector(self.folder).detect(self.volume), [])

    def test_mock_version_or_foreign_findings_are_not_written(self):
        found = findings_from_rows(self.rows(), self.volume, 2, "m1", 0.3)
        for volume, version in ((self.volume, "mock-v1"), (self.volume, "m2"), (fx.volume((50, 80, 100)), "m1")):
            with self.assertRaises(ContractError):
                write_predictions(self.folder, volume, found, version)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_failed_write_keeps_the_old_file(self):
        found = findings_from_rows(self.rows(), self.volume, 2, "m1", 0.3)
        path = write_predictions(self.folder, self.volume, found, "m1")
        before = path.read_bytes()
        with patch("pathlib.Path.replace", side_effect=OSError), self.assertRaises(OSError):
            write_predictions(self.folder, self.volume, [], "m1")
        self.assertEqual(path.read_bytes(), before)

    def test_intensity_scaling_ignores_units(self):
        data = np.random.default_rng(0).normal(0, 1, (20, 20, 20))
        np.testing.assert_allclose(to_u8(data).astype(int), to_u8(data * 37 + 900).astype(int), atol=1)


if __name__ == "__main__":
    unittest.main()
