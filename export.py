"""Output formats.

Each writer takes the shaped text (paragraphs and subtitle cues) and returns a
complete string. Nothing here touches the filesystem or the speech engine, so
the formats can be exercised in tests with hand-built segments.
"""

from __future__ import annotations

import json
from typing import Iterable, Sequence

from segment import Segment


def timestamp(seconds: float, separator: str = ",") -> str:
    """Format seconds as HH:MM:SS,mmm (SRT) or HH:MM:SS.mmm (VTT)."""
    if seconds < 0:
        seconds = 0.0
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def clock(seconds: float) -> str:
    """Short HH:MM:SS for display."""
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def to_text(paragraphs: Sequence[str]) -> str:
    return "\n\n".join(block.strip() for block in paragraphs if block.strip()) + "\n"


def to_srt(cues: Iterable[Segment]) -> str:
    blocks = []
    for index, cue in enumerate(cues, start=1):
        blocks.append(
            f"{index}\n"
            f"{timestamp(cue.start)} --> {timestamp(cue.end)}\n"
            f"{cue.text.strip()}\n"
        )
    return "\n".join(blocks)


def to_vtt(cues: Iterable[Segment]) -> str:
    blocks = ["WEBVTT\n"]
    for cue in cues:
        blocks.append(
            f"{timestamp(cue.start, '.')} --> {timestamp(cue.end, '.')}\n{cue.text.strip()}\n"
        )
    return "\n".join(blocks)


def to_markdown(paragraphs: Sequence[str], cues: Sequence[Segment], title: str, meta: dict) -> str:
    lines = [f"# {title}", ""]
    for key in ("source", "duration", "engine", "model"):
        if meta.get(key):
            lines.append(f"- **{key.capitalize()}:** {meta[key]}")
    lines.extend(["", "## Transcript", ""])
    lines.append(to_text(paragraphs).rstrip())
    lines.extend(["", "## Timestamps", "", "| Time | Text |", "| --- | --- |"])
    for cue in cues:
        text = cue.text.strip().replace("|", "\\|")
        lines.append(f"| {clock(cue.start)} | {text} |")
    return "\n".join(lines) + "\n"


def to_json(paragraphs: Sequence[str], cues: Sequence[Segment], meta: dict) -> str:
    payload = {
        "meta": meta,
        "paragraphs": list(paragraphs),
        "cues": [
            {"start": round(cue.start, 3), "end": round(cue.end, 3), "text": cue.text.strip()}
            for cue in cues
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
