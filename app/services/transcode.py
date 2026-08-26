"""ffmpeg wrapper: probe, then downmix to what ASR actually needs.

A 90-minute lecture goes from ~1 GB to ~16 MB at mono/16 kHz/24 kbps Opus with
no accuracy cost, because ASR discards everything above 8 kHz anyway. That
reduction is what makes uploading to a transcription API affordable.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.services.storage import new_tmp

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

PROBE_TIMEOUT_S = 120
TRANSCODE_TIMEOUT_S = 30 * 60


class MediaError(Exception):
    """Raised with a message intended for the end user, not a stack trace."""

    def __init__(self, message: str, code: str = "media_error"):
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class Probe:
    duration_s: float
    has_audio: bool
    has_video: bool
    mime_hint: str | None
    format_name: str | None


def probe(path: Path) -> Probe:
    """Inspect a file with ffprobe. Never trusts the extension or filename."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        raise MediaError("The file is empty or could not be read.", "empty_file")

    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, timeout=PROBE_TIMEOUT_S, check=False,
        )
    except subprocess.TimeoutExpired:
        raise MediaError("Reading the file timed out. It may be corrupt.", "probe_timeout")

    if out.returncode != 0:
        raise MediaError(
            "This file could not be read as audio or video. It may be corrupt, "
            "or in a format we do not support.", "unreadable",
        )

    try:
        data = json.loads(out.stdout or b"{}")
    except json.JSONDecodeError:
        raise MediaError("This file could not be read as audio or video.", "unreadable")

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    has_video = any(s.get("codec_type") == "video" for s in streams)

    duration = 0.0
    for candidate in (fmt.get("duration"), *(s.get("duration") for s in streams)):
        try:
            duration = max(duration, float(candidate))
        except (TypeError, ValueError):
            continue

    if not has_audio:
        raise MediaError(
            "This file has no audio track, so there is nothing to transcribe.", "no_audio"
        )

    return Probe(
        duration_s=duration,
        has_audio=has_audio,
        has_video=has_video,
        mime_hint=None,
        format_name=fmt.get("format_name"),
    )


def to_opus(src: Path, dest: Path | None = None) -> Path:
    """Downmix to mono 16 kHz Opus @ 24 kbps — exactly what Scribe consumes."""
    src = Path(src)
    dest = Path(dest) if dest else new_tmp(".opus")
    cmd = [
        FFMPEG, "-nostdin", "-i", str(src),
        "-vn",                 # drop video entirely
        "-ac", "1",            # mono
        "-ar", "16000",        # 16 kHz
        "-c:a", "libopus",
        "-b:a", "24k",
        "-y", str(dest),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=TRANSCODE_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        dest.unlink(missing_ok=True)
        raise MediaError("Audio conversion took too long and was stopped.", "transcode_timeout")

    if out.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
        dest.unlink(missing_ok=True)
        tail = (out.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        detail = tail[-1] if tail else "unknown error"
        if "drm" in detail.lower() or "protected" in detail.lower():
            raise MediaError("This file is DRM-protected and cannot be processed.", "drm")
        raise MediaError(f"Audio conversion failed: {detail}", "transcode_failed")
    return dest


def extract_clip(src: Path, start_ms: int, duration_ms: int = 5000) -> Path:
    """A short sample used by the speaker-naming UI.

    ``-ss`` before ``-i`` seeks by keyframe without decoding the whole file,
    which is the difference between instant and minutes on a long recording.
    """
    dest = new_tmp(".mp3")
    cmd = [
        FFMPEG, "-nostdin",
        "-ss", f"{max(0, start_ms) / 1000:.3f}",
        "-i", str(src),
        "-t", f"{duration_ms / 1000:.3f}",
        "-ac", "1", "-ar", "22050", "-b:a", "64k",
        "-y", str(dest),
    ]
    out = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
    if out.returncode != 0 or not dest.exists():
        dest.unlink(missing_ok=True)
        raise MediaError("Could not extract an audio sample.", "clip_failed")
    return dest
