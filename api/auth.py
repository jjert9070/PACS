"""Firebase Bearer token verification for FastAPI routes.

Never trusts a client-supplied UID header. Always verifies the Bearer ID token
through Firebase Identity Toolkit accounts:lookup (or an injected test verifier)
to construct a trusted firebase_client.Session.
"""

from __future__ import annotations

import json
import time
from urllib.parse import urlencode
from urllib.request import Request

from src.pacs.infra.firebase_client import FirebaseRequestError, Session, request_json


def verify_firebase_id_token(api_key: str, id_token: str) -> Session:
    """Verify a Firebase ID token via Identity Toolkit accounts:lookup."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise FirebaseRequestError(500)
    if not isinstance(id_token, str) or not id_token.strip():
        raise FirebaseRequestError(401)
    query = urlencode({"key": api_key.strip()})
    endpoint = f"https://identitytoolkit.googleapis.com/v1/accounts:lookup?{query}"
    payload = json.dumps({"idToken": id_token.strip()}).encode("utf-8")
    started = time.monotonic()
    try:
        data = request_json(
            Request(endpoint, data=payload, headers={"Content-Type": "application/json"})
        )
    except FirebaseRequestError as error:
        if error.status == 400:
            raise FirebaseRequestError(401) from None
        raise
    users = data.get("users") if isinstance(data, dict) else None
    if not isinstance(users, list) or not users or not isinstance(users[0], dict):
        raise FirebaseRequestError(401)
    user = users[0]
    uid = user.get("localId")
    email = user.get("email", "")
    if not isinstance(uid, str) or not uid or not isinstance(email, str):
        raise FirebaseRequestError(401)
    # Token lifetime is re-checked by Firebase on every downstream Firestore call;
    # keep a short local session window (5 minutes) for this request.
    return Session(uid=uid, email=email, id_token=id_token.strip(), expires_at=started + 300.0)
