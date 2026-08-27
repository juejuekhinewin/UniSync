"""Primary-topic extraction and related-lecture ranking.

Only the lecture's extracted root subject and high-confidence concept links are
considered. Section details, examples, definitions, and generic shared words do
not make two lectures related.
"""
from __future__ import annotations

import re

from app.models import ConceptLink, MindNode


TOKEN_RE = re.compile(r"[\w\u1000-\u109f]+", re.UNICODE)
STOP_WORDS = {
    "about", "after", "and", "are", "basics", "course", "example", "for",
    "from", "guide", "how", "introduction", "learn", "lecture", "lesson",
    "part", "project", "the", "this", "tutorial", "using", "video", "what",
    "with", "your",
}
MAX_MAIN_TOPICS = 3
MIN_TOPIC_MATCH = 0.55


def extract_main_topics(source) -> list[str]:
    """Return at most three primary topics, strongest extraction signal first."""
    roots = MindNode.query.filter_by(source_id=source.id, depth=0).order_by(
        MindNode.order, MindNode.id,
    ).all()
    links = ConceptLink.query.filter(
        ConceptLink.source_id == source.id,
        ConceptLink.section_id.is_(None),
        ConceptLink.weight >= 1.5,
    ).order_by(ConceptLink.weight.desc(), ConceptLink.id).all()
    candidates = [node.label for node in roots]
    candidates.extend(link.concept.name for link in links)
    # Older or manually created lectures may predate extracted topic metadata.
    # Their title is the narrowest safe fallback; section details are never used.
    if not candidates:
        candidates.append(source.title)
    output = []
    seen = set()
    for candidate in candidates:
        value = re.sub(r"\s+", " ", str(candidate or "")).strip()[:200]
        normalized = _normalized_phrase(value)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        output.append(value)
        if len(output) >= MAX_MAIN_TOPICS:
            break
    return output


def rank_project_lectures(source, candidates, limit: int = 4) -> list[dict]:
    """Rank lectures only when their extracted primary topics strongly match."""
    source_topics = extract_main_topics(source)
    ranked = []
    for candidate in candidates:
        if candidate.id == source.id:
            continue
        candidate_topics = extract_main_topics(candidate)
        matches = []
        for left in source_topics:
            for right in candidate_topics:
                similarity = _topic_similarity(left, right)
                if similarity >= MIN_TOPIC_MATCH:
                    matches.append((similarity, left, right))
        if not matches:
            continue
        matches.sort(key=lambda item: (-item[0], item[1].casefold(), item[2].casefold()))
        best = matches[0]
        score = sum(item[0] for item in matches[:3])
        # Same-course membership may order genuine topic matches, but can never
        # manufacture a relationship by itself.
        if source.course_id and source.course_id == candidate.course_id:
            score += 0.05
        shared_topics = []
        for _, left, right in matches:
            label = left if len(_topic_tokens(left)) <= len(_topic_tokens(right)) else right
            if label.casefold() not in {item.casefold() for item in shared_topics}:
                shared_topics.append(label)
        ranked.append({
            "source": candidate,
            "score": score,
            "source_topics": source_topics,
            "candidate_topics": candidate_topics,
            "shared_topics": shared_topics[:3],
            "reason": f"Main topic: {shared_topics[0] if shared_topics else best[1]}",
        })
    ranked.sort(key=lambda item: (-item["score"], -item["source"].created_at.timestamp()))
    return ranked[:max(0, limit)]


def youtube_search_query(source) -> str:
    """Search YouTube using extracted primary topics only."""
    return " ".join(extract_main_topics(source))[:240]


def _topic_similarity(left: str, right: str) -> float:
    left_phrase, right_phrase = _normalized_phrase(left), _normalized_phrase(right)
    if not left_phrase or not right_phrase:
        return 0.0
    if left_phrase == right_phrase:
        return 1.0
    left_tokens, right_tokens = _topic_tokens(left), _topic_tokens(right)
    shared = left_tokens & right_tokens
    if not shared:
        return 0.0
    shorter = min(len(left_tokens), len(right_tokens))
    if shorter == 1:
        token = next(iter(shared))
        # A single highly specific subject can be meaningful ("thermodynamics"),
        # while generic shared tokens such as "python" must not connect lectures.
        return 0.72 if token in left_tokens & right_tokens and len(token) >= 9 else 0.0
    coverage = len(shared) / shorter
    union = len(left_tokens | right_tokens)
    jaccard = len(shared) / union if union else 0.0
    if coverage == 1:
        return 0.9
    if len(shared) >= 2 and coverage >= 0.66:
        return max(0.6, jaccard)
    return 0.0


def _normalized_phrase(value: str) -> str:
    return " ".join(sorted(_topic_tokens(value)))


def _topic_tokens(value: str) -> set[str]:
    output = set()
    for raw in TOKEN_RE.findall((value or "").casefold()):
        if len(raw) < 3 or raw in STOP_WORDS or raw.isdigit():
            continue
        token = raw
        if re.fullmatch(r"[a-z]+", token):
            if token.endswith("ies") and len(token) > 5:
                token = token[:-3] + "y"
            elif token.endswith("s") and not token.endswith("ss") and len(token) > 4:
                token = token[:-1]
        output.add(token)
    return output
