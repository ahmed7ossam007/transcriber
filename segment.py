"""Word, segment and cue shaping.

The speech engine emits one flat stream of words with start and end times.
Everything a reader actually wants -- sentences, paragraphs, subtitle cues --
is derived from the gaps between those words, so the rules live in this module
and nowhere else. Keeping them pure functions makes them cheap to test without
loading a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Sequence

# A pause at least this long reads as a sentence boundary.
SENTENCE_GAP = 0.55
# A pause at least this long reads as a paragraph boundary.
PARAGRAPH_GAP = 1.10
# Longest a paragraph may get before it is split on a word boundary.
PARAGRAPH_CHARS = 480
# Subtitle reading limits, roughly the BBC/Netflix guidance.
CUE_MAX_CHARS = 84
CUE_MAX_SECONDS = 6.0


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    confidence: float = 1.0


@dataclass(frozen=True)
class Segment:
    """A run of words the engine reported as one utterance."""

    start: float
    end: float
    text: str
    words: tuple = ()

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def words_from_result(result: dict) -> List[Word]:
    """Convert one engine result into words, tolerating missing timings."""
    words = []
    for item in result.get("result", []):
        text = str(item.get("word", "")).strip()
        if not text:
            continue
        start = float(item.get("start", 0.0))
        end = float(item.get("end", start))
        confidence = float(item.get("conf", 1.0))
        words.append(Word(text=text, start=start, end=max(end, start), confidence=confidence))
    return words


def segment_from_words(words: Sequence[Word]) -> Segment:
    if not words:
        return Segment(start=0.0, end=0.0, text="")
    return Segment(
        start=words[0].start,
        end=words[-1].end,
        text=" ".join(word.text for word in words),
        words=tuple(words),
    )


def _capitalise(text: str) -> str:
    if not text:
        return text
    return text[0].upper() + text[1:]


def _capitalised(words: Sequence[Word]) -> Segment:
    """Build a segment whose first word is capitalised, words and all."""
    if not words:
        return Segment(0.0, 0.0, "")
    head = Word(_capitalise(words[0].text), words[0].start, words[0].end, words[0].confidence)
    return segment_from_words([head, *words[1:]])


def sentences(segments: Iterable[Segment], gap: float = SENTENCE_GAP) -> List[Segment]:
    """Merge engine segments into sentences.

    Engines break on silence, not on grammar, so a single sentence can arrive as
    three segments and two sentences can arrive as one. Joining on short gaps and
    capitalising the result gives text that is pleasant to read even though the
    engine knows nothing about punctuation.
    """
    merged: List[Segment] = []
    buffer: List[Word] = []

    def flush() -> None:
        if not buffer:
            return
        merged.append(_capitalised(buffer))
        buffer.clear()

    previous_end = None
    for segment in segments:
        if previous_end is not None and segment.start - previous_end >= gap:
            flush()
        buffer.extend(segment.words or (Word(segment.text, segment.start, segment.end),))
        previous_end = segment.end
    flush()
    return merged


def paragraphs(
    segments: Sequence[Segment],
    gap: float = PARAGRAPH_GAP,
    max_chars: int = PARAGRAPH_CHARS,
) -> List[str]:
    """Group sentences into readable paragraphs.

    Works on words rather than whole segments: an engine can emit a single
    segment several minutes long, and a paragraph that never breaks is worse
    than one that breaks mid-sentence.
    """
    blocks: List[str] = []
    current: List[str] = []
    length = 0
    previous_end = None

    def flush() -> None:
        nonlocal length
        if current:
            blocks.append(" ".join(current))
        current.clear()
        length = 0

    for segment in segments:
        words = segment.words or (Word(segment.text, segment.start, segment.end),)
        for word in words:
            if not word.text:
                continue
            if current and previous_end is not None and word.start - previous_end >= gap:
                flush()
            if current and length + len(word.text) + 1 > max_chars:
                flush()
            current.append(word.text)
            length += len(word.text) + 1
            previous_end = word.end

    flush()
    return blocks


def cues(
    segments: Sequence[Segment],
    max_chars: int = CUE_MAX_CHARS,
    max_seconds: float = CUE_MAX_SECONDS,
) -> List[Segment]:
    """Re-cut sentences into subtitle cues that respect reading speed and length."""
    output: List[Segment] = []

    for segment in segments:
        words = list(segment.words) or [Word(segment.text, segment.start, segment.end)]
        chunk: List[Word] = []
        for word in words:
            if not chunk:
                chunk.append(word)
                continue
            span = word.end - chunk[0].start
            width = sum(len(w.text) + 1 for w in chunk) + len(word.text)
            if span > max_seconds or width > max_chars:
                output.append(_capitalised(chunk))
                chunk = [word]
            else:
                chunk.append(word)
        if chunk:
            output.append(_capitalised(chunk))

    return output


def plain_text(blocks: Sequence[str]) -> str:
    return "\n\n".join(block.strip() for block in blocks if block.strip())
