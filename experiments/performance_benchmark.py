"""#49 B-T03 (16.4): processing time and peak memory of B functions by file size, on synthetic DICOM.

Timings depend on the machine; the JSON records the environment with each run. Each operation is
run `repeats` times and the median is reported; peak Python memory comes from tracemalloc on a
separate run (NumPy buffers are included because NumPy reports them to tracemalloc).

Run: uv run --locked python experiments/performance_benchmark.py [--quick]
"""

import json
import os
import platform
import statistics
import sys
import time
import tracemalloc
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pydicom  # noqa: E402
from pydicom import dcmread  # noqa: E402
from pydicom.filewriter import dcmwrite  # noqa: E402
from pydicom.uid import JPEG2000Lossless, JPEGLSLossless  # noqa: E402

from dicom_anonymize import anonymize_dicom  # noqa: E402
from dicom_input import read_dicom, read_dicom_frame  # noqa: E402
from dicom_window import apply_auto_window  # noqa: E402
from line_profile import line_profile  # noqa: E402
from measurement_tools import measure_annotation  # noqa: E402
from mpr_volume import build_volume, oblique_slice, orthogonal_slice, surface_points  # noqa: E402
from roi import compare_roi  # noqa: E402

OUTPUT = ROOT / "docs" / "image-processing" / "results" / "performance.json"
SAMPLE = ROOT / "samples" / "dicom" / "ct_phantom.dcm"


def _write(ds) -> bytes:
    stream = BytesIO()
    dcmwrite(stream, ds, enforce_file_format=True)
    return stream.getvalue()


def ct_file(size: int, frames: int = 1, syntax=None, k: int = 0, z: float = 0.0) -> bytes:
    """Synthetic 12-bit CT: a bright disc on a dark field, deterministic, PixelSpacing 0.5 mm."""
    ds = dcmread(SAMPLE)
    y, x = np.mgrid[0:size, 0:size]
    disc = ((x - size / 2) ** 2 + (y - size / 2) ** 2) < (size / 3) ** 2
    image = np.where(disc, 1024 + 400 + (x + y + k) % 50, 1024 - 900).astype(np.uint16)
    stack = np.stack([image + i for i in range(frames)]) if frames > 1 else image
    ds.Rows = ds.Columns = size
    ds.PixelData = stack.tobytes()
    if frames > 1:
        ds.NumberOfFrames = frames
    ds.PixelSpacing = [0.5, 0.5]
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [0.0, 0.0, z]
    ds.FrameOfReferenceUID = "2.25.31337"
    ds.SOPInstanceUID = f"2.25.{700000 + k}"
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    if syntax is not None:
        plugin = "pyjpegls" if syntax == JPEGLSLossless else "pylibjpeg"
        ds.compress(syntax, encoding_plugin=plugin, generate_instance_uid=False)
    return _write(ds)


def _ref(imported):
    return {"schema": "pacs_source_ref_v1", "owner_uid": "bench", "project_id": "bench", "patient_issuer": "i",
            "patient_id": "p", "study_id": imported.study_uid, "series_id": imported.series_uid,
            "object_id": imported.sop_uid, "source_id": imported.source_id, "file_format": "DICOM",
            "frame_index": imported.frame_index, "width": imported.columns, "height": imported.rows,
            "coordinate_space": "exif_transposed_original_pixels_v1"}


def _time(function, repeats: int) -> dict:
    durations = []
    for _ in range(repeats):
        start = time.perf_counter()
        function()
        durations.append(time.perf_counter() - start)
    tracemalloc.start()
    function()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {"median_ms": round(statistics.median(durations) * 1000, 2),
            "min_ms": round(min(durations) * 1000, 2), "peak_mib": round(peak / 2 ** 20, 1)}


