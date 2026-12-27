"""Speech engines.

The rest of the program is written against one small interface, so an engine can
be replaced without touching the CLI, the web UI or the exporters.

Vosk is the default because it runs offline: no account, no API key, and the
audio never leaves the machine. That matters for voice memos and for anything
recorded at work.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

import audio
from segment import Segment, Word, segment_from_words, words_from_result

DEFAULT_MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
MODEL_SEARCH_PATHS = (
    Path("models"),
    Path.home() / ".cache" / "transcriber" / "models",
    Path.home() / "Library" / "Application Support" / "transcriber" / "models",
)

Progress = Callable[[float], None]


class EngineError(RuntimeError):
    """Raised when the engine or its model is not usable."""


@dataclass
class EngineResult:
    segments: List[Segment] = field(default_factory=list)
    engine: str = "vosk"
    model: str = ""

    @property
    def text(self) -> str:
        return " ".join(segment.text for segment in self.segments).strip()


def find_model(explicit: Optional[str] = None) -> Optional[Path]:
    """Resolve a model directory: argument, environment, then the usual places."""
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.exists() else None

    from_env = os.environ.get("TRANSCRIBER_MODEL")
    if from_env:
        candidate = Path(from_env).expanduser()
        if candidate.exists():
            return candidate

    for root in MODEL_SEARCH_PATHS:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if entry.is_dir() and (entry / "conf").is_dir():
                return entry
    return None


def _loads(payload: str) -> dict:
    try:
        return json.loads(payload)
    except ValueError:
        return {}


class VoskEngine:
    """Streaming recognition with Kaldi under the hood.

    The recogniser is reset every few minutes. Without that, one recogniser
    holds the whole utterance history for the length of the file, which costs
    memory and slowly degrades accuracy on hour-long recordings.
    """

    name = "vosk"

    def __init__(self, model_path: Path, sample_rate: int = audio.SAMPLE_RATE,
                 reset_every: float = 300.0) -> None:
        self.model_path = Path(model_path)
        self.sample_rate = sample_rate
        self.reset_every = reset_every
        if not self.model_path.exists():
            raise EngineError(f"Model directory not found: {self.model_path}")

    def _load(self):
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError as exc:
            raise EngineError(
                "The vosk package is not installed. Run: pip install vosk"
            ) from exc
        SetLogLevel(-1)
        return KaldiRecognizer, Model(str(self.model_path))

    def transcribe(self, wav_path: Path, progress: Optional[Progress] = None) -> EngineResult:
        KaldiRecognizer, model = self._load()
        total_frames = audio.chunk_count(wav_path) * 4000
        reset_frames = max(1, int(self.reset_every * self.sample_rate))
        segments: List[Segment] = []

        recognizer = KaldiRecognizer(model, self.sample_rate)
        recognizer.SetWords(True)

        frames_in_window = 0
        offset = 0.0
        consumed = 0

        def take(result: dict, shift: float) -> None:
            words = words_from_result(result)
            if not words:
                return
            shifted = [
                Word(word.text, word.start + shift, word.end + shift, word.confidence)
                for word in words
            ]
            segments.append(segment_from_words(shifted))

        for block in audio.frames(wav_path):
            if recognizer.AcceptWaveform(block):
                take(_loads(recognizer.Result()), offset)
            frames_in_window += len(block) // 2
            consumed += len(block) // 2
            if progress and total_frames:
                progress(min(1.0, consumed / total_frames))
            if frames_in_window >= reset_frames:
                take(_loads(recognizer.FinalResult()), offset)
                offset += frames_in_window / self.sample_rate
                frames_in_window = 0
                recognizer = KaldiRecognizer(model, self.sample_rate)
                recognizer.SetWords(True)

        take(_loads(recognizer.FinalResult()), offset)
        if progress:
            progress(1.0)

        return EngineResult(segments=segments, engine=self.name, model=self.model_path.name)


def build_engine(model_path: Optional[Path] = None) -> VoskEngine:
    resolved = model_path or find_model()
    if resolved is None:
        raise EngineError(
            "No speech model found. Run `transcriber setup` to download one, "
            "or pass --model /path/to/model."
        )
    return VoskEngine(resolved)
