"""Local Chrome check of an approved, de-identified CBCT review folder.

After building the frontend, pass a folder containing the complete DICOM
series and its audited roi.mrk.json. Pixels and geometry stay local. Only
the temporary copies receive the fixture's patient ID and issuer.
"""

import argparse
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from playwright.sync_api import sync_playwright
from pydicom import dcmread

from dicom_storage_flow import register_dicom_file
from patient_study_identity import PatientIdentity, StudyIdentity
from patient_study_store import save_patient, save_study
from verification.comparison_fixture import ComparisonFixture
from verification.dental.phase6_panorama_smoke import (
    CHROME, DESKTOP, DIST, PANORAMA, navigate, open_dental, open_mpr, open_study, reconstruct, serve,
)
from verification.dental.review_local_roi import dicom_geometry, roi_lps


def register_case(fixture, folder):
    files = sorted(folder.glob("*.dcm"))
    affine, _, _ = dicom_geometry(files)
    markups = json.loads((folder / "roi.mrk.json").read_text(encoding="utf-8"))["markups"]
    if len(markups) != 1:
        raise ValueError("Pass an audited folder with one ROI")
    roi, _, _ = roi_lps(markups[0])
    index = int(round(np.linalg.solve(affine, [*roi, 1])[2]))
    header = dcmread(files[0], stop_before_pixels=True)
    selected = StudyIdentity(str(header.StudyInstanceUID), PatientIdentity("LOCAL-QA", "CBCT-REVIEW"))
    series = str(header.SeriesInstanceUID)
    save_patient("p", fixture.session, selected.patient)
    save_study("p", fixture.session, selected)
    for number, path in enumerate(files, 1):
        ds = dcmread(path)
        ds.IssuerOfPatientID, ds.PatientID = selected.patient.issuer, selected.patient.patient_id
        ds.PatientName = "LOCAL^QA"
        buffer = BytesIO()
        ds.save_as(buffer, enforce_file_format=True)
        registered = register_dicom_file("p", fixture.session, fixture.root, selected, series, "cbct.dcm", buffer.getvalue())
        assert registered.completed, f"Local registration failed at slice {number}: {registered.error_code}"
        if number % 100 == 0 or number == len(files):
            print(f"Registered {number}/{len(files)}", flush=True)
    return selected.study_id, index, len(files)


def main(folder):
    with TemporaryDirectory() as root, ComparisonFixture(root) as fixture, sync_playwright() as playwright, \
            patch("dental_finding_store._request", side_effect=fixture.cloud.reviews):
        study, index, count = register_case(fixture, folder)
        browser = playwright.chromium.launch(channel=CHROME)
        with serve(DIST, fixture, (PANORAMA,)) as url:
            page = browser.new_page(viewport=DESKTOP)
            first = open_study(page, url, study)
            mpr = open_mpr(page)
            print(f"2D {first:.2f}s; MPR {mpr:.2f}s", flush=True)
            source = open_dental(page, True)
            assert source["shape"][0] == count, source["shape"]
            made = reconstruct(page, source, axial_index=index, timeout=125000, correct=True)
            error = navigate(page, made)
            print(f"CPR source grid {source['shape']}; valid fraction {made['valid_fraction']:.3f}; "
                  f"CPR → MPR {error:.3f} mm; 3D centre passed", flush=True)
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
