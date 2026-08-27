from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from flask import abort, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy import or_

from app.api import api
from app.api.helpers import current_user_id, require_json
from app.extensions import db
from app.models import (
    ActionItem, Attempt, Card, CardState, Concept, ConceptLink, QuizItem, Review,
    Source, SourceKind, SourceState, Translation,
)
from app.services.quizzes import normalize_mcq
from app.services.translate import delete_entity_translations


@api.get("/reviews/due")
@jwt_required()
def due_cards():
    user_id = current_user_id()
    limit = max(1, min(100, request.args.get("limit", 20, type=int)))
    cards = (Card.query.join(Source).outerjoin(CardState).filter(
        Source.user_id == user_id,
        Card.suspended.is_(False),
        Card.flagged_bad.is_(False),
        or_(CardState.id.is_(None), CardState.due_at.is_(None), CardState.due_at <= datetime.now(timezone.utc)),
    ).order_by(Card.created_at.asc()).limit(limit).all())
    translated = {
        (row.entity_id, row.field): row.text
        for row in Translation.query.filter(
            Translation.entity_type == "card",
            Translation.lang == "my",
            Translation.entity_id.in_([card.id for card in cards]),
        ).all()
    } if cards else {}
    return jsonify({"cards": [{
        "id": c.id, "source_id": c.source_id, "source_title": c.source.title,
        "front": c.front, "front_my": translated.get((c.id, "front")),
        "back": c.back, "back_my": translated.get((c.id, "back")), "ts_ms": c.ts_ms,
        "fsrs": json.loads(c.state.fsrs_json) if c.state and c.state.fsrs_json else None,
    } for c in cards]})


@api.get("/learning/collections")
@jwt_required()
def learning_collections():
    """All usable study material grouped by the lecture that produced it."""
    user_id = current_user_id()
    sources = (Source.query.filter_by(
        user_id=user_id, kind=SourceKind.LECTURE, state=SourceState.READY,
        archived=False,
    ).order_by(Source.created_at.desc()).all())
    source_ids = [source.id for source in sources]
    if not source_ids:
        return jsonify({"lectures": [], "lecture_count": 0,
                        "card_count": 0, "quiz_count": 0})

    cards = (Card.query.filter(
        Card.source_id.in_(source_ids), Card.flagged_bad.is_(False),
    ).order_by(Card.source_id, Card.created_at, Card.id).all())
    quiz_rows = QuizItem.query.filter(
        QuizItem.source_id.in_(source_ids), QuizItem.flagged.is_(False),
    ).order_by(QuizItem.source_id, QuizItem.id).all()
    valid_quiz = []
    normalized_quiz = {}
    for item in quiz_rows:
        normalized = normalize_mcq(json.loads(item.options_json or "[]"), item.answer)
        if normalized:
            valid_quiz.append(item)
            normalized_quiz[item.id] = normalized

    reviewed_card_ids = {
        card_id for card_id, in db.session.query(Review.card_id).filter(
            Review.user_id == user_id,
            Review.card_id.in_([card.id for card in cards]),
        ).distinct().all()
    } if cards else set()
    latest_attempts = {}
    if valid_quiz:
        for attempt in Attempt.query.filter(
            Attempt.user_id == user_id,
            Attempt.quiz_item_id.in_([item.id for item in valid_quiz]),
        ).order_by(Attempt.answered_at, Attempt.id).all():
            latest_attempts[attempt.quiz_item_id] = attempt

    cards_by_source = defaultdict(list)
    for card in cards:
        cards_by_source[card.source_id].append({
            "id": card.id, "front": card.front, "back": card.back,
            "ts_ms": card.ts_ms, "difficulty": card.difficulty,
            "suspended": card.suspended, "reviewed": card.id in reviewed_card_ids,
        })
    quiz_by_source = defaultdict(list)
    for item in valid_quiz:
        options, answer = normalized_quiz[item.id]
        attempt = latest_attempts.get(item.id)
        quiz_by_source[item.source_id].append({
            "id": item.id, "stem": item.stem, "options": options,
            "answer": answer, "explanation": item.explanation,
            "ts_ms": item.ts_ms, "bloom": item.bloom,
            "attempted": attempt is not None,
            "correct": attempt.correct if attempt else None,
        })

    lectures = []
    for source in sources:
        source_cards = cards_by_source[source.id]
        source_quiz = quiz_by_source[source.id]
        completed = sum(item["reviewed"] for item in source_cards)
        completed += sum(item["attempted"] for item in source_quiz)
        total = len(source_cards) + len(source_quiz)
        lectures.append({
            "id": source.id, "title": source.title, "origin": source.origin,
            "thumbnail": source.thumbnail_path, "created_at": source.created_at.isoformat(),
            "cards": source_cards, "quiz": source_quiz,
            "card_count": len(source_cards), "quiz_count": len(source_quiz),
            "completed_count": completed,
            "completion_pct": _pct(completed, total),
        })
    return jsonify({
        "lectures": lectures, "lecture_count": len(lectures),
        "card_count": len(cards), "quiz_count": len(valid_quiz),
    })


