"""Live inference adapter (#105 B1). The model itself never runs inside PACS.

A worker (separate process or environment, agreed with C/PM) receives the opened volume and returns the same
`dental_predictions_v1` envelope as the precomputed files. This module only decides whether that answer may be
shown: right model and preprocessing, same originals, strict findings, in time and one at a time.

The worker protocol (process, files, limits) is still a proposal. Tests use fake workers; a fake worker is never
picked automatically. Every refusal is a DetectorUnavailable with its own code, so a failure is never shown as
"no defect found" and manual or expert-label measurement keeps working.
"""

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import threading
from typing import Any, Callable, Protocol

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.contracts import SpatialFinding, volume_snapshot_id
from plugins.dental_measurement.detector import MOCK_PREFIX, DetectorUnavailable, read_predictions

PREPROCESSING_VERSION = "axial_mean2_p1_p99.9_u8_v1"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ModelCard:
    """What the service expects the worker to run. Comes from C's run.json and SHA256SUMS."""

    model_version: str
    weights_sha256: str
    preprocessing_version: str = PREPROCESSING_VERSION
    weights_path: Path | None = None

    def __post_init__(self):
        if not self.model_version or self.model_version.startswith(MOCK_PREFIX):
            raise ValueError("a real model needs a non-mock model_version")
        if not _SHA256.match(self.weights_sha256):
            raise ValueError("weights_sha256 must be 64 lowercase hex characters")


class InferenceWorker(Protocol):
    def infer(self, volume: Volume, model: ModelCard) -> Any:
        """Return a dental_predictions_v1 envelope (a dict). Raise to report a failure."""


def file_sha256(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


class RuntimeDetector:
    """detect(volume) -> list[SpatialFinding], like the other detectors.

    - timeout_s: the request stops waiting; a late answer is dropped, never shown or stored.
    - max_running: more requests than this are refused as busy instead of queueing. A slot stays taken until the
      worker really returns, so timed-out work cannot pile up. A thread cannot be killed, which is why the real
      worker must be a separate process that enforces its own time and memory limits.
    - the same originals are never analysed twice at once.
    - the last `cache_size` checked answers are kept per originals and model, so saving or asking again does not
      run the model again. A changed original has another snapshot and is analysed afresh.
    """

    def __init__(self, worker: InferenceWorker, model: ModelCard, *, timeout_s: float = 120.0, max_running: int = 1,
                 max_voxels: int = 64_000_000, hasher: Callable[[Path], str] = file_sha256, cache_size: int = 16):
        if timeout_s <= 0 or max_running < 1 or max_voxels < 1 or cache_size < 0:
            raise ValueError("limits must be positive")
        self._worker, self._model = worker, model
        self._timeout, self._max_voxels, self._hasher = timeout_s, max_voxels, hasher
        self._slots = threading.BoundedSemaphore(max_running)
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._cache: OrderedDict[str, list[SpatialFinding]] = OrderedDict()
        self._cache_size = cache_size

    def check_model(self) -> None:
        path = self._model.weights_path
        if path is None:
            return
        try:
            actual = self._hasher(path)
        except OSError:
            raise DetectorUnavailable("model_missing", "AI 모델 파일이 없습니다. 수동 또는 전문가 ROI를 사용하세요.") from None
        if actual != self._model.weights_sha256:
            raise DetectorUnavailable("model_mismatch", "AI 모델 파일이 기록된 체크섬과 다릅니다.")

    def detect(self, volume: Volume) -> list[SpatialFinding]:
        if volume.voxels.size > self._max_voxels:
            raise DetectorUnavailable("volume_too_large", "볼륨이 AI 추론 한도보다 큽니다.")
        self.check_model()
        snapshot = volume_snapshot_id(volume)
        with self._lock:
            if snapshot in self._cache:
                self._cache.move_to_end(snapshot)
                return list(self._cache[snapshot])
            if snapshot in self._running:
                raise DetectorUnavailable("inference_running", "이 원본의 AI 추론이 이미 진행 중입니다.")
            if not self._slots.acquire(blocking=False):
                raise DetectorUnavailable("inference_busy", "다른 AI 추론을 처리하고 있습니다. 잠시 후 다시 시도하세요.")
            self._running.add(snapshot)
        outcome: dict[str, Any] = {}

        def run():
            try:
                outcome["value"] = self._worker.infer(volume, self._model)
            except BaseException as error:       # reported below as a failure, never as an empty result
                outcome["error"] = error
            finally:
                with self._lock:
                    self._running.discard(snapshot)
                self._slots.release()

        thread = threading.Thread(target=run, name="dental-inference", daemon=True)
        thread.start()
        thread.join(self._timeout)
        if thread.is_alive():
            raise DetectorUnavailable("inference_timeout", "AI 추론이 제한 시간 안에 끝나지 않았습니다.")
        if isinstance(outcome.get("error"), TimeoutError):      # the worker stopped its own overdue process
            raise DetectorUnavailable("inference_timeout", "AI 추론이 제한 시간 안에 끝나지 않았습니다.")
        if "error" in outcome:
            raise DetectorUnavailable("inference_failed", "AI 추론이 실패했습니다. 수동 또는 전문가 ROI를 사용하세요.")
        found = read_predictions(outcome.get("value"), volume, self._model.model_version,
                                 self._model.preprocessing_version)
        if self._cache_size:
            with self._lock:
                self._cache[snapshot] = list(found)
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return found
