from dataclasses import dataclass, field
import json
import logging
import time
from typing import Literal, overload
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


_logger = logging.getLogger("uvicorn.error")


class FirebaseRequestError(Exception):
    """status is the upstream HTTP code; reason is Google's error status or "network"."""

    def __init__(self, status: int | None = None, reason: str | None = None):
        super().__init__("Firebase 요청을 완료하지 못했습니다.")
        self.status = status
        self.reason = reason


def _google_error_status(error: HTTPError) -> str | None:
    try:
        body = json.loads(error.read(4096) or b"{}")
    except (OSError, ValueError):
        return None
    detail = body.get("error") if isinstance(body, dict) else None
    if isinstance(detail, list) and detail:
        detail = detail[0]
    if not isinstance(detail, dict):
        return None
    status = detail.get("status") or detail.get("message")
    return status[:64] if isinstance(status, str) else None


def _endpoint(request: Request) -> str:
    # Query strings may carry the API key, so only host and path are logged.
    return f"{request.host}{request.selector.split('?', 1)[0]}"


@dataclass(frozen=True)
class Session:
    uid: str
    email: str
    id_token: str = field(repr=False)
    expires_at: float

    def is_expired(self) -> bool:
        return time.monotonic() >= self.expires_at


@overload
def request_json(request: Request, *, array_response: Literal[False] = False) -> dict: ...


@overload
def request_json(request: Request, *, array_response: Literal[True]) -> list: ...


@overload
def request_json(request: Request, *, array_response: bool) -> dict | list: ...


def request_json(request: Request, *, array_response: bool = False) -> dict | list:
    if request.type not in {"http", "https"}:
        raise FirebaseRequestError()
    try:
        with urlopen(request, timeout=10) as response:
            data = json.load(response)
    except HTTPError as error:
        reason = _google_error_status(error)
        error.close()
        _logger.warning(
            "Firebase %s %s failed: HTTP %s %s",
            request.get_method(), _endpoint(request), error.code, reason or "-",
        )
        raise FirebaseRequestError(error.code, reason) from None
    except (URLError, OSError) as error:
        _logger.warning(
            "Firebase %s %s failed: %s",
            request.get_method(), _endpoint(request), type(error).__name__,
        )
        raise FirebaseRequestError(reason="network") from None
    except ValueError:
        raise FirebaseRequestError() from None

    if not isinstance(data, list if array_response else dict):
        raise FirebaseRequestError()
    return data


def sign_in(api_key: str, email: str, password: str) -> Session:
    query = urlencode({"key": api_key})
    endpoint = (
        "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?"
        + query
    )
    payload = json.dumps(
        {"email": email, "password": password, "returnSecureToken": True}
    ).encode("utf-8")
    started_at = time.monotonic()
    data = request_json(
        Request(endpoint, data=payload, headers={"Content-Type": "application/json"})
    )
    try:
        uid = data["localId"]
        account_email = data["email"]
        token = data["idToken"]
        lifetime = int(data["expiresIn"])
    except (KeyError, TypeError, ValueError):
        raise FirebaseRequestError() from None

    if lifetime <= 0 or not all(
        isinstance(value, str) and value for value in (uid, account_email, token)
    ):
        raise FirebaseRequestError()
    return Session(uid, account_email, token, started_at + lifetime)


def check_firestore(project_id: str, session: Session) -> None:
    if session.is_expired():
        raise FirebaseRequestError(401)
    project = quote(project_id, safe="")
    uid = quote(session.uid, safe="")
    endpoint = (
        f"https://firestore.googleapis.com/v1/projects/{project}"
        f"/databases/(default)/documents/starter_checks/{uid}"
    )
    request_json(
        Request(endpoint, headers={"Authorization": f"Bearer {session.id_token}"})
    )
