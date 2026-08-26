from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.base import PKMixin, TimestampMixin


class SourceState:
    """Pipeline states. Each is a resumable checkpoint, not just a label.

    A worker crash mid-job leaves the last completed stage persisted, so a retry
    resumes rather than restarting — which matters because re-transcription
    costs real money.
    """
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    TRANSCODING = "transcoding"
    TRANSCRIBING = "transcribing"
    GENERATING = "generating"
    EMBEDDING = "embedding"
    READY = "ready"
    ERROR = "error"

    ORDER = [QUEUED, DOWNLOADING, TRANSCODING, TRANSCRIBING, GENERATING, EMBEDDING, READY]
    TERMINAL = {READY, ERROR}


class SourceKind:
    LECTURE = "lecture"
    MEETING = "meeting"


class Origin:
    UPLOAD = "upload"
    YOUTUBE_CAPTIONS = "youtube_captions"
    YOUTUBE_ASR = "youtube_asr"


class Retention:
    ORIGINAL = "original"   # keep the source file        100%
    AUDIO = "audio"         # keep the 16kHz opus only    ~1.5%
    NONE = "none"           # transcript only             ~0%


class Source(PKMixin, TimestampMixin, db.Model):
    __tablename__ = "sources"
    __table_args__ = (
        # The same lecture uploaded twice is one file on disk AND one
        # transcription charge. This constraint is a cost control.
        UniqueConstraint("user_id", "digest", name="uq_source_user_digest"),
        Index("ix_source_user_state", "user_id", "state"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("courses.id", ondelete="SET NULL"), index=True
    )

    kind: Mapped[str] = mapped_column(String(16), default=SourceKind.LECTURE, nullable=False)
    title: Mapped[str] = mapped_column(String(500), default="Untitled", nullable=False)
    origin: Mapped[str] = mapped_column(String(32), default=Origin.UPLOAD, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(64), index=True)

    # Content addressing. digest = original file; audio_digest = the 16kHz opus
    # actually sent to ASR. Kept separate so retention can drop the original
    # while keeping seekable playback audio.
    digest: Mapped[str | None] = mapped_column(String(64), index=True)
    audio_digest: Mapped[str | None] = mapped_column(String(64), index=True)
    mime: Mapped[str | None] = mapped_column(String(120))
    bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    thumbnail_path: Mapped[str | None] = mapped_column(String(500))

    # Pipeline progress
    state: Mapped[str] = mapped_column(String(24), default=SourceState.QUEUED, nullable=False, index=True)
    pct: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(64))
    retryable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    el_task_id: Mapped[str | None] = mapped_column(String(120), index=True)
    keyterms_json: Mapped[str | None] = mapped_column(Text)
    lang: Mapped[str | None] = mapped_column(String(8))
    lang_confidence: Mapped[float | None] = mapped_column(Float)

    retention: Mapped[str] = mapped_column(String(16), default=Retention.AUDIO, nullable=False)
    minutes_charged: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Raw provider payloads. Schemas change often early on, and re-parsing is
    # free where re-generating is not.
    raw_words_json: Mapped[str | None] = mapped_column(Text)
    raw_llm_json: Mapped[str | None] = mapped_column(Text)

    summary_md: Mapped[str | None] = mapped_column(Text)
    speaker_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    speakers_named: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    favorite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    user = relationship("User", back_populates="sources")
    course = relationship("Course", back_populates="sources")
    segments = relationship(
        "Segment", back_populates="source", cascade="all, delete-orphan",
        order_by="Segment.start_ms",
    )
    speakers = relationship("Speaker", back_populates="source", cascade="all, delete-orphan")
    sections = relationship(
        "Section", back_populates="source", cascade="all, delete-orphan", order_by="Section.order"
    )
    cards = relationship("Card", back_populates="source", cascade="all, delete-orphan")
    quiz_items = relationship("QuizItem", back_populates="source", cascade="all, delete-orphan")
    tag_links = relationship("SourceTag", cascade="all, delete-orphan")

    @property
    def playback_digest(self) -> str | None:
        """Prefer a retained MP4; other sources use the compact audio copy."""
        if self.retention == Retention.NONE:
            return None
        if self.mime == "video/mp4" and self.retention == Retention.ORIGINAL and self.digest:
            return self.digest
        return self.audio_digest or self.digest

    @property
    def playback_kind(self) -> str | None:
        if not self.playback_digest:
            return None
        return "media" if self.playback_digest == self.digest else "audio"

    @property
    def playback_mime(self) -> str | None:
        if self.playback_kind == "media":
            return self.mime or "application/octet-stream"
        return "audio/ogg" if self.playback_kind == "audio" else None

    @property
    def is_playable(self) -> bool:
        """Retention 'none' means jump-back has nothing to seek to."""
        return bool(self.playback_digest)


class Speaker(PKMixin, db.Model):
    __tablename__ = "speakers"
    __table_args__ = (UniqueConstraint("source_id", "label", name="uq_speaker_source_label"),)

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    # Scribe's own label, e.g. "speaker_0" (lowercase, unpadded — verified live).
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str | None] = mapped_column(String(120))
    sample_start_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sample_end_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    talk_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_self: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    source = relationship("Source", back_populates="speakers")

    @property
    def display_name(self) -> str:
        if self.name:
            return self.name
        # speaker_0 -> Speaker 1 (humans count from one)
        try:
            return f"Speaker {int(self.label.rsplit('_', 1)[-1]) + 1}"
        except ValueError:
            return self.label


class Segment(PKMixin, db.Model):
    __tablename__ = "segments"
    __table_args__ = (Index("ix_segment_source_start", "source_id", "start_ms"),)

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    speaker_id: Mapped[int | None] = mapped_column(ForeignKey("speakers.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Mean word probability. Scribe gives per-word logprobs, not segment scores.
    confidence: Mapped[float | None] = mapped_column(Float)
    # Hand-corrected segments are excluded from low-confidence warnings.
    edited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    source = relationship("Source", back_populates="segments")
    speaker = relationship("Speaker")
