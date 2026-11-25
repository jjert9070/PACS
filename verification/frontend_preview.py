"""Local-only UI fixture: real B/C/FastAPI with synthetic DICOM and fake auth/Firestore.

Run from the repository root. Never import this in a production entry point.
Credentials: owner@example.com / pacs-local-only. Binds 127.0.0.1 only.
"""
from io import BytesIO
from pathlib import Path
import sys
import time
from unittest.mock import patch
from urllib.parse import urlparse, unquote, parse_qs
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_fastapi_backend import FastApiBackendTests
from test_mpr_volume import series, AXIAL
from test_dicom_multiframe import multiframe
from dicom_input import read_dicom_frame
from firebase_client import Session, FirebaseRequestError
from pydicom import dcmread
from pydicom.filewriter import dcmwrite
import numpy as np


def main():
    import uvicorn
    fixture = FastApiBackendTests()
    fixture.setUp()
    fixture.app.title = "LOCAL SYNTHETIC QA ONLY — not Firebase/JCloud"

    def list_request(request, **_kwargs):
        url = urlparse(request.full_url)
        path = unquote(url.path.removeprefix('/v1/'))
        docs = fixture.store._load()
        if request.data:
            sq = json.loads(request.data)["structuredQuery"]
            collection = path.removesuffix(':runQuery') + '/' + sq['from'][0]['collectionId']
            rows = [d for name, d in sorted(docs.items()) if name.rsplit('/', 1)[0] == collection]
            field_filter = sq.get('where', {}).get('fieldFilter')
            if field_filter:
                rows = [d for d in rows if d['fields'].get(field_filter['field']['fieldPath']) == field_filter['value']]
            after = sq.get('startAt', {}).get('values', [{}])[0].get('referenceValue', '')
            return [{'document': d} for d in rows if d['name'] > after][:sq.get('limit', 51)]
        values = parse_qs(url.query)
        offset = int(values.get('pageToken', ['0'])[0] or 0)
        rows = [d for name, d in sorted(docs.items()) if name.rsplit('/', 1)[0] == path]
        data = {'documents': rows[offset:offset+50]}
        if len(rows) > offset+50:
            data['nextPageToken'] = str(offset+50)
        return data

    def login(_key, email, password):
        if email != "owner@example.com" or password != "pacs-local-only":
            raise FirebaseRequestError(401)
        return Session("owner", email, "valid-owner-token", time.monotonic() + 3600)

    def upload(raw, name):
        imported = read_dicom_frame(name, raw, 0)
        for path, body in (("/patients", {"issuer": imported.patient_issuer, "patient_id": imported.patient_id}),
                           ("/studies", {"issuer": imported.patient_issuer, "patient_id": imported.patient_id, "study_id": imported.study_uid})):
            response = fixture.client.post("/api/v1" + path, headers=fixture.auth, json=body)
            assert response.status_code == 201, response.text
        response = fixture.client.post(f"/api/v1/studies/{imported.study_uid}/series/{imported.series_uid}/instances", headers=fixture.auth,
                                      data={"issuer": imported.patient_issuer, "patient_id": imported.patient_id, "allow_multiframe": "true"},
                                      files={"file": (name, raw, "application/dicom")})
        assert response.status_code == 200 and response.json()["completed"], response.text

    def phantom(ds, k):
        y, x = np.mgrid[:128, :160]
        radius = ((x-80)/60)**2 + ((y-64)/48)**2
        pixels = np.full((128, 160), 24, np.uint16)
        pixels[radius < 1] = 1070
        pixels[(radius > .8) & (radius < 1)] = 1850
        pixels[((x-55)**2+(y-55)**2)<(14+int(5*np.sin(k/6)))**2] = 750
        pixels[((x-100)**2+(y-55)**2)<16**2] = 750
        pixels[((x-80)**2+(y-95)**2)<10**2] = 2200
        ds.PixelData = pixels.tobytes()
        ds.PatientName = "SYNTHETIC^QA"
        ds.StudyDescription = "LOCAL QA CT - 55 slices"
        ds.StudyDate = "20261124"

    for item in series(count=55, rows=128, columns=160, orientation=AXIAL, markers={}, change=phantom)[0]:
        upload(item.original_bytes, item.file_name)

    raw, _ = multiframe(frames=4)
    ds = dcmread(BytesIO(raw))
    # An explicit second study for strict same-patient comparison.
    base = dcmread(BytesIO(series(count=2, markers={})[0][0].original_bytes))
    ds.PatientID, ds.IssuerOfPatientID = base.PatientID, base.IssuerOfPatientID
    ds.StudyInstanceUID, ds.SeriesInstanceUID = "2.25.8881", "2.25.8882"
    ds.PatientName = "SYNTHETIC^QA"
    ds.StudyDescription = "LOCAL QA multiframe comparison"
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    upload(stream.getvalue(), "synthetic-multiframe.dcm")
    # A study with no series, to verify the empty state separately from failures.
    fixture.client.post("/api/v1/studies", headers=fixture.auth, json={"study_id": "2.25.9999", "issuer": str(base.IssuerOfPatientID), "patient_id": str(base.PatientID)})
    try:
        with patch("api.main.sign_in", side_effect=login), \
             patch("patient_study_store.request_json", side_effect=list_request), \
             patch("storage_query.request_json", side_effect=list_request), \
             patch("report_store.request_json", side_effect=list_request), \
             patch("firebase_client.urlopen", side_effect=AssertionError("QA fixture cannot contact Firebase")):
            uvicorn.run(fixture.app, host="127.0.0.1", port=8781, log_level="warning")
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
