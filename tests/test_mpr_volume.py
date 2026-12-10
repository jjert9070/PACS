"""#49 B-D08: volume checks, MPR, oblique slices and 3D data on synthetic series with known markers."""

from io import BytesIO
import math
import random
import unittest

import numpy as np
from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from dicom_input import DicomInvalidValueError, DicomUnsupportedError, read_dicom
from mpr_volume import (
    build_volume,
    maximum_intensity_projection,
    oblique_slice,
    orthogonal_slice,
    surface_points,
)
import tests.test_dicom_input as samples

AXIAL = (1, 0, 0, 0, 1, 0)            # rows along +x, columns along +y -> normal +z
SAGITTAL = (0, 1, 0, 0, 0, -1)        # rows along +y, columns along -z -> normal -x
BACKGROUND, HIGH, MID = 1024, 2024, 1524    # stored values; Rescale -1024 -> 0, 1000, 500 HU


def series(count=6, rows=20, columns=30, spacing=(0.5, 0.8), orientation=AXIAL, origin=(-10.0, -20.0, 10.0),
           step=2.5, markers=None, shuffle=True, change=None):
    """Synthetic CT series. markers: {(k, i, j): stored value}. Returns (DicomImports, markers)."""
    markers = {(2, 5, 7): HIGH, (4, 15, 20): MID} if markers is None else markers
    row_dir, col_dir = np.array(orientation[:3], float), np.array(orientation[3:], float)
    normal = np.cross(row_dir, col_dir)
    base = dcmread(BytesIO(samples.sample("ct_phantom.dcm")))
    imports = []
    for k in range(count):
        ds = base.copy()
        pixels = np.full((rows, columns), BACKGROUND, np.uint16)
        for (mk, mi, mj), value in markers.items():
            if mk == k:
                pixels[mi, mj] = value
        ds.Rows, ds.Columns, ds.PixelData = rows, columns, pixels.tobytes()
        ds.PixelSpacing = list(spacing)
        ds.ImageOrientationPatient = list(orientation)
        ds.ImagePositionPatient = list(np.array(origin) + k * step * normal)
        ds.SliceThickness = step
        ds.FrameOfReferenceUID = "2.25.4242"
        ds.SOPInstanceUID = f"2.25.{900 + k}"
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.InstanceNumber = k + 1
        if change:
            change(ds, k)
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        imports.append(read_dicom(f"s{k}.dcm", stream.getvalue()))
    if shuffle:
        random.Random(7).shuffle(imports)
    return imports, markers


def patient_mm(volume, k, i, j):
    return (volume.affine() @ np.array([k, i, j, 1.0]))[:3]


def lps_bounds(volume):
    shape = volume.voxels.shape
    corners = [patient_mm(volume, a, b, c) for a in (0, shape[0] - 1) for b in (0, shape[1] - 1) for c in (0, shape[2] - 1)]
    corners = np.array(corners)
    return corners.min(axis=0), corners.max(axis=0)


def expected_display(volume, point, plane, spacing_xyz):
    """Row and column where a patient point must appear, computed independently of mpr_volume."""
    low, high = lps_bounds(volume)
    sx, sy, sz = spacing_xyz
    x, y, z = point
    if plane == "axial":
        return round((y - low[1]) / sy), round((x - low[0]) / sx)
    if plane == "coronal":
        return round((high[2] - z) / sz), round((x - low[0]) / sx)
    return round((high[2] - z) / sz), round((y - low[1]) / sy)


