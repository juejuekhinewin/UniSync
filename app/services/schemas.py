"""Validation and coercion of LLM output.

DeepSeek cannot enforce a JSON schema (verified: HTTP 400), so the guarantee has
to live here instead. The policy throughout is **coerce, then drop** rather than
reject wholesale: one malformed flashcard should cost the user that flashcard,
not the entire generation they waited three minutes for.

Anything this module returns is safe to write straight to the database.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from app.services.quizzes import normalize_mcq

MAX_TITLE = 400
MAX_TEXT = 4000
BLOOM_LEVELS = {"recall", "apply", "analyze"}
MAX_MINDMAP_DEPTH = 4          # deeper stops being readable (C9)
MAX_MINDMAP_NODES = 400
MAX_FLASHCARDS = 24
MAX_QUIZ_ITEMS = 24


# --- primitives --------------------------------------------------------------

def _s(value, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    return text.strip()[:limit]


def _i(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ms(value, duration_ms: int) -> int:
    """Clamp a timestamp into the recording. A model that hallucinates
    ts_ms=9999999 must not produce a jump-back button that seeks past the end."""
    ms = max(0, _i(value))
    return min(ms, duration_ms) if duration_ms > 0 else ms


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _parse_date(value) -> date | None:
    """Accept only an unambiguous YYYY-MM-DD. A guessed date on someone's todo
    list is worse than no date at all."""
    text = _s(value, 32)
    if not text or text.lower() in {"null", "none", "tbd", "unknown"}:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


# --- lecture -----------------------------------------------------------------

@dataclass(slots=True)
class SectionOut:
    order: int
    title: str
    start_ms: int
    end_ms: int
    summary_md: str
    terms: list[dict]


@dataclass(slots=True)
class CardOut:
    front: str
    back: str
    ts_ms: int
    difficulty: int
    section_index: int | None = None


@dataclass(slots=True)
class QuizOut:
    type: str
    stem: str
    options: list[str]
    answer: str
    explanation: str
    ts_ms: int
    bloom: str
    section_index: int | None = None


@dataclass(slots=True)
class MindNodeOut:
    label: str
    ts_ms: int | None
    note: str
    depth: int
    children: list["MindNodeOut"] = field(default_factory=list)


@dataclass(slots=True)
class LectureArtifacts:
    lang: str
    summary_md: str
    main_topics: list[str]
    sections: list[SectionOut]
    cards: list[CardOut]
    quiz: list[QuizOut]
    mindmap: MindNodeOut | None
    concepts: list[str]
    prerequisites: list[str]
    dropped: dict[str, int] = field(default_factory=dict)


def validate_lecture(data: dict, duration_ms: int = 0) -> LectureArtifacts:
    data = data if isinstance(data, dict) else {}
    dropped: dict[str, int] = {}

    sections: list[SectionOut] = []
    for i, raw in enumerate(_list(data.get("sections"))):
        if not isinstance(raw, dict):
            dropped["sections"] = dropped.get("sections", 0) + 1
            continue
        title = _s(raw.get("title"), MAX_TITLE)
        if not title:
            dropped["sections"] = dropped.get("sections", 0) + 1
            continue
        start = _ms(raw.get("start_ms"), duration_ms)
        end = _ms(raw.get("end_ms"), duration_ms)
        if end < start:
            start, end = end, start
        terms = []
        for t in _list(raw.get("key_terms")):
            if isinstance(t, dict) and _s(t.get("term"), 200):
                terms.append({
                    "term": _s(t.get("term"), 200),
                    "definition": _s(t.get("definition"), 1000),
                })
            elif isinstance(t, str) and t.strip():
                terms.append({"term": _s(t, 200), "definition": ""})
        sections.append(SectionOut(
            order=i, title=title, start_ms=start, end_ms=end,
            summary_md=_s(raw.get("summary_md") or raw.get("summary"), MAX_TEXT),
            terms=terms,
        ))
    sections.sort(key=lambda s: s.start_ms)
    for i, s in enumerate(sections):
        s.order = i

    cards: list[CardOut] = []
    seen_fronts: set[str] = set()
    for raw in _list(data.get("flashcards")) or _list(data.get("cards")):
        if len(cards) >= MAX_FLASHCARDS:
            break
        if not isinstance(raw, dict):
            dropped["cards"] = dropped.get("cards", 0) + 1
            continue
        front, back = _s(raw.get("front"), 1000), _s(raw.get("back"), MAX_TEXT)
        if not front or not back:
            dropped["cards"] = dropped.get("cards", 0) + 1
            continue
        key = front.lower()
        if key in seen_fronts:          # duplicates waste the user's review time
            dropped["cards"] = dropped.get("cards", 0) + 1
            continue
        seen_fronts.add(key)
        cards.append(CardOut(
            front=front, back=back,
            ts_ms=_ms(raw.get("ts_ms"), duration_ms),
            difficulty=int(_clamp(_i(raw.get("difficulty"), 3), 1, 5)),
        ))

    quiz: list[QuizOut] = []
    seen_stems: set[str] = set()
    for raw in _list(data.get("quiz")) or _list(data.get("quiz_items")):
        if len(quiz) >= MAX_QUIZ_ITEMS:
            break
        if not isinstance(raw, dict):
            dropped["quiz"] = dropped.get("quiz", 0) + 1
            continue
        stem = _s(raw.get("stem") or raw.get("question"), MAX_TEXT)
        if not stem:
            dropped["quiz"] = dropped.get("quiz", 0) + 1
            continue
        stem_key = stem.casefold()
        if stem_key in seen_stems:
            dropped["quiz"] = dropped.get("quiz", 0) + 1
            continue
        normalized = normalize_mcq(_list(raw.get("options")), raw.get("answer"))
        if normalized is None:
            dropped["quiz"] = dropped.get("quiz", 0) + 1
            continue
        options, answer = normalized
        seen_stems.add(stem_key)

        bloom = _s(raw.get("bloom"), 16).lower()
        quiz.append(QuizOut(
            type="mcq", stem=stem, options=options, answer=answer,
            explanation=_s(raw.get("explanation"), MAX_TEXT),
            ts_ms=_ms(raw.get("ts_ms"), duration_ms),
            bloom=bloom if bloom in BLOOM_LEVELS else "recall",
        ))

    mindmap = _validate_mindmap(data.get("mindmap"), duration_ms)

    main_topics, seen_t = [], set()
    for topic in _list(data.get("main_topics")):
        name = _s(topic.get("name") if isinstance(topic, dict) else topic, 200)
        if name and name.casefold() not in seen_t and len(main_topics) < 3:
            seen_t.add(name.casefold())
            main_topics.append(name)

    concepts, seen_c = [], set()
    for c in _list(data.get("concepts")):
        name = _s(c.get("name") if isinstance(c, dict) else c, 200)
        if name and name.lower() not in seen_c:
            seen_c.add(name.lower())
            concepts.append(name)

    return LectureArtifacts(
        lang=_s(data.get("lang"), 8) or "en",
        summary_md=_s(data.get("summary_md") or data.get("summary"), MAX_TEXT),
        main_topics=main_topics,
        sections=sections, cards=cards, quiz=quiz, mindmap=mindmap,
        concepts=concepts,
        prerequisites=[_s(p, 200) for p in _list(data.get("prerequisites")) if _s(p, 200)],
        dropped=dropped,
    )


def _validate_mindmap(raw, duration_ms: int, depth: int = 0,
                      budget: list[int] | None = None) -> MindNodeOut | None:
    """Depth- and size-capped. A 200-node hairball is not a mind map, and an
    unbounded recursive structure from a model is a denial-of-service on our own
    renderer."""
    if budget is None:
        budget = [MAX_MINDMAP_NODES]
    if not isinstance(raw, dict) or depth >= MAX_MINDMAP_DEPTH or budget[0] <= 0:
        return None
    label = _s(raw.get("label") or raw.get("title"), MAX_TITLE)
    if not label:
        return None
    budget[0] -= 1
    node = MindNodeOut(
        label=label,
        ts_ms=_ms(raw.get("ts_ms"), duration_ms) if raw.get("ts_ms") is not None else None,
        note=_s(raw.get("note"), 1000),
        depth=depth,
    )
    for child in _list(raw.get("children")):
        built = _validate_mindmap(child, duration_ms, depth + 1, budget)
        if built:
            node.children.append(built)
    return node


# --- meeting -----------------------------------------------------------------

@dataclass(slots=True)
class ActionOut:
    text: str
    owner_label: str | None
    due_date: date | None
    ts_ms: int
    confidence: float


@dataclass(slots=True)
class SimpleOut:
    text: str
    ts_ms: int


@dataclass(slots=True)
class CommitmentOut:
    text: str
    owner_label: str | None
    soft_deadline: str
    ts_ms: int


@dataclass(slots=True)
class MeetingArtifacts:
    summary_md: str
    speaker_count: int
    actions: list[ActionOut]
    decisions: list[SimpleOut]
    questions: list[SimpleOut]
    commitments: list[CommitmentOut]
    dropped: dict[str, int] = field(default_factory=dict)


def validate_meeting(data: dict, duration_ms: int = 0,
                     known_speakers: set[str] | None = None) -> MeetingArtifacts:
    data = data if isinstance(data, dict) else {}
    dropped: dict[str, int] = {}

    def owner_of(raw) -> str | None:
        label = _s(raw, 32)
        if not label or label.lower() in {"null", "none", "unknown", "unclear"}:
            return None
        label = label.lower().replace(" ", "_")
        # An owner the diarizer never produced is a hallucination — better an
        # unassigned action the user assigns than a wrong name they trust.
        if known_speakers and label not in known_speakers:
            return None
        return label

    actions: list[ActionOut] = []
    for raw in _list(data.get("action_items")) or _list(data.get("actions")):
        if not isinstance(raw, dict):
            dropped["actions"] = dropped.get("actions", 0) + 1
            continue
        text = _s(raw.get("text"), MAX_TEXT)
        if not text:
            dropped["actions"] = dropped.get("actions", 0) + 1
            continue
        actions.append(ActionOut(
            text=text,
            owner_label=owner_of(raw.get("owner")),
            due_date=_parse_date(raw.get("due_date")),
            ts_ms=_ms(raw.get("ts_ms"), duration_ms),
            confidence=_clamp(_f(raw.get("confidence"), 0.8), 0.0, 1.0),
        ))

    def simple(key: str, alt: str = "") -> list[SimpleOut]:
        out = []
        for raw in _list(data.get(key)) or _list(data.get(alt)):
            if isinstance(raw, dict):
                text, ts = _s(raw.get("text"), MAX_TEXT), raw.get("ts_ms")
            else:
                text, ts = _s(raw, MAX_TEXT), 0
            if text:
                out.append(SimpleOut(text, _ms(ts, duration_ms)))
        return out

    commitments = []
    for raw in _list(data.get("commitments")):
        if not isinstance(raw, dict):
            continue
        text = _s(raw.get("text"), MAX_TEXT)
        if text:
            commitments.append(CommitmentOut(
                text=text,
                owner_label=owner_of(raw.get("owner")),
                soft_deadline=_s(raw.get("soft_deadline"), 120),
                ts_ms=_ms(raw.get("ts_ms"), duration_ms),
            ))

    return MeetingArtifacts(
        summary_md=_s(data.get("summary_md") or data.get("summary"), MAX_TEXT),
        speaker_count=max(0, _i(data.get("speaker_count"))),
        actions=actions,
        decisions=simple("decisions"),
        questions=simple("open_questions", "questions"),
        commitments=commitments,
        dropped=dropped,
    )
