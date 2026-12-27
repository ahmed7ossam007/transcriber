"""Command line interface.

    transcriber setup                      download the default model
    transcriber doctor                     check ffmpeg, vosk and the model
    transcriber transcribe memo.m4a        write memo.txt, memo.srt, memo.md
    transcriber serve                      open the local web interface
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import audio, engine, export
from segment import cues, paragraphs, sentences

__version__ = "1.2.0"

FORMATS = ("txt", "srt", "md", "json")


def _progress_printer(label: str):
    last = -1

    def report(fraction: float) -> None:
        nonlocal last
        percent = int(fraction * 100)
        if percent == last:
            return
        last = percent
        bar = "#" * (percent // 4)
        print(f"\r{label} [{bar:<25}] {percent:3d}%", end="", file=sys.stderr, flush=True)

    return report


def cmd_setup(args: argparse.Namespace) -> int:
    destination = Path(args.dir).expanduser()
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / engine.DEFAULT_MODEL_NAME
    if target.exists():
        print(f"Model already present: {target}")
        return 0

    print(f"Downloading {engine.DEFAULT_MODEL_NAME} (about 40 MB) ...", file=sys.stderr)
    archive = Path(tempfile.mkstemp(suffix=".zip")[1])
    try:
        with urllib.request.urlopen(engine.MODEL_URL, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0)
            seen = 0
            with archive.open("wb") as handle:
                while True:
                    block = response.read(1 << 16)
                    if not block:
                        break
                    handle.write(block)
                    seen += len(block)
                    if total:
                        _progress_printer("model")(seen / total)
        print("", file=sys.stderr)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(destination)
    finally:
        archive.unlink(missing_ok=True)

    print(f"Model ready: {target}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    rows = []
    rows.append(("ffmpeg", "ok" if shutil.which("ffmpeg") else "missing - install ffmpeg"))
    try:
        import vosk  # noqa: F401

        rows.append(("vosk package", "ok"))
    except ImportError:
        rows.append(("vosk package", "missing - run: pip install vosk"))

    model = engine.find_model(args.model)
    rows.append(("model", str(model) if model else "missing - run: transcriber setup"))

    width = max(len(name) for name, _ in rows)
    for name, value in rows:
        print(f"{name.ljust(width)}  {value}")

    ready = all(value == "ok" or not value.startswith("missing") for _, value in rows)
    return 0 if ready and model else 1


def cmd_transcribe(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    if not source.exists():
        print(f"error: {source} does not exist", file=sys.stderr)
        return 2
    if not audio.is_probably_audio(source):
        print(f"error: {source.suffix or 'file'} is not a supported audio or video type", file=sys.stderr)
        return 2

    try:
        info = audio.probe(source)
    except audio.AudioError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    engine_instance = None
    try:
        engine_instance = engine.build_engine(Path(args.model) if args.model else None)
    except engine.EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    started = time.monotonic()
    wav_path = None
    try:
        wav_path = audio.to_wav(source)
        progress = None if args.quiet else _progress_printer("transcribing")
        result = engine_instance.transcribe(wav_path, progress)
        if progress:
            print("", file=sys.stderr)
    except audio.AudioError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        if wav_path:
            Path(wav_path).unlink(missing_ok=True)

    elapsed = time.monotonic() - started
    shaped = sentences(result.segments)
    blocks = paragraphs(shaped)
    cue_list = cues(shaped)

    meta = {
        "source": source.name,
        "duration": info.readable_duration,
        "engine": result.engine,
        "model": result.model,
    }

    wanted = [item.strip() for item in args.format.split(",") if item.strip()]
    unknown = [item for item in wanted if item not in FORMATS]
    if unknown:
        print(f"error: unknown format(s): {', '.join(unknown)}", file=sys.stderr)
        return 2

    out_dir = Path(args.output).expanduser() if args.output else source.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    written = []
    for kind in wanted:
        path = out_dir / f"{source.stem}.{kind}"
        if kind == "txt":
            payload = export.to_text(blocks)
        elif kind == "srt":
            payload = export.to_srt(cue_list)
        elif kind == "md":
            payload = export.to_markdown(blocks, cue_list, source.stem.replace("_", " ").title(), meta)
        else:
            payload = export.to_json(blocks, cue_list, meta)
        path.write_text(payload, encoding="utf-8")
        written.append(path)

    if args.stdout:
        print(export.to_text(blocks))

    if args.json:
        import json

        print(json.dumps(
            {
                "source": str(source),
                "duration_seconds": round(info.duration, 2),
                "elapsed_seconds": round(elapsed, 2),
                "words": sum(len(segment.words) for segment in shaped),
                "files": [str(path) for path in written],
            },
            indent=2,
        ))
    elif not args.quiet:
        words = sum(len(segment.words) for segment in shaped)
        speed = info.duration / elapsed if elapsed > 0 else 0
        print(
            f"{source.name}: {info.readable_duration}, {words} words, "
            f"{elapsed:.1f}s ({speed:.1f}x realtime)",
            file=sys.stderr,
        )
        for path in written:
            print(path)

    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    try:
        serve(host=args.host, port=args.port, model_path=args.model, open_browser=args.open)
    except KeyboardInterrupt:
        print("", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="transcriber",
        description="Turn audio and video files into organised text, offline.",
    )
    parser.add_argument("--version", action="version", version=f"transcriber {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    transcribe = sub.add_parser("transcribe", help="transcribe one file")
    transcribe.add_argument("input", help="audio or video file")
    transcribe.add_argument("-o", "--output", help="output directory (default: next to the input)")
    transcribe.add_argument("-f", "--format", default="txt,srt,md", help=f"comma separated: {', '.join(FORMATS)}")
    transcribe.add_argument("-m", "--model", help="path to a model directory")
    transcribe.add_argument("--stdout", action="store_true", help="also print the transcript")
    transcribe.add_argument("--json", action="store_true", help="machine readable summary")
    transcribe.add_argument("-q", "--quiet", action="store_true", help="no progress output")
    transcribe.set_defaults(func=cmd_transcribe)

    server = sub.add_parser("serve", help="run the local web interface")
    server.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    server.add_argument("--port", type=int, default=8765)
    server.add_argument("-m", "--model", help="path to a model directory")
    server.add_argument("--open", action="store_true", help="open the browser on start")
    server.set_defaults(func=cmd_serve)

    setup = sub.add_parser("setup", help="download the default speech model")
    setup.add_argument("--dir", default="models", help="where to put the model (default: ./models)")
    setup.set_defaults(func=cmd_setup)

    doctor = sub.add_parser("doctor", help="check that everything is in place")
    doctor.add_argument("-m", "--model", help="path to a model directory")
    doctor.set_defaults(func=cmd_doctor)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
