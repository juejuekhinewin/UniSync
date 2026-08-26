"""Resumable ingest pipeline. External calls happen between short DB commits."""
from __future__ import annotations

import json
import logging

from app.extensions import db, huey
from app.models import Origin, Retention, Source, SourceKind, SourceState, User, utcnow
from app.services import generate, persist, segments, storage, transcode, youtube
from app.services.deepseek import LLMError
from app.services.scribe import ScribeError

log = logging.getLogger(__name__)


@huey.task(retries=1, retry_delay=30, context=True)
def process_source(source_id: int, task=None) -> None:
    from app import create_app

    app = create_app()
    with app.app_context():
        source = db.session.get(Source, source_id)
        if source is None or source.state == SourceState.READY:
            return
        try:
            if source.external_id:
                _youtube(source)
            else:
                _uploaded(source)
            _generate(source)
            source.state, source.pct, source.ready_at = SourceState.READY, 100, utcnow()
            source.error = source.error_code = None
            _apply_retention(source)
            db.session.commit()
            try:
                from app.services.push import send_ready
                send_ready(source)
            except Exception:  # push must never turn a successful source into an error
                log.exception("Ready notification failed for source %s", source.id)
        except (youtube.YouTubeError, transcode.MediaError, ScribeError, LLMError) as exc:
            db.session.rollback()
            source = db.session.get(Source, source_id)
            if source is None:
                return
            source.state, source.pct = SourceState.ERROR, 0
            source.error = str(exc)
            source.error_code = getattr(exc, "code", "processing_error")
            source.retryable = getattr(exc, "retryable", True)
            _refund(source)
            db.session.commit()
            log.warning("Source %s failed: %s", source_id, exc)
        except Exception as exc:  # noqa: BLE001
            db.session.rollback()
            log.exception("Source %s crashed", source_id)
            source = db.session.get(Source, source_id)
            if source is None:
                return
            source.state, source.pct = SourceState.ERROR, 0
            source.error = "Processing stopped unexpectedly. You can safely retry it."
            source.error_code, source.retryable = "worker_error", True
            _refund(source)
            db.session.commit()


def _stage(source: Source, state: str, pct: int) -> None:
    source.state, source.pct = state, pct
    if source.started_at is None:
        source.started_at = utcnow()
    db.session.commit()


def _youtube(source: Source) -> None:
    if source.kind != SourceKind.LECTURE:
        raise youtube.YouTubeError(
            "YouTube links are available only for lectures.", "wrong_source_kind", False,
        )
    _stage(source, SourceState.DOWNLOADING, 8)
    url = f"https://www.youtube.com/watch?v={source.external_id}"
    info = youtube.fetch_info(url)
    source.title, source.duration_s = info.title, info.duration_s
    source.thumbnail_path = info.thumbnail
    db.session.commit()
    caption = youtube.fetch_captions(info, source.lang or "en")
    if caption:
        source.origin = Origin.YOUTUBE_CAPTIONS
        result = segments.captions_to_segments(caption.cues)
        persist.transcript(source, result, lang=caption.lang)
        user = db.session.get(User, source.user_id)
        user.minutes_saved += info.duration_s / 60
        db.session.commit()
        return

    source.origin = Origin.YOUTUBE_ASR
    minutes = info.duration_s / 60
    user = db.session.get(User, source.user_id)
    if minutes > user.minutes_remaining:
        raise ScribeError(
            f"This lecture needs {minutes:.0f} transcription minutes, "
            f"but only {user.minutes_remaining:.0f} remain.",
            "quota", False,
        )
    source.minutes_charged = minutes
    user.minutes_used += minutes
    db.session.commit()
    downloaded = youtube.download_audio(url, source.external_id)
    _transcribe_file(source, downloaded)


def _uploaded(source: Source) -> None:
    if source.raw_words_json and source.segments:
        return
    path = storage.media_path(source.digest)
    _transcribe_file(source, path)


def _transcribe_file(source: Source, path) -> None:
    _stage(source, SourceState.TRANSCODING, 25)
    opus_tmp = transcode.to_opus(path)
    stored = storage.store_file(opus_tmp, kind="audio", suffix=".opus")
    source.audio_digest = stored.digest
    storage.acquire(stored.digest, "audio", stored.bytes)
    db.session.commit()
    _stage(source, SourceState.TRANSCRIBING, 45)
    keyterms = json.loads(source.keyterms_json or "[]")
    payload = __import__("app.services.scribe", fromlist=["transcribe"]).transcribe(
        stored.path, keyterms, source.lang
    )
    result = segments.words_to_segments(
        payload.get("words") or [], payload.get("language_code"),
        float(payload.get("audio_duration_secs") or source.duration_s),
    )
    persist.transcript(
        source, result, raw_words=payload,
        lang=payload.get("language_code"),
        lang_confidence=payload.get("language_probability"),
    )


def _generate(source: Source) -> None:
    _stage(source, SourceState.GENERATING, 72)
    duration_ms = int(source.duration_s * 1000)
    if source.kind == SourceKind.MEETING:
        labels = {s.label for s in source.speakers}
        names = {s.label: s.display_name for s in source.speakers}
        artifacts, result = generate.generate_meeting(
            source.segments, source.title, duration_ms, labels, names
        )
        persist.meeting(source, artifacts, result.raw)
    else:
        artifacts, result = generate.generate_lecture(
            source.segments, source.title, duration_ms, source.speaker_count > 1
        )
        persist.lecture(source, artifacts, result.raw)
    _stage(source, SourceState.EMBEDDING, 92)


@huey.task(retries=1, retry_delay=30)
def regenerate_source(source_id: int) -> None:
    """Regenerate from corrected segments without paying for transcription."""
    from app import create_app
    app = create_app()
    with app.app_context():
        source = db.session.get(Source, source_id)
        if source is None:
            return
        try:
            _generate(source)
            source.state, source.pct, source.ready_at = SourceState.READY, 100, utcnow()
            source.error = source.error_code = None
            db.session.commit()
        except LLMError as exc:
            db.session.rollback()
            source = db.session.get(Source, source_id)
            source.state, source.pct = SourceState.ERROR, 0
            source.error, source.error_code = str(exc), exc.code
            source.retryable = exc.retryable
            db.session.commit()


def _refund(source: Source) -> None:
    if source.minutes_charged <= 0:
        return
    user = db.session.get(User, source.user_id)
    user.minutes_used = max(0, user.minutes_used - source.minutes_charged)
    source.minutes_charged = 0


def _apply_retention(source: Source) -> None:
    if source.mime == "video/mp4":
        # The original MP4 is the playback file. The Opus derivative existed
        # only to make transcription small and fast, so do not keep both.
        source.retention = Retention.ORIGINAL
        if source.audio_digest:
            storage.release(source.audio_digest, "audio")
            source.audio_digest = None
        return
    if source.retention in {Retention.AUDIO, Retention.NONE} and source.digest:
        storage.release(source.digest, "media")
    if source.retention == Retention.NONE and source.audio_digest:
        storage.release(source.audio_digest, "audio")
