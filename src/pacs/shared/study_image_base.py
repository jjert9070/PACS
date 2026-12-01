"""Pure study-image reference types and exceptions.

Extracted from `study_image_store.py` to break the `study_image_store <-> study_link_recovery` cycle.
"""

from dataclasses import dataclass
import re

from src.pacs.shared.patient_study_identity import _identifier


class StudyImageConflict(ValueError):
    """An image ID already refers to another study or original."""


class OriginalSavedLinkError(Exception):
    """The local original exists but the study association was not confirmed."""

    def __init__(self, original_key: str, retry_recorded: bool = False):
        super().__init__("원본 파일은 저장됐지만 검사 연결을 완료하지 못했습니다.")
        self.original_key = original_key
        self.retry_recorded = retry_recorded


@dataclass(frozen=True)
class StudyImage:
    study_id: str
    series_id: str
    image_id: str
    original_key: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "study_id", _identifier(self.study_id, "검사 ID"))
        object.__setattr__(self, "series_id", _identifier(self.series_id, "시리즈 ID"))
        object.__setattr__(self, "image_id", _identifier(self.image_id, "영상 ID"))
        if not isinstance(self.original_key, str) or not re.fullmatch(
            r"[0-9a-f]{64}\.(png|jpg)", self.original_key
        ):
            raise ValueError("원본 파일 식별자가 올바르지 않습니다.")
