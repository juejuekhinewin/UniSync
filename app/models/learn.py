from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.base import PKMixin, TimestampMixin, utcnow


class Section(PKMixin, db.Model):
    __tablename__ = "sections"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    title: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    summary_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # [{"term": "...", "definition": "...", "term_my": "..."}]
    terms_json: Mapped[str | None] = mapped_column(Text)

    source = relationship("Source", back_populates="sections")
    cards = relationship("Card", back_populates="section")


class Card(PKMixin, TimestampMixin, db.Model):
    __tablename__ = "cards"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    section_id: Mapped[int | None] = mapped_column(ForeignKey("sections.id", ondelete="SET NULL"))
    front: Mapped[str] = mapped_column(Text, nullable=False)
    back: Mapped[str] = mapped_column(Text, nullable=False)
    ts_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, default=3, nullable=False)  # 1-5 as generated
    suspended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    user_created: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    flagged_bad: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    source = relationship("Source", back_populates="cards")
    section = relationship("Section", back_populates="cards")
    state = relationship("CardState", back_populates="card", cascade="all, delete-orphan",
                         uselist=False)


class CardState(PKMixin, db.Model):
    """Current FSRS scheduling state for one card / one user.

    Split from ``Review`` deliberately: Review is an append-only log, this is the
    single mutable row the due-queue query hits. Without it, "what is due now?"
    means scanning the whole review history per card.
    """
    __tablename__ = "card_states"
    __table_args__ = (
        UniqueConstraint("card_id", "user_id", name="uq_cardstate_card_user"),
        Index("ix_cardstate_user_due", "user_id", "due_at"),
    )

    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stability: Mapped[float | None] = mapped_column(Float)
    difficulty: Mapped[float | None] = mapped_column(Float)
    reps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lapses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 0=new 1=learning 2=review 3=relearning, mirroring ts-fsrs
    fsrs_state: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fsrs_json: Mapped[str | None] = mapped_column(Text)

    card = relationship("Card", back_populates="state")


class Review(PKMixin, db.Model):
    """Immutable log. Never rewritten, even when reviews arrive out of order."""
    __tablename__ = "reviews"
    __table_args__ = (Index("ix_review_user_time", "user_id", "reviewed_at"),)

    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 Again 2 Hard 3 Good 4 Easy
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                  nullable=False)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    fsrs_state_json: Mapped[str | None] = mapped_column(Text)
    # Client-generated id, so an offline queue replayed twice is not double-counted.
    client_id: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)


class QuizItem(PKMixin, db.Model):
    __tablename__ = "quiz_items"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    section_id: Mapped[int | None] = mapped_column(ForeignKey("sections.id", ondelete="SET NULL"))
    type: Mapped[str] = mapped_column(String(16), default="mcq", nullable=False)
    stem: Mapped[str] = mapped_column(Text, nullable=False)
    options_json: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ts_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bloom: Mapped[str] = mapped_column(String(16), default="recall", nullable=False)
    flagged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    source = relationship("Source", back_populates="quiz_items")


class Attempt(PKMixin, db.Model):
    __tablename__ = "attempts"

    quiz_item_id: Mapped[int] = mapped_column(ForeignKey("quiz_items.id", ondelete="CASCADE"),
                                              index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    response: Mapped[str] = mapped_column(Text, default="", nullable=False)
    correct: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    score: Mapped[float | None] = mapped_column(Float)     # 1.0 correct, 0.0 incorrect
    feedback: Mapped[str | None] = mapped_column(Text)     # reserved for instructor feedback
    appealed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                  nullable=False)


class MindNode(PKMixin, db.Model):
    """One node of a single source's mind map (C9).

    Adjacency list rather than nested JSON, so a node can be edited on its own
    and joined to mastery data without rewriting the whole tree.
    """
    __tablename__ = "mind_nodes"
    __table_args__ = (Index("ix_mindnode_source_parent", "source_id", "parent_id"),)

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("mind_nodes.id", ondelete="CASCADE"))
    section_id: Mapped[int | None] = mapped_column(ForeignKey("sections.id", ondelete="SET NULL"))
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    label: Mapped[str] = mapped_column(String(400), nullable=False)
    label_my: Mapped[str | None] = mapped_column(String(400))
    ts_ms: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)
    # User edits survive regeneration — losing that work once destroys trust.
    user_created: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    collapsed_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    children = relationship(
        "MindNode", cascade="all, delete-orphan",
        backref=db.backref("parent", remote_side="MindNode.id"),
        order_by="MindNode.order",
    )