@api.post("/reviews/batch")
@jwt_required()
@require_json
def review_batch():
    user_id = current_user_id()
    rows = request.get_json().get("reviews", [])
    accepted = 0
    for raw in rows[:200]:
        card = Card.query.join(Source).filter(
            Card.id == raw.get("card_id"), Source.user_id == user_id
        ).one_or_none()
        rating = int(raw.get("rating", 0))
        if not card or rating not in {1, 2, 3, 4}:
            continue
        client_id = str(raw.get("client_id") or uuid.uuid4().hex)[:64]
        if Review.query.filter_by(client_id=client_id).first():
            continue
        reviewed_at = _date(raw.get("reviewed_at"))
        review = Review(
            card_id=card.id, user_id=user_id, rating=rating,
            reviewed_at=reviewed_at, client_id=client_id,
            elapsed_ms=max(0, int(raw.get("elapsed_ms") or 0)),
            fsrs_state_json=json.dumps(raw.get("log")) if raw.get("log") else None,
        )
        state = CardState.query.filter_by(card_id=card.id, user_id=user_id).one_or_none()
        if state is None:
            state = CardState(card_id=card.id, user_id=user_id)
            db.session.add(state)
        fsrs_card = raw.get("card") if isinstance(raw.get("card"), dict) else {}
        state.last_reviewed_at = reviewed_at
        state.reps = int(fsrs_card.get("reps") if fsrs_card.get("reps") is not None else (state.reps or 0) + 1)
        state.lapses = int(fsrs_card.get("lapses") if fsrs_card.get("lapses") is not None else (state.lapses or 0))
        state.fsrs_state = int(fsrs_card.get("state") if fsrs_card.get("state") is not None else (state.fsrs_state or 0))
        state.stability = _float_or_none(fsrs_card.get("stability"))
        state.difficulty = _float_or_none(fsrs_card.get("difficulty"))
        state.due_at = _date(fsrs_card.get("due")) if fsrs_card.get("due") else None
        state.fsrs_json = json.dumps(fsrs_card) if fsrs_card else state.fsrs_json
        db.session.add(review)
        accepted += 1
    db.session.commit()
    return jsonify({"accepted": accepted})


@api.post("/quiz/<int:item_id>/attempts")
@jwt_required()
@require_json
def record_quiz_attempt(item_id: int):
    user_id = current_user_id()
    item = (QuizItem.query.join(Source).filter(
        QuizItem.id == item_id,
        Source.user_id == user_id,
        Source.kind == SourceKind.LECTURE,
    ).one_or_none())
    if item is None:
        abort(404, description="This quiz question was not found.")
    normalized = normalize_mcq(json.loads(item.options_json or "[]"), item.answer)
    if normalized is None:
        abort(409, description="This legacy question is not a four-option MCQ.")
    options, correct_answer = normalized
    response = str((request.get_json() or {}).get("response") or "").strip()
    selected = next((option for option in options if option.casefold() == response.casefold()), None)
    if selected is None:
        abort(400, description="Choose one of the four answer options.")
    correct = selected == correct_answer
    attempt = Attempt(
        quiz_item_id=item.id,
        user_id=user_id,
        response=selected,
        correct=correct,
        score=1.0 if correct else 0.0,
    )
    db.session.add(attempt)
    db.session.commit()
    return jsonify({
        "attempt_id": attempt.id,
        "correct": correct,
        "answer": correct_answer,
    }), 201


