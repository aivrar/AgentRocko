"""Bounded read-only media measurements and still-frame compilation."""

import math
from pathlib import Path
import re


def compile_inspection(plan, executable, source, output, duration, has_audio, has_video):
    start = plan.trim.get("start_seconds", 0)
    if duration is not None and start >= duration:
        raise ValueError("Inspection start must be before the end of the source")
    args = [executable, "-hide_banner", "-nostdin", "-nostats", "-y", "-loglevel",
            "info" if plan.mode == "measure_loudness" else "error", "-threads", str(plan.execution["threads"])]
    if plan.mode == "extract_frame":
        if not has_video:
            raise ValueError("Frame extraction needs a video stream")
        # Input seeking still decodes to the selected timestamp (accurate seek).
        args += ["-ss", str(start), "-i", source, "-map", "0:v:0", "-an", "-sn", "-dn",
                 "-vf", f"scale={plan.video.get('width', 640)}:4096:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos", "-frames:v", "1",
                 "-c:v", "mjpeg", "-q:v", "3", "-threads", str(plan.execution["threads"]),
                 "-filter_threads", str(plan.execution["threads"]), "-update", "1", output]
    else:
        if not has_audio:
            raise ValueError("Loudness measurement needs an audio stream")
        args += ["-ss", str(start)]
        if "duration_seconds" in plan.trim:
            args += ["-t", str(plan.trim["duration_seconds"])]
        # Input seek/duration bound decoding before measurement. Output -ss/-t
        # alone would discard samples only after the measurement filter.
        args += ["-i", source, "-map", "0:a:0", "-vn", "-sn", "-dn", "-af",
                 "asetpts=PTS-STARTPTS,ebur128=peak=true:framelog=verbose",
                 "-filter_threads", str(plan.execution["threads"]), "-threads", str(plan.execution["threads"]),
                 "-f", "null", "-"]
    return tuple(args)


def read_loudness_summary(path: str | Path) -> dict:
    with Path(path).open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Loudness report exceeds its bounded log size")
    text = raw.decode("utf-8", errors="replace")
    if "Summary:" not in text:
        raise ValueError("FFmpeg did not return an R128 summary")
    summary = text.rsplit("Summary:", 1)[1]
    fields = {"integrated_lufs": ("I", "LUFS"), "loudness_range_lu": ("LRA", "LU"),
              "lra_low_lufs": ("LRA low", "LUFS"), "lra_high_lufs": ("LRA high", "LUFS"),
              "true_peak_dbtp": ("Peak", "dBFS")}
    result = {"schema_version": 1, "standard": "EBU R128", "audio_stream_index": 0}
    for field, (label, unit) in fields.items():
        match = re.search(r"^\s*" + re.escape(label) + r":\s*([+-]?(?:inf|\d+(?:\.\d+)?))\s+" + unit + r"\s*$",
                          summary, re.MULTILINE | re.IGNORECASE)
        if match is None:
            raise ValueError(f"R128 summary is missing {label}")
        value = float(match.group(1))
        result[field] = round(value, 3) if math.isfinite(value) else None
    peak = result["true_peak_dbtp"]
    result.update(true_peak_headroom_db=None if peak is None else round(-peak, 3),
                  clipping=None if peak is None else peak >= 0,
                  at_least_1_db_headroom=None if peak is None else peak <= -1,
                  measurable_peak=peak is not None)
    return result
