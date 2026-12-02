"""Process worker for RuntimeDetector (#105 B1.4). No AI library is imported here.

The PACS hands the opened volume to `workers/dental_inference.py` in a separate process, which runs C's
preprocessing, model and 3D merge in the separate torch environment and writes a dental_predictions_v1 envelope.
This module only starts that process with fixed paths from server settings, enforces time and (on Linux) memory
limits on the whole process tree, and reads the answer back. RuntimeDetector then checks it strictly.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.dental_measurement.detector import DetectorUnavailable
from plugins.dental_measurement.runtime import PREPROCESSING_VERSION, ModelCard, RuntimeDetector

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "workers" / "dental_inference.py"


class WorkerTimeout(TimeoutError):
    pass


@dataclass(frozen=True)
class WorkerSettings:
    model_dir: Path
    torch_python: Path
    factor: int = 2
    min_score: float = 0.3
    timeout_s: float = 300.0
    memory_mb: int = 8192
    pacs_python: Path = Path(sys.executable)
    pipeline: Path = PIPELINE
    rows_script: Path | None = None        # tests only: a stand-in for the torch step


def _limit_memory(megabytes: int):
    def apply():
        if sys.platform != "win32":     # only called on POSIX; the check also tells type checkers so
            import resource

            size = megabytes * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (size, size))
            os.setsid()         # own process group, so a timeout stops the torch child too
    return apply


def _stop(process: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
    except OSError:
        pass
    process.kill()
    process.wait()


class ProcessWorker:
    def __init__(self, settings: WorkerSettings):
        self.settings = settings

    def infer(self, volume: Volume, model: ModelCard) -> Any:
        s = self.settings
        with TemporaryDirectory(prefix="pacs-dental-") as folder:
            data, out = Path(folder) / "volume.npz", Path(folder) / "predictions.json"
            meta = {"spacing_mm": volume.spacing_mm, "origin_mm": volume.origin_mm,
                    "row_direction": volume.row_direction, "column_direction": volume.column_direction,
                    "normal": volume.normal, "source_ids": volume.source_ids, "series_uid": volume.series_uid,
                    "frame_of_reference_uid": volume.frame_of_reference_uid}
            np.savez(data, voxels=volume.voxels, meta=np.array(json.dumps(meta)))
            command = [str(s.pacs_python), str(s.pipeline), str(data), str(s.model_dir), str(s.torch_python),
                       str(s.factor), str(s.min_score), str(out)]
            if s.rows_script is not None:
                command.append(str(s.rows_script))
            extra: dict[str, Any] = {}
            if os.name == "posix":
                extra["preexec_fn"] = _limit_memory(s.memory_mb)
            else:
                extra["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            process = subprocess.Popen(command, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       **extra)
            try:
                _, stderr = process.communicate(timeout=s.timeout_s)
            except subprocess.TimeoutExpired:
                _stop(process)
                raise WorkerTimeout("inference took too long") from None
            if process.returncode != 0:
                detail = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else str(stderr or "")
                raise RuntimeError("inference process failed: " + detail[-500:])
            return json.loads(out.read_text(encoding="utf-8"))


def build_runtime(settings: WorkerSettings, max_running: int = 1) -> RuntimeDetector:
    """One detector per server process, so the busy/duplicate limits and the result cache are shared."""
    try:
        record = json.loads((settings.model_dir / "run.json").read_text(encoding="utf-8"))
        card = ModelCard(record["model_version"], record["weights_sha256"], PREPROCESSING_VERSION,
                         settings.model_dir / "model.pt")
    except (OSError, ValueError, KeyError, TypeError):
        raise DetectorUnavailable("model_missing", "AI 모델 정보(run.json)를 읽지 못했습니다.") from None
    if not settings.torch_python.is_file():
        raise DetectorUnavailable("worker_missing", "AI 추론 환경이 설정되지 않았습니다.")
    return RuntimeDetector(ProcessWorker(settings), card, timeout_s=settings.timeout_s + 10, max_running=max_running)