@api.get("/learning/progress")
@jwt_required()
def learning_progress():
    """Aggregate honest coverage and mastery by concept and lecture source."""
    user_id = current_user_id()
    sources = (Source.query.filter_by(
        user_id=user_id, kind=SourceKind.LECTURE, state=SourceState.READY,
    ).order_by(Source.ready_at.desc(), Source.created_at.desc()).all())
    source_ids = [source.id for source in sources]
    if not source_ids:
        overview = _progress_summary([])
        overview.update({
            "source_count": 0, "topic_count": 0, "streak_days": 0,
            "review_count": 0, "quiz_attempt_count": 0,
        })
        return jsonify({
            "overview": overview,
            "topics": [],
            "sources": [],
        })

    cards = Card.query.filter(
        Card.source_id.in_(source_ids),
        Card.suspended.is_(False),
        Card.flagged_bad.is_(False),
    ).all()
    valid_quiz: dict[int, QuizItem] = {}
    for item in QuizItem.query.filter(QuizItem.source_id.in_(source_ids)).all():
        if normalize_mcq(json.loads(item.options_json or "[]"), item.answer):
            valid_quiz[item.id] = item

    card_ids = [card.id for card in cards]
    latest_reviews = {}
    reviews = []
    if card_ids:
        reviews = (Review.query.filter(
            Review.user_id == user_id, Review.card_id.in_(card_ids)
        ).order_by(Review.reviewed_at, Review.id).all())
        for review in reviews:
            latest_reviews[review.card_id] = review

    latest_attempts = {}
    attempts = []
    if valid_quiz:
        attempts = (Attempt.query.filter(
            Attempt.user_id == user_id,
            Attempt.quiz_item_id.in_(list(valid_quiz)),
        ).order_by(Attempt.answered_at, Attempt.id).all())
        for attempt in attempts:
            latest_attempts[attempt.quiz_item_id] = attempt

    cards_by_source = defaultdict(list)
    for card in cards:
        cards_by_source[card.source_id].append(card)
    quiz_by_source = defaultdict(list)
    for item in valid_quiz.values():
        quiz_by_source[item.source_id].append(item)

    topic_sources: dict[int, set[int]] = defaultdict(set)
    concepts = {}
    links = (ConceptLink.query.join(Concept).filter(
        Concept.user_id == user_id,
        ConceptLink.source_id.in_(source_ids),
    ).all())
    for link in links:
        topic_sources[link.concept_id].add(link.source_id)
        concepts[link.concept_id] = link.concept
    source_topics = defaultdict(list)
    for concept_id, linked_ids in topic_sources.items():
        for source_id in linked_ids:
            source_topics[source_id].append(concepts[concept_id].name)

    rows = []
    for source in sources:
        source_cards = cards_by_source[source.id]
        source_quiz = quiz_by_source[source.id]
        reviewed = [card for card in source_cards if card.id in latest_reviews]
        mastered_cards = [
            card for card in reviewed if latest_reviews[card.id].rating >= 3
        ]
        attempted = [item for item in source_quiz if item.id in latest_attempts]
        correct = [item for item in attempted if latest_attempts[item.id].correct]
        activities = [latest_reviews[card.id].reviewed_at for card in reviewed]
        activities += [latest_attempts[item.id].answered_at for item in attempted]
        total = len(source_cards) + len(source_quiz)
        completed = len(reviewed) + len(attempted)
        mastered = len(mastered_cards) + len(correct)
        rows.append({
            "id": source.id,
            "title": source.title,
            "origin": source.origin,
            "thumbnail": source.thumbnail_path,
            "duration_s": source.duration_s,
            "created_at": source.created_at.isoformat(),
            "topics": sorted(source_topics[source.id], key=str.casefold),
            "card_total": len(source_cards),
            "cards_reviewed": len(reviewed),
            "quiz_total": len(source_quiz),
            "quiz_attempted": len(attempted),
            "quiz_correct": len(correct),
            "quiz_accuracy_pct": _pct(len(correct), len(attempted)),
            "unit_total": total,
            "unit_completed": completed,
            "unit_mastered": mastered,
            "completion_pct": _pct(completed, total),
            "mastery_pct": _pct(mastered, total),
            "last_activity": max(activities).isoformat() if activities else None,
        })

    topics = []
    for concept_id, linked_ids in topic_sources.items():
        concept = concepts[concept_id]
        topic_cards = [
            card for card in cards
            if card.source_id in linked_ids
            and _mentions_concept(concept.name, card.front, card.back)
        ]
        topic_quiz = [
            item for item in valid_quiz.values()
            if item.source_id in linked_ids
            and _mentions_concept(concept.name, item.stem, item.answer, item.explanation)
        ]
        reviewed = [card for card in topic_cards if card.id in latest_reviews]
        attempted = [item for item in topic_quiz if item.id in latest_attempts]
        mastered = sum(latest_reviews[card.id].rating >= 3 for card in reviewed)
        mastered += sum(latest_attempts[item.id].correct for item in attempted)
        total = len(topic_cards) + len(topic_quiz)
        completed = len(reviewed) + len(attempted)
        topics.append({
            "id": concept_id,
            "name": concept.name,
            "name_my": concept.name_my,
            "source_count": len(linked_ids),
            "source_ids": sorted(linked_ids),
            "unit_total": total,
            "unit_completed": completed,
            "unit_mastered": mastered,
            "completion_pct": _pct(completed, total),
            "mastery_pct": _pct(mastered, total),
        })
    topics.sort(key=lambda topic: (
        -bool(topic["unit_total"]), -topic["mastery_pct"], topic["name"].casefold(),
    ))

    active_days = {
        value.date()
        for value in [
            *(review.reviewed_at for review in reviews),
            *(attempt.answered_at for attempt in attempts),
        ]
        if value is not None
    }
    overview = _progress_summary(rows)
    overview.update({
        "source_count": len(rows),
        "topic_count": len(topics),
        "streak_days": _streak(active_days),
        "review_count": len(reviews),
        "quiz_attempt_count": len(attempts),
    })
    return jsonify({"overview": overview, "topics": topics, "sources": rows})


