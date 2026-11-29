# Issue #75 stabilization evidence

This note records the storage boundaries, reopen evidence, and feature ownership
review requested before starting AI feature work. Synthetic DICOM is test data,
not clinical material.

## Recovery boundaries

| Store | What it contains | Recovery boundary and evidence |
| --- | --- | --- |
| Local PACS data directory | Content-addressed original files and local retry SQLite databases | `deploy/jcloud/backup_and_restore.sh` snapshots this directory, verifies archive SHA-256, SQLite integrity, pending-link references, and hashes of content-addressed files. `tests.test_dicom_storage_flow.RestartTests.test_pending_link_survives_restart_then_reopens_and_decodes` additionally verifies that a pending registration survives a fresh process, retries against the same source, and reopens the decoded image. |
| Firestore | Owner-scoped patient/study metadata, DICOM links, overlays, reviews, and reports | This is independent of the local archive script. Recovery requires the project's Firestore export/retention procedure; restoring local originals alone does not recreate Firestore links. Automated storage-flow tests use a JSON Firestore fake. The 2026-11-24 live synthetic QA record documents real Firebase-backed create/save/reopen checks; it is evidence of application reads and writes, not a Firestore backup-restore drill (`verification/frontend/20261124/README.md`). |
| Orthanc | DICOM archive database in the `orthanc_db` Docker named volume | This volume is outside `PACS_DATA_DIR` and is not included in the local archive script. Orthanc needs a separately operated volume/database backup and restore plan. The recorded live QA includes QIDO/WADO, C import, and display of retrieved bytes, but does not claim an Orthanc volume restore (`verification/frontend/20261124/README.md`). |

## Reopen regression evidence

Run the local deterministic checks with:

```bash
python -m unittest \
  tests.test_viewer_overlays \
  tests.test_dicom_storage_flow.RegistrationFlowTests.test_reopen_decodes_the_stored_original \
  tests.test_dicom_storage_flow.RegistrationFlowTests.test_multiframe_reopen_reuses_registration_and_preserves_frame_display \
  tests.test_dicom_storage_flow.RestartTests.test_pending_link_survives_restart_then_reopens_and_decodes
cd frontend && npm test -- --run src/features/overlays/useViewerOverlays.test.ts
```

The DICOM reopen test uses a real synthetic multi-frame DICOM decoder and local
content-addressed original, with Firestore metadata represented by the test
store. It verifies the requested frame pixels and rendered image against a
direct frame decode, patient/study/series linkage through the reopen path, the
original SHA-256, frame counts, and that registration metadata is fetched once.
The restart test uses a fresh Python process and the same synthetic original.

The overlay synchronization regression models two independent browser windows
against one versioned server: sequential edit/delete/undo snapshots, a stale
window conflict, preservation of its local draft, rejection of subsequent
stale saves, and loading the latest persisted snapshot in a fresh hook instance.
This is an automated API-boundary regression, not a live two-browser Firestore
test. Existing live browser evidence remains documented separately above.

## Feature ownership and move review

Frontend feature folders own feature UI and web-only behavior:

| Folder | Responsibility |
| --- | --- |
| `frontend/src/features/overlays/` | Overlay load/save lifecycle, version state, retry/conflict status, and overlay synchronization tests. |
| `frontend/src/features/dicom/` | Browser DICOM parsing/orientation helpers and their tests. |
| `frontend/src/features/archive/` | Archive browsing and DICOM registration UI. |
| `frontend/src/features/reports/` | Report editing, version conflict presentation, history, and report UI tests. |
| `frontend/src/features/worklist/` | Study/series worklist selection and associated UI tests. |
| `frontend/src/features/processing/` | Processing controls and presentation. |

The Python DICOM reader (`dicom_input.py`) is shared by the legacy Streamlit
viewer (`viewer.py`) and FastAPI/API services. The review storage boundary
(`review_store.py`) is used by both FastAPI and the Streamlit review UI
(`review_ui.py`). These imports are kept at their existing root paths so a
folder move cannot silently break either entry point; a future move must retain
compatibility imports and run both caller suites. `dicom_storage_flow.py` and
`dicom_instance_store.py` are API-side storage services, while
`report_store.py` is called by FastAPI and its tests; the React report UI is
already isolated in `features/reports/`. No UI behavior or public API contract
was changed just to relocate files.

The DICOM, report, and review modules should move only with their corresponding
tests and import-compatibility changes, in that order. This change completes
the ownership review and the overlay feature extraction; it does not claim that
the shared Python modules have been physically moved.

## Python test layout and AI extension boundary

The 82 root-level Python test modules now live in `tests/`; test imports,
Streamlit `AppTest` entry paths, sample paths, and direct test commands were
updated accordingly. `uv run --locked python -m unittest discover -q` passes
673 tests with one skipped. Production Python modules remain at their existing
root import paths because both the legacy Streamlit entry point and FastAPI
use shared modules; moving those modules still requires moving their tests and
verifying both callers together.

No AI implementation or model choice is introduced by this cleanup. The
planned UI and API extension boundaries are `frontend/src/features/ai/` and
`api/features/ai/`, respectively; AI results should remain separate proposals
with model/input provenance and explicit user confirmation, rather than
mutating original DICOM, annotations, or reports. See the repository layout
note in `README.md`.
