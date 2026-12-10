"""Loaded-study filters, keeping unknown metadata separate from failed queries."""

from datetime import date


def valid_date(value):
    if not value:
        return ""
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("날짜는 YYYY-MM-DD 형식으로 입력하세요.")
    return value


def matches(summary, start="", end="", modality="", include_unknown=True):
    active = bool(start or end or modality or not include_unknown)
    if not active:
        return True
    if summary is None or summary.get("error"):
        return False
    acquired = summary["acquired_on"]
    if not acquired:
        if not include_unknown:
            return False
    elif (start and acquired < start) or (end and acquired > end):
        return False
    query = modality.strip().casefold()
    if query and not any(query in item.casefold() for item in summary["modalities"]):
        return False
    return True
