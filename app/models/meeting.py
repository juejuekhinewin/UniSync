from __future__ import annotations

from datetime import date

from sqlalchemy import Boolean, Date, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.base import PKMixin, TimestampMixin


class ActionItem(PKMixin, TimestampMixin, db.Model):
    __tablename__ = "action_items"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    owner_speaker_id: Mapped[int | None] = mapped_column(
        ForeignKey("speakers.id", ondelete="SET NULL")
    )
    due_date: Mapped[date | None] = mapped_column(Date)
    ts_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Below 0.7 the item is grouped under "Review these" rather than silently
    # entering someone's todo list.
    confidence: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)  # open|done|dismissed
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    owner = relationship("Speaker")


class Decision(PKMixin, db.Model):
    """No owner, no due date — which is exactly why decisions get lost, and why
    they matter most three months later."""
    __tablename__ = "decisions"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    ts_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class OpenQuestion(PKMixin, db.Model):
    __tablename__ = "open_questions"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    ts_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Commitment(PKMixin, db.Model):
    """Soft verbal promises ("I'll send that over") — distinct from formal
    action items. Nothing depends on them, but nothing should be forgotten."""
    __tablename__ = "commitments"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    owner_speaker_id: Mapped[int | None] = mapped_column(
        ForeignKey("speakers.id", ondelete="SET NULL")
    )
    soft_deadline: Mapped[str | None] = mapped_column(String(120))
    ts_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    owner = relationship("Speaker")
