"""Reduced, newly identified DICOM copy of a dataset case, for local PACS checks only (#81/#82).

The dataset originals cannot be registered (no PatientID, sometimes no FrameOfReferenceUID, too many voxels).
Only geometry and averaged pixels are taken over; every identifier is new and the copy is marked DERIVED.
Positions stay in the original LPS frame, so the expert ROI still fits. Never put the output in Git or on a server.
"""

import hashlib
from io import BytesIO
from pathlib import Path

import numpy as np
from pydicom import dcmread
from pydicom.filewriter import dcmwrite

from ml_training.prepare import Case

SAMPLE = Path(__file__).resolve().parents[1] / "samples/dicom/ct_phantom.dcm"


def new_uid(*parts: object) -> str:
    return "2.25." + str(int(hashlib.sha256("|".join(map(str, ("working-copy-v1", *parts))).encode()).hexdigest()[:30], 16))


def working_copy(case: Case, alias: str) -> list[bytes]:
    volume = case.volume
    pixels = np.rint(volume.voxels)
    if pixels.min() < -32768 or pixels.max() > 32767:
        raise ValueError("pixel range")
    files = []
    for k in range(pixels.shape[0]):
        ds = dcmread(SAMPLE)
        ds.PatientID, ds.PatientName, ds.IssuerOfPatientID = alias, alias, "SCIENCEDB-WORKING-COPY"
        ds.StudyInstanceUID, ds.SeriesInstanceUID = new_uid(alias, "study"), new_uid(alias, "series")
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = new_uid(alias, "sop", k)
        ds.FrameOfReferenceUID, ds.InstanceNumber = new_uid(alias, "frame"), k + 1
        ds.ImageType = ["DERIVED", "SECONDARY", "AXIAL"]
        ds.DerivationDescription = f"Block average x{case.factor} of ScienceDB 10.57760/sciencedb.26465 (CC BY 4.0)"
        ds.Rows, ds.Columns = pixels.shape[1:]
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 1
        ds.RescaleSlope, ds.RescaleIntercept = 1, 0
        ds.PixelSpacing = [f"{v:.8g}" for v in volume.spacing_mm[1:]]
        ds.SliceThickness = f"{volume.spacing_mm[0]:.8g}"
        ds.ImageOrientationPatient = [f"{v:.8g}" for v in (*volume.row_direction, *volume.column_direction)]
        ds.ImagePositionPatient = [f"{v:.9g}" for v in volume.affine()[:3] @ [k, 0, 0, 1]]
        low, high = np.percentile(pixels[::2, ::2, ::2], (1, 99.9))
        ds.WindowCenter, ds.WindowWidth = round((low + high) / 2), max(1, round(high - low))
        ds.PixelData = pixels[k].astype("<i2").tobytes()
        stream = BytesIO()
        dcmwrite(stream, ds, enforce_file_format=True)
        files.append(stream.getvalue())
    return files
