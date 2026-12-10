"""C-T03 (C33, C34, AT15): Live Firebase Security Rules and two-session conflict verifier.

Requires real Firebase credentials via environment variables. Exits cleanly with
a non-zero status and explicit reason when credentials are not configured (never
fabricates live-server evidence).
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import uuid

from firebase_client import FirebaseRequestError, sign_in_email_password
from report_store import save_report
from review_commit import review_commit
from review_commit_transport import commit_review
from roi import COORDINATE_SYSTEM


REQUIRED_ENV = (
    "FIREBASE_PROJECT_ID",
    "FIREBASE_WEB_API_KEY",
    "PACS_TEST_OWNER_EMAIL",
    "PACS_TEST_OWNER_PASSWORD",
    "PACS_TEST_OTHER_EMAIL",
    "PACS_TEST_OTHER_PASSWORD",
)


def main() -> int:
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        print("LIVE_VERIFICATION_NOT_RUN: missing environment variables:", ", ".join(missing))
        return 2

    project_id = os.environ["FIREBASE_PROJECT_ID"]
    api_key = os.environ["FIREBASE_WEB_API_KEY"]
    owner_s1 = sign_in_email_password(api_key, os.environ["PACS_TEST_OWNER_EMAIL"], os.environ["PACS_TEST_OWNER_PASSWORD"])
    owner_s2 = sign_in_email_password(api_key, os.environ["PACS_TEST_OWNER_EMAIL"], os.environ["PACS_TEST_OWNER_PASSWORD"])
    other = sign_in_email_password(api_key, os.environ["PACS_TEST_OTHER_EMAIL"], os.environ["PACS_TEST_OTHER_PASSWORD"])

    review_id = uuid.uuid4().hex
    source_ref = {
        "schema": "pacs_source_ref_v1", "owner_uid": owner_s1.uid, "project_id": project_id,
        "patient_issuer": "LIVE-CHECK", "patient_id": "SYN-LIVE-1",
        "study_id": "2.25.999001", "series_id": "2.25.999002", "object_id": "2.25.999003",
        "source_id": "a" * 64, "file_format": "PNG", "frame_index": 0,
        "width": 16, "height": 16, "coordinate_space": COORDINATE_SYSTEM,
    }
    snap_v1 = {
        "schema": "pacs_review_v1", "review_id": review_id, "source_ref": source_ref,
        "annotations": [], "roi": None, "roi_statistics": None, "processing": None, "display_mapping": None,
    }

    # 1. Owner session 1 creates rev 1
    op1 = uuid.uuid4().hex
    r1 = commit_review(project_id, owner_s1, snap_v1, None, op1, 1)
    assert r1.status == "saved" and r1.revision == 1, r1

    # 2. Other user attempting write to owner's path must be denied (403)
    denied = False
    try:
        from case_client import _request
        path = f"projects/{project_id}/databases/(default)/documents/users/{owner_s1.uid}/review_records/{review_id}"
        _request(path, other)
    except FirebaseRequestError as error:
        denied = error.status == 403
    assert denied, "Other user was not denied with 403"

    # 3. Two independent owner sessions race on rev 1 -> rev 2
    snap_s1 = dict(snap_v1, roi=[0, 0, 4, 4])
    snap_s2 = dict(snap_v1, roi=[1, 1, 5, 5])
    win = commit_review(project_id, owner_s1, snap_s1, r1.version_token, uuid.uuid4().hex, 2)
    lose = commit_review(project_id, owner_s2, snap_s2, r1.version_token, uuid.uuid4().hex, 2)
    assert win.status == "saved" and win.revision == 2, win
    assert lose.status == "conflict" and lose.code == "stale_version", lose

    print("LIVE_VERIFICATION_PASSED:", {
        "review_id": review_id,
        "owner_create": r1.status,
        "other_user_403": denied,
        "two_session_winner": win.status,
        "two_session_loser": (lose.status, lose.code),
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
