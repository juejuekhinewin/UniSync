"""Blocking ElevenLabs Scribe v2 client used inside a Huey worker."""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

import httpx

from app.config import Config


class ScribeError(Exception):
    def __init__(self, message: str, code: str = "scribe_error", retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def transcribe(path: Path, keyterms: list[str] | None = None,
               language_code: str | None = None) -> dict:
    if not Config.ELEVENLABS_API_KEY:
        raise ScribeError(
            "Transcription is not configured. Add ELEVENLABS_API_KEY and retry.",
            "config_error", False,
        )
    data = {
        "model_id": Config.ELEVENLABS_MODEL,
        "diarize": "true",
        "timestamps_granularity": "word",
    }
    terms = [str(x)[:120] for x in (keyterms or []) if str(x).strip()][:Config.EL_MAX_KEYTERMS]
    if terms:
        data["keyterms"] = json.dumps(terms)
    if language_code and language_code not in {"auto", "en"}:
        data["language_code"] = language_code

    last = "unknown error"
    for attempt in range(1, 4):
        try:
            with open(path, "rb") as audio, httpx.Client(
                timeout=httpx.Timeout(Config.EL_TIMEOUT_S, connect=30.0)
            ) as client:
                response = client.post(
                    "https://api.elevenlabs.io/v1/speech-to-text",
                    headers={"xi-api-key": Config.ELEVENLABS_API_KEY},
                    data=data,
                    files={"file": (path.name, audio, "audio/ogg")},
                )
        except httpx.TimeoutException:
            last = "request timed out"
            _wait(attempt)
            continue
        except httpx.HTTPError as exc:
            last = str(exc)
            _wait(attempt)
            continue
        if response.status_code == 401:
            raise ScribeError("The transcription service rejected its API key.", "auth", False)
        if response.status_code == 422:
            raise ScribeError("The transcription service could not read this audio.", "unreadable", False)
        if response.status_code == 429 or response.status_code >= 500:
            last = f"HTTP {response.status_code}"
            _wait(attempt)
            continue
        if response.status_code >= 400:
            raise ScribeError("The transcription service rejected this recording.", "bad_request", False)
        payload = response.json()
        if not str(payload.get("text") or "").strip():
            raise ScribeError("No speech was detected in this recording.", "no_speech", False)
        return payload
    raise ScribeError(f"The transcription service is temporarily unavailable ({last}).", "unreachable", True)


def _wait(attempt: int) -> None:
    time.sleep(min(20, 2 ** attempt + random.random()))
