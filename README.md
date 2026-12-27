# transcriber

Turn an audio or video file into organised text: paragraphs, subtitle cues, timestamps.
Everything runs on your machine — no account, no API key, no upload.

```console
$ transcriber transcribe interview.m4a
interview.m4a: 12:41, 2,184 words, 74.3s (10.2x realtime)
interview.txt
interview.srt
interview.md
```

## Why offline

Cloud transcription is easy to reach for and awkward to justify: the audio leaves your
machine, the price is per minute, and the service has to be up for you to work. This
uses [Vosk](https://alphacephei.com/vosk/) with a small Kaldi model, so it keeps working
on a plane, on a bad connection, or with a file you would rather not send anywhere.

## Requirements

- Python 3.9 or newer
- `ffmpeg` and `ffprobe` on `PATH` (any format is decoded to 16 kHz mono first)
- About 200 MB of disk for the model

## Install

```console
pip install -e .           # optional: only needed for the `transcriber` command
transcriber setup          # downloads the default English model (~40 MB)
transcriber doctor         # confirms ffmpeg, vosk and the model are all found
```

Without installing, every command also runs as `python cli.py ...`.

`setup` puts the model in `./models`. Set `TRANSCRIBER_MODEL` or pass `--model` to use
another one; any Vosk model directory works, including the larger and the non-English ones.

## Use it

Command line:

```console
transcriber transcribe memo.m4a                    # txt, srt and md next to the file
transcriber transcribe call.mp3 -o out -f srt,json # pick the formats
transcriber transcribe talk.mp4 --stdout           # print the transcript too
```

Browser:

```console
transcriber serve --open
```

Drop a file in, watch the progress bar, read the transcript, download any format. The
server binds to `127.0.0.1` and takes one job at a time.

## What it produces

| Format | Contents |
| --- | --- |
| `.txt` | Paragraphs, ready to read |
| `.srt` | Subtitle cues under six seconds and 84 characters, the usual reading limits |
| `.md` | Transcript plus a timestamp table |
| `.json` | Paragraphs and cues as data, for anything downstream |

## How it works

```
input ──ffmpeg──▶ 16 kHz mono PCM ──vosk──▶ words ──▶ sentences ──▶ paragraphs
                                                            └─────▶ subtitle cues
```

The engine emits a flat stream of words with start and end times. Everything a reader
wants is derived from the gaps between those words, and that shaping lives in
`segment.py` as pure functions, so it is tested without loading a model.

## Measured

On a 4-core laptop, the small English model transcribes at roughly **6–10× realtime**
(an 8-second clip in 1.3 s, a 12-minute file in about 75 s). Memory stays flat across a
long file because the recogniser is reset every five minutes and the timestamps are
shifted forward, rather than letting one recogniser hold an hour of history.

## Decisions worth knowing

- **16 kHz mono, always.** One conversion step means an MP3, a phone voice memo, a
  WhatsApp OGG and the audio track of an MP4 all take the same path afterwards.
- **One job at a time.** Transcription is CPU-bound. Running five uploads together makes
  all five slower and pushes the machine into swap; a queue keeps the promise that what
  you drop in will finish.
- **Raw body uploads.** The browser sends the file as the request body instead of a
  multipart form. Multipart parsing is a reliable source of bugs and the standard library
  module for it is deprecated, so the client does the trivial part instead.
- **Stdlib HTTP server.** No framework, no dependency to keep patched, and the whole
  server fits in one file you can read in five minutes.
- **Paragraphs break on words, not segments.** Engines happily emit a single segment
  several minutes long, and a paragraph that never breaks is worse than one that breaks
  mid-sentence.

## Limits

- The default model is English and small. Accuracy drops on heavy accents, crosstalk and
  phone-quality audio; a larger Vosk model helps and is a drop-in replacement.
- No speaker labels. Splitting speakers needs a diarisation model, which is a different
  job.
- No punctuation model. Sentence breaks come from pauses, so a fast talker gets longer
  sentences.
- Video is decoded for its audio track only.

## Tests

```console
pip install -e ".[dev]"
pytest
```

24 tests: text shaping, subtitle splitting, every output format, the CLI contract, and
the ffmpeg conversion path (skipped automatically when ffmpeg is absent).

![The browser interface](transcript.png)

## Security

This program opens a port on the machine it runs on, so the server is treated as
reachable by anything, not only by the page it ships.

- **Origin check.** Requests carrying an `Origin` that is not the app's own address are
  refused. Without that, any page the user visits could POST an upload to the local port:
  the browser would stop that page reading the reply, but the transcription would still
  happen. Preflight is answered only for allowed origins.
- **File names are hostile input.** `safe_filename()` decodes once, keeps only the final
  path component after stripping both separators, drops non-printable characters, rejects
  `.` and `..`, and caps the length. A name like `../../etc/passwd.wav` becomes
  `passwd.wav` and lands inside the job's own directory.
- **No shell.** ffmpeg and ffprobe are called with argument lists, never a shell string,
  so a file named `a;touch pwned.mp3` is just a file name. Verified end to end.
- **Upload limit is server-side.** The body size is checked from `Content-Length` before a
  single byte is read, and the declared length is what gets consumed.
- **Static files come from a whitelist**, not from the request path, so there is no
  directory traversal on `/`.
- **Job ids are validated** against a strict pattern before any lookup.
- **Per-job directories** are created with `mkdtemp` (0700) and deleted an hour after the
  job finishes; nothing is written outside them.
- **Binds to 127.0.0.1 by default.** `--host 0.0.0.0` exposes it to the network, and the
  program does not stop you, so only do it on a network you trust.

`test_security.py` holds 15 tests written the way an attacker would use the endpoints:
traversal names, URL-encoded traversal, control characters, cross-origin upload, missing
and unusable names, wrong file types, an oversized declared body, an empty body, static
traversal, unknown files and invalid job ids.

Not tested here: a hostile local user with the same account can read the temp directory
while a job runs, and there is no authentication because there is no notion of users.

## Layout

| Path | Contents |
| --- | --- |
| `cli.py` | Argument parsing, the four commands, progress output |
| `audio.py` | ffprobe metadata, ffmpeg conversion, frame streaming |
| `engine.py` | Model discovery and the Vosk recogniser |
| `segment.py` | Words → sentences → paragraphs → cues |
| `export.py` | txt, srt, vtt, md, json writers |
| `server.py` | Local HTTP server, job queue, worker |
| `index.html`, `app.js`, `styles.css` | The browser interface |
| `test_transcriber.py` | The test suite |