class VolumeTests(unittest.TestCase):
    def test_slices_are_sorted_and_spacing_is_in_mm(self):
        slices, _ = series()
        volume = build_volume(slices)
        self.assertEqual(volume.voxels.shape, (6, 20, 30))
        self.assertEqual(volume.spacing_mm, (2.5, 0.5, 0.8))
        self.assertEqual(volume.normal, (0.0, 0.0, 1.0))
        z = [patient_mm(volume, k, 0, 0)[2] for k in range(6)]
        self.assertEqual(z, [10 + 2.5 * k for k in range(6)])
        self.assertEqual(volume.voxels[2, 5, 7], 1000.0)
        self.assertEqual(volume.voxels[4, 15, 20], 500.0)
        self.assertFalse(volume.voxels.flags.writeable)

    def test_marker_positions_and_distance_in_patient_mm(self):
        volume = build_volume(series()[0])
        first, second = patient_mm(volume, 2, 5, 7), patient_mm(volume, 4, 15, 20)
        # Columns (j) step 0.8 mm along +x, rows (i) step 0.5 mm along +y, slices 2.5 mm along +z.
        np.testing.assert_allclose(first, [-10 + 7 * 0.8, -20 + 5 * 0.5, 10 + 2 * 2.5])
        expected = math.sqrt((13 * 0.8) ** 2 + (10 * 0.5) ** 2 + (2 * 2.5) ** 2)
        self.assertAlmostEqual(float(np.linalg.norm(second - first)), expected, places=9)

    def test_descending_positions_are_sorted_too(self):
        slices, _ = series(origin=(-10.0, -20.0, 30.0), step=-2.5)
        volume = build_volume(slices)
        z = [patient_mm(volume, k, 0, 0)[2] for k in range(6)]
        self.assertEqual(z, sorted(z))
        ordered = sorted(slices, key=lambda item: item.plane_geometry["image_position_patient"][2])
        self.assertEqual(volume.source_frames, tuple((item.sop_uid, 0) for item in ordered))


class RejectionTests(unittest.TestCase):
    def assertRejected(self, slices, error=DicomInvalidValueError):
        with self.assertRaises(error):
            build_volume(slices)

    def test_missing_duplicate_and_uneven_slices(self):
        slices, _ = series(shuffle=False)
        self.assertRejected(slices[:2] + slices[3:])                     # one slice missing
        with self.assertRaisesRegex(DicomInvalidValueError, "중복"):      # duplicated position, named as such
            build_volume(slices + [slices[3]])
        with self.assertRaisesRegex(DicomInvalidValueError, "일정하지"):  # a gap is reported as uneven, not filled
            build_volume(slices[:2] + slices[3:])
        uneven, _ = series(shuffle=False, change=lambda ds, k: setattr(
            ds, "ImagePositionPatient", [-10, -20, 10 + 2.5 * k + (0.4 if k == 3 else 0)]))
        self.assertRejected(uneven)

    def test_mixed_series_orientation_size_spacing_and_frame_of_reference(self):
        slices, _ = series(shuffle=False)
        for change in (lambda ds, k: setattr(ds, "SeriesInstanceUID", "2.25.77") if k == 1 else None,
                       lambda ds, k: setattr(ds, "ImageOrientationPatient", [1, 0, 0, 0, 0.995, 0.0998]) if k == 1 else None,
                       lambda ds, k: setattr(ds, "PixelSpacing", [0.5, 0.9]) if k == 1 else None,
                       lambda ds, k: setattr(ds, "FrameOfReferenceUID", "2.25.1") if k == 1 else None,
                       lambda ds, k: setattr(ds, "ImagePositionPatient", [-10 + (1 if k == 2 else 0), -20, 10 + 2.5 * k])):
            with self.subTest(change=change):
                self.assertRejected(series(shuffle=False, change=change)[0])

    def test_missing_geometry_bad_orientation_color_and_count(self):
        for keyword in ("ImagePositionPatient", "ImageOrientationPatient", "PixelSpacing", "FrameOfReferenceUID"):
            with self.subTest(keyword=keyword):
                self.assertRejected(series(change=lambda ds, k, kw=keyword: delattr(ds, kw))[0])
        self.assertRejected(series(orientation=(1, 0, 0, 0.5, 0.5, 0))[0])        # not orthonormal
        self.assertRejected(series()[0][:1])
        color = read_dicom("rgb.dcm", samples.sample("unsupported_rgb.dcm"))
        self.assertRejected([color, color], DicomUnsupportedError)
        with self.assertRaises(TypeError):
            build_volume([object(), object()])


