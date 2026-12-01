"""C-D11 (13.3): Standard DICOMweb (QIDO-RS, WADO-RS, STOW-RS) and DIMSE probe adapter.

Separates connectivity verification into explicit stages:
1. TCP reachability check (socket connect)
2. Service probe response (HTTP probe for DICOMweb / DIMSE echo endpoint check)
3. Study/Series/Instance query listing (QIDO-RS)
4. Actual DICOM Part 10 object retrieval (WADO-RS) and storage (STOW-RS)

Every retrieved DICOM payload preserves original bytes, calculates its SHA-256
digest, checks the Part 10 preamble ('DICM'), and delegates identity/UID conflict
checks to the existing C/B storage rules.
"""

from __future__ import annotations

from dataclasses import dataclass
import base64
from email.message import Message
from hashlib import sha256
from http.client import IncompleteRead
import json
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen


_UID = re.compile(r"(?:0|[1-9][0-9]*)(?:[.](?:0|[1-9][0-9]*))+")
_PART_HEADER_END = re.compile(rb"\r?\n\r?\n")
_MAX_OBJECT_BYTES = 20 * 1024 * 1024


class DicomWebError(RuntimeError):
    def __init__(self, stage: str, message: str, status: int | None = None):
        super().__init__(message)
        self.stage = stage
        self.status = status


@dataclass(frozen=True)
class StageProbeResult:
    stage: str
    ok: bool
    status: int | None
    detail: str


@dataclass(frozen=True)
class RetrievedDicomObject:
    study_uid: str
    series_uid: str
    sop_uid: str
    raw_bytes: bytes
    sha256_hex: str


