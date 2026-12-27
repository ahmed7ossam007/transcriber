"""Audio handling.

Engines expect 16 kHz mono PCM, so every input is normalised with ffmpeg first.
That one decision means an MP3, a phone voice memo in M4A, a WhatsApp OGG or a
video file all take the same path through the rest of the program.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

SAMPLE_RATE = 16_000
SUPPORTED_SUFFIXES = {
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma",
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".3gp",
}


class AudioError(RuntimeError):
    """Raised when a file cannot be read or converted."""


@dataclass(frozen=True)
class AudioInfo:
    duration: float
    codec: str
    sample_rate: int
    channels: int
    path: Path

    @property
    def readable_duration(self) -> str:
        minutes, seconds = divmod(int(round(self.duration)), 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:d}:{seconds:02d}"


def require_ffmpeg() -> None:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise AudioError(
                f"{binary} was not found on PATH. Install ffmpeg to convert audio."
            )


def probe(path: Path) -> AudioInfo:
    require_ffmpeg()
    command = [
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels:format=duration",
        "-of", "json", str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise AudioError(f"ffprobe could not read {path.name}: {result.stderr.strip()}")
    try:
        payload = json.loads(result.stdout)
        stream = payload["streams"][0]
        duration = float(payload.get("format", {}).get("duration") or 0.0)
    except (KeyError, IndexError, ValueError) as exc:
        raise AudioError(f"{path.name} has no readable audio track.") from exc
    if duration <= 0:
        raise AudioError(f"{path.name} reports a zero duration.")
    return AudioInfo(
        duration=duration,
        codec=str(stream.get("codec_name", "unknown")),
        sample_rate=int(stream.get("sample_rate", 0) or 0),
        channels=int(stream.get("channels", 0) or 0),
        path=path,
    )


def to_wav(source: Path, destination: Optional[Path] = None) -> Path:
    """Decode any supported input to 16 kHz mono 16-bit PCM."""
    require_ffmpeg()
    if destination is None:
        handle, name = tempfile.mkstemp(suffix=".wav", prefix="transcriber-")
        Path(name).unlink(missing_ok=True)
        destination = Path(name)
    command = [
        "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(source),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-acodec", "pcm_s16le",
        "-f", "wav", str(destination),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        destination.unlink(missing_ok=True)
        raise AudioError(f"ffmpeg could not convert {source.name}: {result.stderr.strip()}")
    return destination


def frames(wav_path: Path, frames_per_chunk: int = 4000) -> Iterator[bytes]:
    """Stream PCM frames. 4000 frames is a quarter second at 16 kHz."""
    with wave.open(str(wav_path), "rb") as handle:
        while True:
            data = handle.readframes(frames_per_chunk)
            if not data:
                return
            yield data


def chunk_count(wav_path: Path, frames_per_chunk: int = 4000) -> int:
    with wave.open(str(wav_path), "rb") as handle:
        total = handle.getnframes()
    return max(1, (total + frames_per_chunk - 1) // frames_per_chunk)


def is_probably_audio(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_SUFFIXES