class OrthogonalTests(unittest.TestCase):
    def check_markers(self, orientation, origin):
        slices, markers = series(orientation=orientation, origin=origin)
        volume = build_volume(slices)
        spacing = {}
        for plane in ("axial", "coronal", "sagittal"):
            mip = maximum_intensity_projection(volume, plane)
            for (k, i, j), value in markers.items():
                point = patient_mm(volume, k, i, j)
                # The display spacing tells which patient axis each image axis follows.
                low, _ = lps_bounds(volume)
                row, column = expected_display(volume, point, plane, self.lps_spacing(volume))
                with self.subTest(orientation=orientation, plane=plane, marker=(k, i, j)):
                    self.assertEqual(mip["pixels"][row, column], value - 1024)
            spacing[plane] = (mip["row_spacing_mm"], mip["column_spacing_mm"])
        return volume, spacing

    @staticmethod
    def lps_spacing(volume):
        steps = {}
        for axis, (direction, step) in enumerate(zip((volume.normal, volume.column_direction, volume.row_direction),
                                                     volume.spacing_mm)):
            steps[int(np.argmax(np.abs(direction)))] = step
        return steps[0], steps[1], steps[2]

    def test_axial_acquisition_has_no_flip_or_axis_swap(self):
        volume, spacing = self.check_markers(AXIAL, (-10.0, -20.0, 10.0))
        self.assertEqual(spacing, {"axial": (0.5, 0.8), "coronal": (2.5, 0.8), "sagittal": (2.5, 0.5)})
        axial = orthogonal_slice(volume, "axial", 2)
        self.assertEqual(axial["pixels"][5, 7], 1000.0)
        coronal = orthogonal_slice(volume, "coronal", 5)
        self.assertEqual(coronal["pixels"][6 - 1 - 2, 7], 1000.0)         # superior at the top
        sagittal = orthogonal_slice(volume, "sagittal", 7)
        self.assertEqual(sagittal["pixels"][3, 5], 1000.0)

    def test_sagittal_acquisition_maps_to_the_same_patient_views(self):
        _, spacing = self.check_markers(SAGITTAL, (40.0, -20.0, 30.0))
        # Rows (0.5 mm) follow -z, columns (0.8 mm) follow +y, slices (2.5 mm) follow -x.
        self.assertEqual(spacing, {"axial": (0.8, 2.5), "coronal": (0.5, 2.5), "sagittal": (0.5, 0.8)})

    def test_index_limits_plane_names_and_oblique_volumes(self):
        volume = build_volume(series()[0])
        for plane, index in (("axial", 6), ("coronal", -1), ("sagittal", 30), ("axial", True), ("axial", 1.0)):
            with self.subTest(plane=plane, index=index), self.assertRaises(DicomInvalidValueError):
                orthogonal_slice(volume, plane, index)
        with self.assertRaises(DicomInvalidValueError):
            orthogonal_slice(volume, "transverse", 0)
        tilted = (1, 0, 0, 0, math.cos(0.3), math.sin(0.3))
        with self.assertRaises(DicomUnsupportedError):
            orthogonal_slice(build_volume(series(orientation=tilted)[0]), "axial", 0)


