"""Import every model here so Alembic autogenerate sees the full metadata."""
from app.models.base import PKMixin, TimestampMixin, utcnow  # noqa: F401
from app.models.features import (  # noqa: F401
    ChatMessage, ExamPlan, PasswordResetToken, SourceTag, Tag,
)
from app.models.learn import (  # noqa: F401
    Attempt, Card, CardState, MindNode, QuizItem, Review, Section,
)
from app.models.meeting import (  # noqa: F401
    ActionItem, Commitment, Decision, OpenQuestion,
)
from app.models.shared import (  # noqa: F401
    BlobRef, Concept, ConceptLink, Translation,
)
from app.models.source import (  # noqa: F401
    Origin, Retention, Segment, Source, SourceKind, SourceState, Speaker,
)
from app.models.user import Course, PushSubscription, User  # noqa: F401

__all__ = [
    "User", "Course", "PushSubscription",
    "Source", "Segment", "Speaker", "SourceState", "SourceKind", "Origin", "Retention",
    "Section", "Card", "CardState", "Review", "QuizItem", "Attempt", "MindNode",
    "ActionItem", "Decision", "OpenQuestion", "Commitment",
    "Translation", "Concept", "ConceptLink", "BlobRef",
    "ExamPlan", "ChatMessage", "Tag", "SourceTag", "PasswordResetToken",
    "utcnow",
]
