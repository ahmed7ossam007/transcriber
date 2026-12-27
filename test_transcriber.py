from segment import Word, cues, paragraphs, segment_from_words, sentences


def word(text, start, end, confidence=0.9):
    return Word(text=text, start=start, end=end, confidence=confidence)


def segment(text, start, end):
    pieces = text.split()
    step = (end - start) / max(1, len(pieces))
    words = [
        word(piece, start + index * step, start + (index + 1) * step)
        for index, piece in enumerate(pieces)
    ]
    return segment_from_words(words)


def test_sentences_join_short_gaps():
    parts = [segment("the meeting is", 0.0, 1.0), segment("on tuesday", 1.2, 2.0)]
    assert [item.text for item in sentences(parts)] == ["The meeting is on tuesday"]


def test_sentences_break_on_long_pause():
    parts = [segment("first point", 0.0, 1.0), segment("second point", 2.4, 3.2)]
    assert [item.text for item in sentences(parts)] == ["First point", "Second point"]


def test_paragraphs_break_on_pause_and_length():
    parts = sentences([
        segment("alpha beta gamma", 0.0, 1.0),
        segment("delta epsilon", 1.1, 2.0),
        segment("zeta eta theta", 4.0, 5.0),
    ])
    blocks = paragraphs(parts, gap=1.1, max_chars=60)
    assert len(blocks) == 2
    assert blocks[0].startswith("Alpha")


def test_paragraphs_respect_max_chars():
    parts = sentences([segment("word " * 40, 0.0, 20.0)])
    blocks = paragraphs(parts, max_chars=60)
    assert all(len(block) <= 80 for block in blocks)


def test_cues_split_on_duration():
    long = " ".join(["token"] * 30)
    parts = sentences([segment(long, 0.0, 30.0)])
    produced = cues(parts, max_chars=200, max_seconds=5.0)
    assert len(produced) > 1
    assert all(item.duration <= 5.5 for item in produced)


def test_cues_split_on_length():
    long = " ".join(["token"] * 30)
    parts = sentences([segment(long, 0.0, 30.0)])
    produced = cues(parts, max_chars=40, max_seconds=60.0)
    assert len(produced) > 1
    assert all(len(item.text) <= 45 for item in produced)


def test_empty_input_is_harmless():
    assert sentences([]) == []
    assert paragraphs([]) == []
    assert cues([]) == []



import export
from segment import Word, segment_from_words


def make(start, end, text):
    words = [Word(piece, start, end, 0.9) for piece in text.split()]
    return segment_from_words(words)


def test_timestamp_rounds_to_milliseconds():
    assert export.timestamp(0) == "00:00:00,000"
    assert export.timestamp(1.5) == "00:00:01,500"
    assert export.timestamp(3661.042) == "01:01:01,042"


def test_timestamp_never_goes_negative():
    assert export.timestamp(-3) == "00:00:00,000"


def test_clock_shortens_under_an_hour():
    assert export.clock(65) == "01:05"
    assert export.clock(3665) == "1:01:05"


def test_srt_numbers_cues_from_one():
    payload = export.to_srt([make(0.0, 1.0, "hello there"), make(1.0, 2.5, "second line")])
    lines = payload.splitlines()
    assert lines[0] == "1"
    assert lines[1] == "00:00:00,000 --> 00:00:01,000"
    assert lines[2] == "hello there"
    assert "2" in lines[4]


def test_vtt_header_and_separator():
    payload = export.to_vtt([make(0.0, 1.0, "hello")])
    assert payload.startswith("WEBVTT")
    assert "-->" in payload
    assert "00:00:00.000" in payload


def test_markdown_has_both_sections():
    payload = export.to_markdown(["One paragraph."], [make(0.0, 1.0, "One paragraph.")], "Memo", {"source": "memo.m4a"})
    assert "# Memo" in payload
    assert "## Transcript" in payload
    assert "## Timestamps" in payload
    assert "memo.m4a" in payload


def test_markdown_escapes_pipes_in_table():
    payload = export.to_markdown(["a | b"], [make(0.0, 1.0, "a | b")], "T", {})
    assert "a \\| b" in payload


def test_text_joins_paragraphs_with_blank_line():
    assert export.to_text(["one", "two"]) == "one\n\ntwo\n"



import pathlib
import subprocess
import sys

import cli


ROOT = pathlib.Path(__file__).resolve().parent


def run(*arguments):
    return subprocess.run(
        [sys.executable, str(ROOT / "cli.py"), *arguments],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )


def test_missing_file_reports_clean_error(tmp_path):
    result = run("transcribe", str(tmp_path / "nope.mp3"), "-q")
    assert result.returncode == 2
    assert "does not exist" in result.stderr


def test_unsupported_extension_is_rejected(tmp_path):
    document = tmp_path / "notes.txt"
    document.write_text("hello")
    result = run("transcribe", str(document), "-q")
    assert result.returncode == 2
    assert "not a supported" in result.stderr


def test_doctor_reports_missing_pieces():
    result = run("doctor")
    assert "ffmpeg" in result.stdout
    assert "model" in result.stdout


def test_parser_defaults():
    parser = cli.build_parser()
    args = parser.parse_args(["transcribe", "clip.mp3"])
    assert args.format == "txt,srt,md"
    assert args.output is None


def test_version_flag():
    result = run("--version")
    assert result.returncode == 0
    assert "transcriber" in result.stdout



import shutil
import subprocess

import pytest

import audio

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg is not installed",
)


@pytest.fixture()
def tone(tmp_path):
    target = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=2", "-ac", "2", "-ar", "44100", str(target)],
        check=True,
    )
    return target


def test_probe_reads_duration(tone):
    info = audio.probe(tone)
    assert 1.8 < info.duration < 2.2
    assert info.channels == 2


def test_conversion_produces_mono_16k(tone):
    converted = audio.to_wav(tone)
    try:
        info = audio.probe(converted)
        assert info.sample_rate == audio.SAMPLE_RATE
        assert info.channels == 1
    finally:
        converted.unlink(missing_ok=True)


def test_frames_are_quarter_second_blocks(tone):
    converted = audio.to_wav(tone)
    try:
        blocks = list(audio.frames(converted))
        assert blocks
        assert len(blocks[0]) == 8000
        assert audio.chunk_count(converted) == len(blocks)
    finally:
        converted.unlink(missing_ok=True)


def test_missing_file_raises(tmp_path):
    with pytest.raises(audio.AudioError):
        audio.probe(tmp_path / "absent.wav")
