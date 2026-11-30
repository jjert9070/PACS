"""Run the real store code against a local Firestore emulator that enforces firestore.rules (#82, #89).

Start the emulator on a demo project, then: uv run --locked python -m verification.dental.firestore_rules_check [HOST:PORT]
Only the host of each request is replaced. The check refuses to run against anything that is not local.
"""

from base64 import urlsafe_b64encode
import json
import sys
import time
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen
import uuid

import firebase_client
from firebase_client import FirebaseRequestError, Session
import dental_finding_store as dental
import viewer_overlay_store as overlays

PROJECT = "demo-pacs"
results: list[tuple[str, bool, str]] = []


def session(uid):
    def part(value):
        return urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    now = int(time.time())
    token = ".".join((part({"alg": "none", "typ": "JWT"}), part({
        "sub": uid, "user_id": uid, "aud": PROJECT, "iss": f"https://securetoken.google.com/{PROJECT}",
        "iat": now, "exp": now + 3600, "firebase": {"sign_in_provider": "password"}}), ""))
    return Session(uid, uid + "@example.com", token, time.monotonic() + 3600)


def local(host):
    if host.split(":")[0] not in ("127.0.0.1", "localhost"):
        raise SystemExit("local emulator only")

    def send(request, timeout):
        parts = urlsplit(request.full_url)
        if parts.hostname != "firestore.googleapis.com" or f"/projects/{PROJECT}/" not in parts.path:
            raise AssertionError("unexpected destination")
        return urlopen(Request(urlunsplit(("http", host, parts.path, parts.query, "")), data=request.data,
                               headers=dict(request.header_items())), timeout=timeout)

    return patch.object(firebase_client, "urlopen", send)


def check(name, work, expect=None):
    """expect: None = must succeed, int = must fail with that HTTP status."""
    try:
        value = work()
        ok, note = expect is None, "allowed"
    except FirebaseRequestError as error:
        value, ok, note = None, error.status == expect, f"HTTP {error.status}"
    results.append((name, ok, note))
    print("PASS" if ok else "FAIL", name, "->", note)
    return value


def equal(name, found, wanted):
    results.append((name, found == wanted, repr(found)))
    print("PASS" if found == wanted else "FAIL", name, "->", found)


def main(host):
    owner, other = session("owner-" + uuid.uuid4().hex[:8]), session("other-" + uuid.uuid4().hex[:8])
    finding = [{"finding_id": "manual-1", "size_mm": [1.0, 2.0, 3.0]}]

    def op():
        return uuid.uuid4().hex

    with local(host):
        ref = dental.source_ref(PROJECT, owner, "SYN", "P1", "1.2.3", "1.2.4", "1.2.5", "sha256:" + "a" * 64)

        def save(items=finding, expected=None, operation=None, who=owner, reason="시험"):
            return dental.save_findings(PROJECT, who, ref, items, None, reason=reason, expected_version=expected,
                                        operation_id=operation or op())

        equal("dental: nothing stored yet", dental.load_findings(PROJECT, owner, ref)["exists"], False)
        first_op = op()
        first = check("dental: first save", lambda: save(operation=first_op))
        if first:
            equal("dental: first revision", (first["status"], first["revision"]), ("saved", 1))
            again = check("dental: same operation again", lambda: save(operation=first_op))
            equal("dental: retry is reused", again and again["status"], "reused")
            equal("dental: same operation, other content", save([], operation=first_op)["code"], "operation_payload_mismatch")
            second = check("dental: second save", lambda: save([], first["version_token"]))
            equal("dental: second revision", second and second["revision"], 2)
            equal("dental: stale version", save(finding, first["version_token"])["code"], "stale_version")
            loaded = dental.load_findings(PROJECT, owner, ref)
            equal("dental: reopened", (loaded["findings"], loaded["revision"]), ([], 2))
            path = dental._path(PROJECT, owner, ref)
            check("dental: another user cannot read", lambda: dental._request(path, other), 403)
            check("dental: versions stay readable", lambda: dental._request(path + "/versions/" + first_op, owner))
            check("dental: another user cannot read versions",
                  lambda: dental._request(path + "/versions/" + first_op, other), 403)
            root = path.split("/documents/")[0] + "/documents:commit"
            good = dental._request(path, owner)["fields"]
            stamp = [{"fieldPath": "saved_at", "setToServerValue": "REQUEST_TIME"}]

            def commit(writes, who=owner):
                return lambda: dental._request(root, who, {"writes": writes})

            def write(name, fields):
                return {"update": {"name": name, "fields": {k: v for k, v in fields.items() if k != "saved_at"}},
                        "updateTransforms": stamp}

            def pair(changes):
                operation = changes.get("operation_id", {"stringValue": op()})["stringValue"]
                fields = {**good, "revision": {"integerValue": "3"}, "operation_id": {"stringValue": operation}, **changes}
                return [write(path, fields), write(path + "/versions/" + operation, fields)]

            check("dental rules: head without version", commit(pair({})[:1]), 403)
            check("dental rules: version without head", commit(pair({})[1:]), 403)
            check("dental rules: skipped revision", commit(pair({"revision": {"integerValue": "9"}})), 403)
            check("dental rules: extra field", commit(pair({"note": {"stringValue": "x"}})), 403)
            check("dental rules: other owner", commit(pair({"owner_uid": {"stringValue": "x"}})), 403)
            check("dental rules: changed source", commit(pair({"source_ref_json": {"stringValue": "{}"}})), 403)
            check("dental rules: too long reason", commit(pair({"reason": {"stringValue": "x" * 501}})), 403)
            check("dental rules: too long content", commit(pair({"content_json": {"stringValue": "x" * 60001}})), 403)
            check("dental rules: bad operation id", commit(pair({"operation_id": {"stringValue": "ABC"}})), 403)
            check("dental rules: another user's write", commit(pair({}), other), 403)
            check("dental rules: rewrite a version", commit([write(path + "/versions/" + first_op, good)]), 403)
            check("dental rules: delete", commit([{"delete": path}]), 403)
            check("dental rules: a correct pair still works", commit(pair({})))
            big = [{"finding_id": "b", "text": "가" * 6000}]
            current = dental.load_findings(PROJECT, owner, ref)["version_token"]
            check("dental: large Korean content within the limit", lambda: save(big, current))
            check("dental: 500 character Korean reason",
                  lambda: save([], dental.load_findings(PROJECT, owner, ref)["version_token"], reason="가" * 500))

        overlay_ref = {"schema": "pacs_source_ref_v1", "owner_uid": owner.uid, "project_id": PROJECT, "frame_index": 0}
        drawings = [{"id": "d1", "kind": "note", "point": [1, 1], "text": "x"}]
        print("--- existing 2D overlays (#89, not part of #82) ---")
        mine = len(results)
        check("overlay: first save with the current store code",
              lambda: overlays.save_viewer_overlays(PROJECT, owner, overlay_ref, drawings, operation_id=op()))
    failed = [r for r in results[:mine] if not r[1]]
    print(f"dental: {mine - len(failed)}/{mine} passed; overlay: {'allowed' if results[-1][1] else 'REJECTED ' + results[-1][2]}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:8787")