def run(quick: bool = False, repeats: int = 5) -> dict:
    sizes = (64, 128) if quick else (256, 512, 1024, 2048)
    repeats = 1 if quick else repeats
    rows = []

    def record(case, data, operation, function):
        entry = {"case": case, "file_mib": round(len(data) / 2 ** 20, 2) if data is not None else None,
                 "operation": operation, **_time(function, repeats)}
        rows.append(entry)

    for size in sizes:
        data = ct_file(size)
        imported = read_dicom("b.dcm", data)
        ref = _ref(imported)
        diagonal = {"kind": "line", "points": [[0, 0], [size - 1, size - 1]]}
        record(f"CT {size}x{size} native", data, "read_dicom", lambda d=data: read_dicom("b.dcm", d))
        record(f"CT {size}x{size} native", data, "apply_auto_window", lambda i=imported: apply_auto_window(i))
        record(f"CT {size}x{size} native", data, "line_profile diagonal",
               lambda r=ref, g=diagonal, i=imported: line_profile(r, g, i))
        record(f"CT {size}x{size} native", data, "measure_annotation", lambda r=ref, g=diagonal: measure_annotation(r, g))
        record(f"CT {size}x{size} native", data, "compare_roi full",
               lambda i=imported, s=size: compare_roi(i.display_image, i.display_image, (0, 0, s, s)))
        record(f"CT {size}x{size} native", data, "anonymize_dicom",
               lambda d=data: anonymize_dicom(d, pseudonym="BENCH-1", salt=b"benchmark-salt-0123456789"))

    compressed_size = 128 if quick else 512
    for syntax, label in ((JPEGLSLossless, "JPEG-LS"), (JPEG2000Lossless, "JPEG 2000 Lossless")):
        data = ct_file(compressed_size, syntax=syntax)
        record(f"CT {compressed_size}x{compressed_size} {label}", data, "read_dicom",
               lambda d=data: read_dicom("b.dcm", d))

    frames, frame_size = (4, 64) if quick else (30, 512)
    data = ct_file(frame_size, frames=frames)
    record(f"CT {frame_size}x{frame_size} x {frames} frames", data, "read_dicom_frame (last frame)",
           lambda d=data: read_dicom_frame("b.dcm", d, frames - 1))

    slices_count, slice_size = (4, 32) if quick else (64, 256)
    slices = [read_dicom("s.dcm", ct_file(slice_size, k=k, z=1.0 * k)) for k in range(slices_count)]
    record(f"volume {slices_count} x {slice_size}x{slice_size}", None, "build_volume", lambda s=slices: build_volume(s))
    volume = build_volume(slices)
    centre = (volume.affine() @ np.array([slices_count / 2, slice_size / 2, slice_size / 2, 1.0]))[:3]
    record(f"volume {slices_count} x {slice_size}x{slice_size}", None, "orthogonal_slice coronal",
           lambda v=volume: orthogonal_slice(v, "coronal", slice_size // 2))
    record(f"volume {slices_count} x {slice_size}x{slice_size}", None, "oblique_slice (same size as a slice)",
           lambda v=volume, c=centre: oblique_slice(v, c, (0, 0.5, 0.866), (0, 0.866, -0.5),
                                                    (slice_size, slice_size), 0.5))
    record(f"volume {slices_count} x {slice_size}x{slice_size}", None, "surface_points (threshold 200 HU)",
           lambda v=volume: surface_points(v, 200.0, max_points=10_000_000))

    return {
        "note": ("Synthetic 12-bit CT (bright disc on a dark field). Median of the timed runs; peak memory "
                 "from a separate tracemalloc run. Values depend on the machine."),
        "environment": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version(),
                        "cpu_count": os.cpu_count(), "numpy": np.__version__, "pydicom": pydicom.__version__,
                        "repeats": repeats, "quick": quick},
        "results": rows,
    }


if __name__ == "__main__":
    report = run(quick="--quick" in sys.argv)
    if "--quick" not in sys.argv:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {OUTPUT.relative_to(ROOT)}")
    for row in report["results"]:
        print(f"{row['case']:34s} {row['operation']:34s} {row['median_ms']:>10} ms  {row['peak_mib']:>7} MiB")
