from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models.base import PKMixin, TimestampMixin, utcnow


class User(PKMixin, TimestampMixin, db.Model):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    pw_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str | None] = mapped_column(String(120))

    # UI language for generated content: 'en' or 'my'
    locale: Mapped[str] = mapped_column(String(8), default="en", nullable=False)

    # Quota is metered in audio-minutes, not uploads: transcription is ~99% of
    # unit cost and one upload can be four hours long.
    minutes_used: Mapped[float] = mapped_column(default=0.0, nullable=False)
    minutes_quota: Mapped[float] = mapped_column(default=600.0, nullable=False)
    quota_resets_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Minutes never spent because captions or dedupe made ASR unnecessary.
    # Surfaced in the usage dashboard to teach users the cheap path.
    minutes_saved: Mapped[float] = mapped_column(default=0.0, nullable=False)

    retention_default: Mapped[str] = mapped_column(String(16), default="audio", nullable=False)
    daily_new_cards: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)

    sources = relationship("Source", back_populates="user", cascade="all, delete-orphan")
    courses = relationship("Course", back_populates="user", cascade="all, delete-orphan")

    def set_password(self, raw: str) -> None:
        self.pw_hash = generate_password_hash(raw)

    def check_password(self, raw: str) -> bool:
        return check_password_hash(self.pw_hash, raw)

    @property
    def minutes_remaining(self) -> float:
        return max(0.0, self.minutes_quota - self.minutes_used)


class Course(PKMixin, TimestampMixin, db.Model):
    """Groups lecture sources and carries the shared keyterm glossary.

    Keyterms are the single highest-leverage accuracy control we have, and they
    are course-level by nature: the same jargon recurs across every lecture.
    """
    __tablename__ = "courses"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    keyterms_json: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(String(16))
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    user = relationship("User", back_populates="courses")
    sources = relationship("Source", back_populates="course")


class PushSubscription(PKMixin, TimestampMixin, db.Model):
    __tablename__ = "push_subscriptions"
    __table_args__ = (UniqueConstraint("user_id", "endpoint", name="uq_push_user_endpoint"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(String(255), nullable=False)
    auth: Mapped[str] = mapped_column(String(255), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)