def _pct(value: int, total: int) -> int:
    return round(value / total * 100) if total else 0


def _mentions_concept(name: str, *values: str | None) -> bool:
    """Match a concept to study-item text without inheriting whole-source scores."""
    text = f" {' '.join(_normal_words(value) for value in values if value)} "
    if not text.strip():
        return False
    aliases = [name, re.sub(r"\([^)]*\)", " ", name), *re.findall(r"\(([^)]*)\)", name)]
    for alias in aliases:
        normalized = _normal_words(alias)
        if normalized and f" {normalized} " in text:
            return True
    return False


def _normal_words(value: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", value.casefold()).split())


def _progress_summary(rows: list[dict]) -> dict:
    total = sum(row.get("unit_total", 0) for row in rows)
    completed = sum(row.get("unit_completed", 0) for row in rows)
    mastered = sum(row.get("unit_mastered", 0) for row in rows)
    return {
        "unit_total": total,
        "unit_completed": completed,
        "unit_mastered": mastered,
        "completion_pct": _pct(completed, total),
        "mastery_pct": _pct(mastered, total),
    }


def _streak(active_days: set) -> int:
    if not active_days:
        return 0
    cursor = max(active_days)
    streak = 0
    while cursor in active_days:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def _date(value) -> datetime:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@api.patch("/actions/<int:item_id>")
@jwt_required()
@require_json
def update_action(item_id: int):
    item = (ActionItem.query.join(Source).filter(
        ActionItem.id == item_id, Source.user_id == current_user_id()
    ).one_or_none())
    if item is None:
        abort(404, description="This action item was not found.")
    data = request.get_json() or {}
    if data.get("status") in {"open", "done", "dismissed"}:
        item.status = data["status"]
    if "confirmed" in data:
        item.confirmed = bool(data["confirmed"])
    if "text" in data:
        delete_entity_translations("action_item", item.id)
        item.text = str(data["text"] or "").strip()[:4000]
    db.session.commit()
    return jsonify({"id": item.id, "status": item.status, "confirmed": item.confirmed})
