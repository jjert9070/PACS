"""TEST ONLY: real A/B/C with synthetic auth + Firestore and real local files."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from unittest.mock import patch

from comparison_state import make_source_ref, new_pane
from dicom_input import read_dicom
from dicom_storage_flow import register_dicom_file
from firebase_client import Session
from patient_study_api import get_api
from review_sources import open_review_context
from tests.test_patient_study_integration import ScreenFirestore
from tests.test_review_commit_transport import FakeFirestore


class ReviewFirestore(ScreenFirestore):
    def __init__(self, root):
        super().__init__()
        self.path = Path(root) / "synthetic-firestore.json"
        self.reviews = FakeFirestore()
        if self.path.exists():
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.documents = saved["documents"]
            self.version = saved["version"]
            self.reviews.serial = saved["review_serial"]
        self.reviews.docs = self.documents

    def request(self, path, session, payload=None):
        names = [path] if payload is None else [write["update"]["name"] for write in payload["writes"]]
        versioned = any(
            collection in name
            for name in names
            for collection in ("/review_records/", "/reports/", "/viewer_overlays/")
        )
        result = self.reviews(path, session, payload) if versioned else super().request(path, session, payload)
        if payload is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(dict(documents=self.documents, version=self.version,
                                  review_serial=self.reviews.serial)), encoding="utf-8")
        return result


class ComparisonFixture:
    def __init__(self, root):
        self.root = Path(root)
        self.session = Session("owner", "synthetic-local-preview", "test-token", float("inf"))
        self.cloud = ReviewFirestore(self.root)
        self.stack = ExitStack()

    def __enter__(self):
        for module in ("patient_study_store", "series_store", "study_details_store", "study_image_store", "dicom_instance_store",
                       "review_store", "review_commit_transport", "report_store", "viewer_overlay_store"):
            self.stack.enter_context(patch(module + "._request", side_effect=self.cloud.request))
        for module in ("storage_query", "patient_study_store", "firebase_client", "review_store", "report_store"):
            self.stack.enter_context(patch(module + ".request_json", side_effect=self.cloud.http))
        self.stack.enter_context(patch("firebase_client.urlopen", side_effect=AssertionError("test external network forbidden")))
        self.stack.enter_context(patch.dict(os.environ, {"PACS_FIREBASE_API_KEY": "test", "PACS_FIREBASE_PROJECT_ID": "p",
                                                       "PACS_LOCAL_STORAGE_DIR": str(self.root)}))
        api = get_api()
        self.contexts = []
        self.refs = []
        for name in ("ct_phantom.dcm", "mr_phantom.dcm"):
            data = (Path(__file__).resolve().parents[1] / "samples/dicom" / name).read_bytes()
            imported = read_dicom(name, data)
            patient = api.identity.PatientIdentity(imported.patient_issuer, imported.patient_id)
            study = api.identity.StudyIdentity(imported.study_uid, patient)
            api.store.save_patient("p", self.session, patient)
            api.store.save_study("p", self.session, study)
            result = register_dicom_file("p", self.session, self.root, study, imported.series_uid, name, data)
            if not result.completed:
                raise AssertionError(result)
            context = dict(issuer=patient.issuer, patient_id=patient.patient_id, study_id=study.study_id,
                           series_id=imported.series_uid, object_id=imported.sop_uid, frame_index=0, frame_count=1,
                           source_id=imported.source_id, modality=imported.modality, acquired_on=imported.study_date)
            source = api.flow.open_dicom_display("p", self.session, self.root, study, imported.series_uid, imported.sop_uid).source
            self.refs.append(make_source_ref("p", self.session, source, context))
            self.contexts.append(context)
        return self

    def panes(self):
        panes = {}
        for pane_id, ref, context in zip(("left", "right"), self.refs, self.contexts):
            source, mapping, metadata = open_review_context("p", self.session, self.root, ref)
            panes[pane_id] = new_pane(source, ref, context, mapping, metadata)
        return panes

    def __exit__(self, *args):
        return self.stack.__exit__(*args)
