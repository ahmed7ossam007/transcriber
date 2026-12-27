"""Local web interface.

One HTTP server, one worker thread, one job at a time. That is deliberate:
transcription is CPU-bound, so accepting five uploads and running them together
only makes all five slower and pushes the machine into swap. A queue keeps the
promise that whatever you drop in will finish.

The browser sends the raw file body rather than a multipart form. Parsing
multipart by hand is a source of subtle bugs and the standard library module for
it is deprecated, so the client does the trivial part instead.
"""

from __future__ import annotations

import json
import mimetypes
import queue
import re
import shutil
import tempfile
import threading
import time
import uuid
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import unquote

import audio, engine, export
from segment import cues, paragraphs, sentences

WEB_ROOT = Path(__file__).resolve().parent
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/styles.css": "styles.css",
    "/favicon.svg": "favicon.svg",
}
MAX_UPLOAD_BYTES = 300 * 1024 * 1024
JOB_TTL_SECONDS = 60 * 60
JOB_ID = re.compile(r"^[0-9a-f]{12}$")
MAX_NAME_LENGTH = 120


def safe_filename(raw: str) -> str:
    """Reduce a client-supplied name to a bare, printable file name.

    The browser is not the only thing that can talk to this server, so the name
    is treated as hostile input: it is URL-decoded once, both separators are
    stripped down to the final component, control characters are removed, and
    dot-only names are rejected rather than allowed to resolve to a directory.
    """
    name = unquote(raw or "")
    name = name.replace("\\", "/").split("/")[-1]
    name = "".join(character for character in name if character.isprintable())
    name = name.strip().strip(".")
    if not name:
        return ""
    return name[:MAX_NAME_LENGTH]


@dataclass
class Job:
    identifier: str
    filename: str
    directory: Path
    state: str = "queued"
    progress: float = 0.0
    error: Optional[str] = None
    created: float = field(default_factory=time.time)
    finished: Optional[float] = None
    meta: Dict[str, object] = field(default_factory=dict)
    outputs: Dict[str, Path] = field(default_factory=dict)


