from __future__ import annotations

from sqlalchemy import Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.base import PKMixin, TimestampMixin


class Translation(PKMixin, db.Model):
    """Translations as a side table, never as columns.

    The toggle becomes one indexed lookup, translations generate lazily on first
    use, and adding a third language costs nothing structurally.
    """
    __tablename__ = "translations"
    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "lang", "field",
                         name="uq_translation_entity"),
        Index("ix_translation_lookup", "entity_type", "entity_id", "lang"),
    )

    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)  # section|card|quiz_item|...
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    lang: Mapped[str] = mapped_column(String(8), nullable=False)
    field: Mapped[str] = mapped_column(String(32), nullable=False)        # title|summary_md|front|...
    text: Mapped[str] = mapped_column(Text, nullable=False)


class Concept(PKMixin, TimestampMixin, db.Model):
    """A concept normalised across every source in a user's library.

    This is the "Syn" — without cross-source linking, UniSyn is two unrelated
    tools sharing a login.
    """
    __tablename__ = "concepts"
    __table_args__ = (UniqueConstraint("user_id", "slug", name="uq_concept_user_slug"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    name_my: Mapped[str | None] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(200), nullable=False, index=True)

    links = relationship("ConceptLink", back_populates="concept", cascade="all, delete-orphan")


class ConceptLink(PKMixin, db.Model):
    __tablename__ = "concept_links"
    __table_args__ = (
        UniqueConstraint("concept_id", "source_id", "section_id", name="uq_conceptlink"),
    )

    concept_id: Mapped[int] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    section_id: Mapped[int | None] = mapped_column(ForeignKey("sections.id", ondelete="CASCADE"))
    # 2.0=primary lecture topic, <=1.0=legacy/supporting concept.
    weight: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)

    concept = relationship("Concept", back_populates="links")


class BlobRef(PKMixin, db.Model):
    """Reference count for content-addressed files.

    Files are shared by dedupe, so deletion decrements and only unlinks at zero.
    The weekly orphan sweep works from this table, not from directory scans —
    "no row" and "no file" are different failures and must not be conflated.
    """
    __tablename__ = "blob_refs"

    digest: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)   # media|audio
    bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    refcount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