def _validate_base_url(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("DICOMweb 서버 URL이 필요합니다.")
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("DICOMweb URL은 http 또는 https 호스트 주소여야 합니다.")
    return base_url.strip().rstrip("/")


def _validate_uid(value: str, label: str) -> str:
    if not isinstance(value, str) or len(value) > 64 or not _UID.fullmatch(value):
        raise ValueError(f"{label}가 유효한 DICOM UID 형식이 아닙니다.")
    return value


def _extract_dicom_tag_str(item: dict, tag: str) -> str:
    entry = item.get(tag)
    if not isinstance(entry, dict):
        return ""
    values = entry.get("Value")
    if not isinstance(values, list) or not values:
        return ""
    first = values[0]
    if isinstance(first, dict):
        return str(first.get("Alphabetic", ""))
    return str(first)


def _extract_part10_from_multipart(content_type: str, body: bytes) -> bytes:
    """Extract the first DICOM Part 10 payload from a WADO-RS multipart/related response."""
    if len(body) >= 132 and body[128:132] == b"DICM":
        return body
    headers = Message()
    headers["Content-Type"] = content_type
    boundary = headers.get_boundary()
    if not boundary or not re.fullmatch(r"[A-Za-z0-9'()+_,./:=? -]{1,70}", boundary):
        raise DicomWebError("wado_retrieve", "WADO-RS 응답에 DICOM Part 10 또는 multipart 경계가 없습니다.")
    # The newline before the delimiter belongs to the MIME wrapper, not the image.
    delimiter = re.compile(rb"(?:\A|\r?\n)--" + re.escape(boundary.encode("ascii")) + rb"(--)?[ \t]*(?:\r?\n|\Z)")
    part_start = None
    part10 = None
    for match in delimiter.finditer(body):
        if part_start is not None and part10 is None:
            separator = _PART_HEADER_END.search(body, part_start, match.start())
            if separator:
                start = separator.end()
                if start + 132 <= match.start() and body[start + 128:start + 132] == b"DICM":
                    part10 = (start, match.start())
        if match.group(1):
            if part10 is not None:
                return body[part10[0]:part10[1]]
            break
        part_start = match.end()
    raise DicomWebError("wado_retrieve", "multipart 응답에 유효한 DICOM Part 10 객체 또는 닫는 경계가 없습니다.")


def check_tcp_connection(host: str, port: int, timeout: float = 3.0) -> StageProbeResult:
    """Stage 1: Verify raw TCP connectivity (shared by DICOMweb and DIMSE hosts)."""
    if not isinstance(host, str) or not host.strip():
        raise ValueError("대상 호스트가 필요합니다.")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("포트는 1~65535 범위의 정수여야 합니다.")
    try:
        with socket.create_connection((host.strip(), port), timeout=timeout):
            return StageProbeResult("tcp_connect", True, None, f"TCP connected to {host.strip()}:{port}")
    except OSError as error:
        return StageProbeResult("tcp_connect", False, None, f"TCP connection failed: {type(error).__name__}")


class DicomWebClient:
    """DICOMweb client separating probe, QIDO-RS query, WADO-RS retrieve, and STOW-RS store."""

    def __init__(
        self,
        base_url: str,
        *,
        bearer_token: str | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: float = 10.0,
        transport=None,
    ):
        self.base_url = _validate_base_url(base_url)
        self.bearer_token = bearer_token
        self.username = username
        self.password = password
        self.timeout = float(timeout)
        self._transport = transport or urlopen

    def _headers(self, accept: str, content_type: str | None = None) -> dict[str, str]:
        headers = {"Accept": accept}
        if content_type:
            headers["Content-Type"] = content_type
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        elif self.username is not None and self.password is not None:
            raw = f"{self.username}:{self.password}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        return headers

    def _send(self, stage: str, url: str, *, method: str = "GET", accept: str = "application/dicom+json",
              content_type: str | None = None, data: bytes | None = None) -> tuple[int, str, bytes]:
        req = Request(url, data=data, headers=self._headers(accept, content_type), method=method)
        try:
            with self._transport(req, timeout=self.timeout) as resp:
                status = getattr(resp, "status", 200)
                headers = getattr(resp, "headers", None) or {}
                ctype = headers.get("Content-Type", "")
                lengths = (
                    headers.get_all("Content-Length", []) if isinstance(headers, Message)
                    else [headers["Content-Length"]] if "Content-Length" in headers else []
                )
                declared_length = None
                if lengths:
                    length = lengths[0].strip()
                    if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", length) or headers.get("Transfer-Encoding"):
                        raise DicomWebError(stage, "응답 길이 헤더가 올바르지 않습니다.", status=status)
                    length = length.lstrip("0") or "0"
                    if len(length) > len(str(_MAX_OBJECT_BYTES)) or int(length) > _MAX_OBJECT_BYTES:
                        raise DicomWebError(stage, "응답 크기가 20 MB 제한을 초과했습니다.", status=status)
                    declared_length = int(length)
                body = resp.read(_MAX_OBJECT_BYTES + 1)
                if len(body) > _MAX_OBJECT_BYTES:
                    raise DicomWebError(stage, "응답 크기가 20 MB 제한을 초과했습니다.", status=status)
                if declared_length is not None and len(body) != declared_length:
                    raise DicomWebError(stage, "응답이 전송 중 끊겨 선언된 길이와 다릅니다.", status=status)
                return status, ctype, body
        except HTTPError as error:
            raise DicomWebError(stage, f"HTTP 오류 응답({error.code})", status=error.code) from None
        except URLError as error:
            raise DicomWebError(stage, f"네트워크 연결 실패: {type(error.reason).__name__}") from None
        except (IncompleteRead, OSError) as error:
            raise DicomWebError(stage, f"응답 수신 실패: {type(error).__name__}") from None

    def probe_tcp(self) -> StageProbeResult:
        parsed = urlparse(self.base_url)
        if parsed.hostname is None:
            raise ValueError("DICOMweb 서버 호스트가 필요합니다.")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return check_tcp_connection(parsed.hostname, port, timeout=min(self.timeout, 5.0))

    def probe_service(self) -> StageProbeResult:
        """Stage 2: Check DICOMweb QIDO-RS endpoint readiness with limit=1."""
        url = self.base_url + "/studies?limit=1"
        try:
            status, _, _ = self._send("service_probe", url, accept="application/dicom+json")
            return StageProbeResult("service_probe", 200 <= status < 300, status, "QIDO-RS probe succeeded")
        except DicomWebError as error:
            return StageProbeResult("service_probe", False, error.status, str(error))

    def qido_studies(self, *, patient_id: str = "", study_uid: str = "", limit: int = 50, offset: int = 0) -> list[dict]:
        """Stage 3: Query study list via QIDO-RS and return normalized metadata rows."""
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
            raise ValueError("limit은 1~200, offset은 0 이상의 정수여야 합니다.")
        params: dict[str, object] = {"limit": limit, "offset": offset}
        if patient_id:
            params["PatientID"] = patient_id
        if study_uid:
            params["StudyInstanceUID"] = _validate_uid(study_uid, "StudyInstanceUID")
        url = self.base_url + "/studies?" + urlencode(params)
        status, _, body = self._send("qido_studies", url, accept="application/dicom+json")
        if status == 204 or not body.strip():
            return []
        try:
            items = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise DicomWebError("qido_studies", "QIDO-RS 응답이 유효한 JSON이 아닙니다.", status=status) from None
        if not isinstance(items, list):
            raise DicomWebError("qido_studies", "QIDO-RS 응답은 배열이어야 합니다.", status=status)
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append({
                "study_uid": _extract_dicom_tag_str(item, "0020000D"),
                "patient_id": _extract_dicom_tag_str(item, "00100020"),
                "study_date": _extract_dicom_tag_str(item, "00080020"),
                "modalities": _extract_dicom_tag_str(item, "00080061"),
            })
        return rows

    def qido_series(self, study_uid: str, *, limit: int = 100, offset: int = 0) -> list[dict]:
        """Stage 3b: Query series within one study via QIDO-RS."""
        study_uid = _validate_uid(study_uid, "StudyInstanceUID")
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
            raise ValueError("limit은 1~200, offset은 0 이상의 정수여야 합니다.")
        url = f"{self.base_url}/studies/{quote(study_uid, safe='')}/series?" + urlencode({"limit": limit, "offset": offset})
        status, _, body = self._send("qido_series", url, accept="application/dicom+json")
        if status == 204 or not body.strip():
            return []
        try:
            items = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise DicomWebError("qido_series", "QIDO-RS 시리즈 응답이 유효한 JSON이 아닙니다.", status=status) from None
        if not isinstance(items, list):
            raise DicomWebError("qido_series", "QIDO-RS 시리즈 응답은 배열이어야 합니다.", status=status)
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append({
                "study_uid": study_uid,
                "series_uid": _extract_dicom_tag_str(item, "0020000E"),
                "modality": _extract_dicom_tag_str(item, "00080060"),
                "series_description": _extract_dicom_tag_str(item, "0008103E"),
                "series_number": _extract_dicom_tag_str(item, "00200011"),
            })
        return rows

    def qido_instances(self, study_uid: str, series_uid: str, *, limit: int = 200, offset: int = 0) -> list[dict]:
        """Stage 3c: Query instances within one series via QIDO-RS."""
        study_uid = _validate_uid(study_uid, "StudyInstanceUID")
        series_uid = _validate_uid(series_uid, "SeriesInstanceUID")
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
            raise ValueError("limit은 1~500, offset은 0 이상의 정수여야 합니다.")
        url = (
            f"{self.base_url}/studies/{quote(study_uid, safe='')}"
            f"/series/{quote(series_uid, safe='')}/instances?"
            + urlencode({"limit": limit, "offset": offset})
        )
        status, _, body = self._send("qido_instances", url, accept="application/dicom+json")
        if status == 204 or not body.strip():
            return []
        try:
            items = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise DicomWebError("qido_instances", "QIDO-RS 객체 응답이 유효한 JSON이 아닙니다.", status=status) from None
        if not isinstance(items, list):
            raise DicomWebError("qido_instances", "QIDO-RS 객체 응답은 배열이어야 합니다.", status=status)
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append({
                "study_uid": study_uid,
                "series_uid": series_uid,
                "sop_uid": _extract_dicom_tag_str(item, "00080018"),
                "sop_class_uid": _extract_dicom_tag_str(item, "00080016"),
                "instance_number": _extract_dicom_tag_str(item, "00200013"),
                "number_of_frames": _extract_dicom_tag_str(item, "00280008") or "1",
            })
        return rows

    def wado_retrieve_instance(self, study_uid: str, series_uid: str, sop_uid: str) -> RetrievedDicomObject:
        """Stage 4: Retrieve one complete DICOM Part 10 object and calculate its SHA-256 digest."""
        study_uid = _validate_uid(study_uid, "StudyInstanceUID")
        series_uid = _validate_uid(series_uid, "SeriesInstanceUID")
        sop_uid = _validate_uid(sop_uid, "SOPInstanceUID")
        url = (
            f"{self.base_url}/studies/{quote(study_uid, safe='')}"
            f"/series/{quote(series_uid, safe='')}"
            f"/instances/{quote(sop_uid, safe='')}"
        )
        # Avoid asking the archive to transcode to the default uncompressed transfer syntax.
        status, ctype, body = self._send(
            "wado_retrieve", url, accept='multipart/related; type="application/dicom"; transfer-syntax=*',
        )
        if status != 200:
            raise DicomWebError("wado_retrieve", "WADO-RS가 완전한 원본 응답을 반환하지 않았습니다.", status=status)
        part10 = _extract_part10_from_multipart(ctype, body)
        return RetrievedDicomObject(
            study_uid=study_uid,
            series_uid=series_uid,
            sop_uid=sop_uid,
            raw_bytes=part10,
            sha256_hex=sha256(part10).hexdigest(),
        )

    def stow_store_instance(self, dicom_bytes: bytes, *, study_uid: str | None = None) -> dict:
        """Store one validated DICOM Part 10 object via STOW-RS multipart/related."""
        if not isinstance(dicom_bytes, bytes) or len(dicom_bytes) < 132 or dicom_bytes[128:132] != b"DICM":
            raise ValueError("STOW-RS 전송 대상은 유효한 DICOM Part 10 바이트여야 합니다.")
        if len(dicom_bytes) > _MAX_OBJECT_BYTES:
            raise ValueError("STOW-RS 전송 크기가 20 MB를 초과했습니다.")
        boundary = "pacs-stow-boundary-7f3a"
        multipart_body = (
            f"--{boundary}\r\n"
            "Content-Type: application/dicom\r\n\r\n"
        ).encode("ascii") + dicom_bytes + f"\r\n--{boundary}--\r\n".encode("ascii")
        path = f"/studies/{quote(_validate_uid(study_uid, 'StudyInstanceUID'), safe='')}" if study_uid else "/studies"
        status, _, body = self._send(
            "stow_store",
            self.base_url + path,
            method="POST",
            accept="application/dicom+json",
            content_type=f'multipart/related; type="application/dicom"; boundary={boundary}',
            data=multipart_body,
        )
        parsed = json.loads(body.decode("utf-8")) if body.strip() else {}
        return {"status": status, "sha256": sha256(dicom_bytes).hexdigest(), "response": parsed}