class ObliqueTests(unittest.TestCase):
    def setUp(self):
        # Isotropic grid so an axis-aligned oblique plane lands exactly on voxel centres.
        self.volume = build_volume(series(spacing=(1.0, 1.0), step=1.0)[0])

    def test_axis_aligned_oblique_equals_the_orthogonal_slice(self):
        centre = patient_mm(self.volume, 2, 9.5, 14.5)
        axial = oblique_slice(self.volume, centre, normal=(0, 0, 1), up=(0, -1, 0), size=(20, 30), step_mm=1.0)
        np.testing.assert_allclose(axial["pixels"], orthogonal_slice(self.volume, "axial", 2)["pixels"], atol=1e-9)
        self.assertTrue(axial["inside"].all())
        self.assertEqual(axial["derivation"]["interpolation"], "trilinear")
        coronal_centre = patient_mm(self.volume, 2.5, 5, 14.5)
        coronal = oblique_slice(self.volume, coronal_centre, normal=(0, 1, 0), up=(0, 0, 1), size=(6, 30), step_mm=1.0)
        np.testing.assert_allclose(coronal["pixels"], orthogonal_slice(self.volume, "coronal", 5)["pixels"], atol=1e-9)

    def test_moving_the_centre_and_rotating_the_plane(self):
        marker = patient_mm(self.volume, 2, 5, 7)
        for angle in (0.0, 0.4, 1.1):
            normal = (0.0, -math.sin(angle), math.cos(angle))     # rotate about x
            up = (0.0, -math.cos(angle), -math.sin(angle))
            plane = oblique_slice(self.volume, marker, normal, up, size=(5, 5), step_mm=1.0)
            with self.subTest(angle=angle):
                self.assertAlmostEqual(plane["pixels"][2, 2], 1000.0)       # the plane passes through the marker
        shifted = oblique_slice(self.volume, marker + np.array([0, 0, 1.0]), (0, 0, 1), (0, -1, 0), (5, 5), 1.0)
        self.assertAlmostEqual(shifted["pixels"][2, 2], 0.0)               # one slice above: background

    def test_trilinear_midpoint_and_outside_samples(self):
        between = patient_mm(self.volume, 2, 5, 7.5)
        plane = oblique_slice(self.volume, between, (0, 0, 1), (0, -1, 0), (1, 1), 1.0)
        self.assertAlmostEqual(plane["pixels"][0, 0], 500.0)                # halfway between 1000 and 0
        far = oblique_slice(self.volume, (500.0, 500.0, 500.0), (0, 0, 1), (0, -1, 0), (3, 3), 1.0)
        self.assertFalse(far["inside"].any())
        self.assertTrue(np.isnan(far["pixels"]).all())

    def test_invalid_plane_arguments(self):
        centre = patient_mm(self.volume, 2, 5, 7)
        for args in (((0, 0, 0), (0, -1, 0), (3, 3), 1.0), ((0, 0, 1), (0, 0, 2), (3, 3), 1.0),
                     ((0, 0, 1), (0, -1, 0), (0, 3), 1.0), ((0, 0, 1), (0, -1, 0), (3, 3), 0),
                     ((0, 0, 1), (0, -1, 0), (3, 3), float("nan")), ((0, 0), (0, -1, 0), (3, 3), 1.0)):
            with self.subTest(args=args), self.assertRaises(DicomInvalidValueError):
                oblique_slice(self.volume, centre, *args)


class SurfaceTests(unittest.TestCase):
    def test_surface_points_are_the_markers_in_mm(self):
        volume = build_volume(series()[0])
        surface = surface_points(volume, 400.0)
        expected = sorted(map(tuple, [patient_mm(volume, 2, 5, 7), patient_mm(volume, 4, 15, 20)]))
        self.assertEqual(surface["count"], 2)
        np.testing.assert_allclose(sorted(map(tuple, surface["points_mm"])), expected)
        high_only = surface_points(volume, 800.0)
        np.testing.assert_allclose(high_only["points_mm"], [patient_mm(volume, 2, 5, 7)])

    def test_solid_block_keeps_only_its_shell_and_limits_are_enforced(self):
        block = {(k, i, j): HIGH for k in range(1, 5) for i in range(4, 9) for j in range(6, 12)}
        volume = build_volume(series(markers=block)[0])
        surface = surface_points(volume, 400.0)
        self.assertEqual(surface["count"], 4 * 5 * 6 - 2 * 3 * 4)          # all minus the interior
        with self.assertRaises(DicomUnsupportedError):
            surface_points(volume, 400.0, max_points=10)
        with self.assertRaises(DicomInvalidValueError):
            surface_points(volume, float("nan"))

    def test_inputs_are_not_modified(self):
        slices, _ = series()
        before = [s.stored_pixels.copy() for s in slices]
        volume = build_volume(slices)
        orthogonal_slice(volume, "axial", 0)["pixels"][:] = -1
        for item, pixels in zip(slices, before):
            np.testing.assert_array_equal(item.stored_pixels, pixels)
        self.assertEqual(volume.voxels[0, 0, 0], 0.0)


if __name__ == "__main__":
    unittest.main()
