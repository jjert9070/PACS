"""Dependency-free local learning curves. Open progress.html during training."""

import html
import json
import warnings


def chart(series, title, unit, fixed_max=None):
    values = [value for _, rows in series for value in rows]
    maximum = fixed_max or max(values or [1]) or 1
    count = max([len(rows) for _, rows in series] or [1])
    lines = []
    for (label, rows), color in zip(
        series, ("#2563eb", "#d97706", "#059669"), strict=False
    ):
        points = " ".join(
            f"{55 + i * 620 / max(1, count - 1):.1f},{240 - value * 200 / maximum:.1f}"
            for i, value in enumerate(rows)
        )
        lines.append(
            f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="3"/>'
            f'<text x="55" y="{20 + 15 * len(lines)}" fill="{color}">{html.escape(label)}</text>'
        )
    return (
        f'<h2>{title}</h2><svg viewBox="0 0 720 285" role="img" aria-label="{title}">'
        + f'<path d="M55 40V240H680" fill="none" stroke="currentColor"/><text x="5" y="50">{maximum:.2f}</text>'
        + '<text x="30" y="240">0</text><text x="55" y="265">epoch 1</text>'
        + f'<text x="580" y="265">epoch {count}</text><text x="5" y="280">{unit}</text>'
        + "".join(lines)
        + "</svg>"
    )


def write_progress(out, status, step, total, state, elapsed):
    try:
        _write_progress(out, status, step, total, state, elapsed)
    except OSError as error:
        # A dashboard reader may briefly lock the file on Windows; retry on the next update.
        warnings.warn(
            f"Progress display update skipped; training continues: {error}",
            RuntimeWarning,
            stacklevel=2,
        )


def _write_progress(out, status, step, total, state, elapsed):
    record = {
        "status": status,
        "step": step,
        "total": total,
        "percent": 100 * step / max(1, total),
        "elapsed_seconds": elapsed,
        "loss": state["history"],
        "validation": state["validation"],
    }
    temporary = out / "progress.json.tmp"
    temporary.write_text(json.dumps(record, allow_nan=False), encoding="utf-8")
    temporary.replace(out / "progress.json")
    curves = chart(
        [("Training Loss", state["history"])], "Loss", "mean loss per completed epoch"
    )
    curves += chart(
        [
            (label, [row[key] for row in state["validation"]])
            for label, key in (
                ("F1", "f1"),
                ("Recall", "recall"),
                ("Precision lower bound", "precision_lower_bound"),
            )
        ],
        "Validation detection quality (not Accuracy)",
        "ratio, 0 to 1",
        1,
    )
    if state["validation"] and "map50" in state["validation"][0]:
        curves += chart(
            [
                (label, [row[key] for row in state["validation"]])
                for label, key in (("mAP50", "map50"), ("mAP50-95", "map50_95"))
            ],
            "Validation mAP",
            "ratio, 0 to 1",
            1,
        )
    description = html.escape(
        state.get(
            "description",
            "Slice-box proxy: score 0.3, IoU 0.25. Labels are incomplete; precision is a lower bound.",
        )
    )
    body = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta http-equiv="refresh" content="10">
<meta name="viewport" content="width=device-width"><title>PACS PyTorch training</title>
<style>:root{{color-scheme:light dark;--border:gray}}body{{font:16px system-ui;max-width:960px;margin:auto;padding:1rem}}
svg{{width:100%;border:1px solid var(--border)}}progress{{width:100%}}text{{font:12px system-ui;fill:currentColor}}</style>
<h1>PACS PyTorch training</h1><p>{html.escape(status)} | {step}/{total} steps | {record['percent']:.1f}% | {elapsed / 60:.1f} min</p>
<progress max="{total}" value="{step}"></progress>{curves}
<p>Validation curves update after each epoch. No completed epoch means no curve yet.
{description}
This is not 3D performance or clinical accuracy. Test and calibration data are not used. Refresh: 10 seconds.</p></html>"""
    temporary = out / "progress.html.tmp"
    temporary.write_text(body, encoding="utf-8")
    temporary.replace(out / "progress.html")