class JobQueue:
    def __init__(self, model_path: Optional[str] = None) -> None:
        self.model_path = model_path
        self.jobs: Dict[str, Job] = {}
        self.lock = threading.Lock()
        self.pending: "queue.Queue[str]" = queue.Queue()
        self.worker = threading.Thread(target=self._run, name="transcriber-worker", daemon=True)
        self.worker.start()

    def submit(self, filename: str, payload: Path) -> Job:
        job = Job(
            identifier=uuid.uuid4().hex[:12],
            filename=filename,
            directory=payload.parent,
        )
        with self.lock:
            self.jobs[job.identifier] = job
        self.pending.put(job.identifier)
        return job

    def get(self, identifier: str) -> Optional[Job]:
        with self.lock:
            return self.jobs.get(identifier)

    def _update(self, job: Job, **changes: object) -> None:
        with self.lock:
            for key, value in changes.items():
                setattr(job, key, value)

    def _run(self) -> None:
        while True:
            identifier = self.pending.get()
            job = self.get(identifier)
            if job is None:
                continue
            try:
                self._process(job)
            except Exception as exc:  # keep the worker alive whatever happens
                self._update(job, state="error", error=str(exc), finished=time.time())
            finally:
                self._collect()

    def _process(self, job: Job) -> None:
        self._update(job, state="working", progress=0.02)
        source = job.directory / job.filename
        info = audio.probe(source)
        wav_path = audio.to_wav(source)
        try:
            recogniser = engine.build_engine(Path(self.model_path) if self.model_path else None)
            result = recogniser.transcribe(wav_path, lambda value: self._update(job, progress=0.05 + value * 0.9))
        finally:
            Path(wav_path).unlink(missing_ok=True)

        shaped = sentences(result.segments)
        blocks = paragraphs(shaped)
        cue_list = cues(shaped)
        meta = {
            "source": job.filename,
            "duration": info.readable_duration,
            "duration_seconds": round(info.duration, 2),
            "engine": result.engine,
            "model": result.model,
            "words": sum(len(segment.words) for segment in shaped),
        }

        outputs = {
            "txt": export.to_text(blocks),
            "srt": export.to_srt(cue_list),
            "md": export.to_markdown(blocks, cue_list, Path(job.filename).stem, meta),
            "json": export.to_json(blocks, cue_list, meta),
        }
        paths = {}
        for kind, payload in outputs.items():
            path = job.directory / f"{Path(job.filename).stem}.{kind}"
            path.write_text(payload, encoding="utf-8")
            paths[kind] = path

        self._update(job, state="done", progress=1.0, meta=meta, outputs=paths, finished=time.time())

    def _collect(self) -> None:
        """Drop finished jobs once their results have been sitting long enough."""
        cutoff = time.time() - JOB_TTL_SECONDS
        with self.lock:
            stale = [
                job for job in self.jobs.values()
                if job.finished and job.finished < cutoff
            ]
            for job in stale:
                self.jobs.pop(job.identifier, None)
        for job in stale:
            shutil.rmtree(job.directory, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "transcriber"
    jobs: JobQueue

    def log_message(self, fmt: str, *args) -> None:  # quieter default logging
        if self.server.verbose:  # type: ignore[attr-defined]
            super().log_message(fmt, *args)

    # -- helpers ---------------------------------------------------------

    def _json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    def _origin_allowed(self) -> bool:
        """Reject browser requests from other origins.

        Without this, any page the user visits could POST to the local server:
        the browser stops that page from reading the reply, but the upload and
        the transcription would still happen.
        """
        origin = self.headers.get("Origin")
        if origin is None:
            return True  # curl, the CLI and the tests do not send one
        port = self.server.server_port
        return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def do_OPTIONS(self) -> None:
        if not self._origin_allowed():
            self._error(HTTPStatus.FORBIDDEN, "origin not allowed")
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", "*"))
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def _static(self, name: str) -> None:
        path = (WEB_ROOT / name).resolve()
        if not path.is_file() or WEB_ROOT not in path.parents:
            self._error(HTTPStatus.NOT_FOUND, "not found")
            return
        body = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # -- routes ----------------------------------------------------------

    def do_GET(self) -> None:
        if not self._origin_allowed():
            self._error(HTTPStatus.FORBIDDEN, "origin not allowed")
            return
        path = self.path.split("?", 1)[0]
        if path in STATIC_FILES:
            self._static(STATIC_FILES[path])
            return

        match = re.fullmatch(r"/api/jobs/([0-9a-f]{12})", path)
        if match:
            job = self.jobs.get(match.group(1))
            if job is None:
                self._error(HTTPStatus.NOT_FOUND, "job not found")
                return
            self._json({
                "id": job.identifier,
                "filename": job.filename,
                "state": job.state,
                "progress": round(job.progress, 3),
                "error": job.error,
                "meta": job.meta,
                "formats": sorted(job.outputs),
            })
            return

        match = re.fullmatch(r"/api/jobs/([0-9a-f]{12})/(txt|srt|md|json)", path)
        if match:
            job = self.jobs.get(match.group(1))
            kind = match.group(2)
            if job is None or kind not in job.outputs:
                self._error(HTTPStatus.NOT_FOUND, "result not ready")
                return
            payload = job.outputs[kind].read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{Path(job.filename).stem}.{kind}"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self._error(HTTPStatus.NOT_FOUND, "not found")

    def do_POST(self) -> None:
        if not self._origin_allowed():
            self._error(HTTPStatus.FORBIDDEN, "origin not allowed")
            return
        if self.path.split("?", 1)[0] != "/api/jobs":
            self._error(HTTPStatus.NOT_FOUND, "not found")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "bad Content-Length")
            return
        if length <= 0:
            self._error(HTTPStatus.BAD_REQUEST, "empty upload")
            return
        if length > MAX_UPLOAD_BYTES:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "file is larger than 300 MB")
            return

        filename = safe_filename(self.headers.get("X-Filename") or "")
        if not filename:
            self._error(HTTPStatus.BAD_REQUEST, "missing or unusable file name")
            return
        if not audio.is_probably_audio(Path(filename)):
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, f"unsupported file type: {Path(filename).suffix or 'none'}")
            return

        directory = Path(tempfile.mkdtemp(prefix="transcriber-job-"))
        destination = directory / filename
        remaining = length
        with destination.open("wb") as handle:
            while remaining > 0:
                block = self.rfile.read(min(1 << 20, remaining))
                if not block:
                    break
                handle.write(block)
                remaining -= len(block)

        job = self.jobs.submit(filename, destination)
        self._json({"id": job.identifier, "state": job.state}, HTTPStatus.CREATED)


def serve(host: str = "127.0.0.1", port: int = 8765, model_path: Optional[str] = None,
          open_browser: bool = False, verbose: bool = False) -> None:
    handler = type("BoundHandler", (Handler,), {"jobs": JobQueue(model_path)})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.verbose = verbose  # type: ignore[attr-defined]
    address = f"http://{host}:{port}"
    print(f"transcriber is running at {address}  (ctrl-c to stop)")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(address)).start()
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
