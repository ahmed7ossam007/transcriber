"""Attack-shaped tests for the local server.

These are written the way an attacker would use the endpoints, not the way the
browser does, because the browser is not the only client that can reach a port
on localhost.
"""

import http.client
import json
import threading

import pytest

import server

STATE = {}


@pytest.fixture()
def live_server(monkeypatch):
    """A real server on a random port, with the speech engine stubbed out."""
    monkeypatch.setattr(server.engine, "build_engine", lambda path=None: None)
    monkeypatch.setattr(server.audio, "probe", lambda path: server.audio.AudioInfo(1.0, "pcm", 16000, 1, path))
    monkeypatch.setattr(server.audio, "to_wav", lambda path: path)
    monkeypatch.setattr(server.JobQueue, "_process", lambda self, job: None)

    handler = type("BoundHandler", (server.Handler,), {"jobs": server.JobQueue(None)})
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.verbose = False
    STATE["httpd"] = httpd
    STATE["jobs"] = handler.jobs
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_port
    finally:
        httpd.shutdown()
        httpd.server_close()


def post(port, body, filename=None, origin=None, length=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/octet-stream"}
    if filename is not None:
        headers["X-Filename"] = filename
    if origin is not None:
        headers["Origin"] = origin
    if length is not None:
        headers["Content-Length"] = str(length)
        connection.putrequest("POST", "/api/jobs", skip_accept_encoding=True)
        for key, value in headers.items():
            connection.putheader(key, value)
        connection.endheaders()
        connection.send(b"RIFF0000")
    else:
        connection.request("POST", "/api/jobs", body=body, headers=headers)
    response = connection.getresponse()
    payload = response.read()
    connection.close()
    return response.status, payload


# -- name handling ---------------------------------------------------------


def test_traversal_name_is_reduced_to_a_bare_name():
    assert server.safe_filename("../../etc/passwd.wav") == "passwd.wav"
    assert server.safe_filename("..\\..\\windows\\evil.wav") == "evil.wav"
    assert server.safe_filename("/absolute/path/clip.mp3") == "clip.mp3"


def test_dot_only_names_are_rejected():
    assert server.safe_filename("..") == ""
    assert server.safe_filename(".") == ""
    assert server.safe_filename("") == ""


def test_url_encoded_traversal_is_decoded_then_stripped():
    assert server.safe_filename("%2e%2e%2f%2e%2e%2fetc%2fpasswd.wav") == "passwd.wav"


def test_control_characters_are_removed():
    assert "\x00" not in server.safe_filename("clip\x00.wav")
    assert server.safe_filename("cli\x01p.wav") == "clip.wav"


def test_long_names_are_capped():
    assert len(server.safe_filename("a" * 400 + ".wav")) <= server.MAX_NAME_LENGTH


# -- request handling ------------------------------------------------------


def test_traversal_upload_stays_inside_its_own_directory(live_server, tmp_path):
    status, body = post(live_server, b"RIFF0000", filename="../../../tmp/evil.wav")
    assert status == 201
    job_id = json.loads(body)["id"]
    job = STATE["jobs"].get(job_id)
    assert job is not None
    assert job.filename == "evil.wav"
    assert job.directory.name.startswith("transcriber-job-")
    assert (job.directory / "evil.wav").exists()
    assert not (tmp_path / "evil.wav").exists()


def test_cross_origin_upload_is_refused(live_server):
    status, _ = post(live_server, b"RIFF0000", filename="clip.wav", origin="https://evil.example")
    assert status == 403


def test_same_origin_upload_is_allowed(live_server):
    status, _ = post(live_server, b"RIFF0000", filename="clip.wav", origin=f"http://127.0.0.1:{live_server}")
    assert status == 201


def test_missing_name_is_refused(live_server):
    status, _ = post(live_server, b"RIFF0000", filename="../")
    assert status == 400


def test_unsupported_type_is_refused(live_server):
    status, _ = post(live_server, b"RIFF0000", filename="payload.php")
    assert status == 415


def test_oversized_body_is_refused_before_reading(live_server):
    status, _ = post(live_server, b"", filename="clip.wav", length=server.MAX_UPLOAD_BYTES + 1)
    assert status == 413


def test_empty_body_is_refused(live_server):
    status, _ = post(live_server, b"", filename="clip.wav")
    assert status == 400


def test_static_handler_has_no_traversal(live_server):
    connection = http.client.HTTPConnection("127.0.0.1", live_server, timeout=5)
    connection.request("GET", "/../../etc/passwd")
    response = connection.getresponse()
    assert response.status in (400, 404)
    connection.close()


def test_unknown_static_file_is_404(live_server):
    connection = http.client.HTTPConnection("127.0.0.1", live_server, timeout=5)
    connection.request("GET", "/etc/passwd")
    response = connection.getresponse()
    assert response.status == 404
    connection.close()


def test_job_ids_are_validated_before_lookup(live_server):
    connection = http.client.HTTPConnection("127.0.0.1", live_server, timeout=5)
    connection.request("GET", "/api/jobs/../../etc/passwd")
    response = connection.getresponse()
    assert response.status == 404
    connection.close()
