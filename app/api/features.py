"""Cross-cutting product features: discovery, planning, exports, and PWA APIs."""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from flask import Response, abort, current_app, jsonify, request, send_file
from flask_jwt_extended import jwt_required
from sqlalchemy import or_

from app.api import api
from app.api.helpers import current_user_id, json_load, require_json
from app.extensions import db
from app.models import (
    ActionItem, Attempt, Card, CardState, ChatMessage, Concept, ConceptLink, Course, Decision,
    ExamPlan, MindNode, OpenQuestion, PushSubscription, QuizItem, Review, Section,
    Segment, Source, SourceKind, SourceState, SourceTag, Speaker, Tag, User,
)
from app.services import exports, translate
from app.services.quizzes import normalize_mcq


def _source(source_id: int) -> Source:
    source = Source.query.filter_by(id=source_id, user_id=current_user_id()).one_or_none()
    if source is None:
        abort(404, description="This source was not found.")
    return source


def _download(data: bytes, filename: str, mime: str) -> Response:
    response = Response(data, mimetype=mime)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _slug(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return clean[:80] or "unisyn-export"


# --- Course, tag, and library organization ---------------------------------

@api.get("/courses")
@jwt_required()
def list_courses():
    courses = Course.query.filter_by(user_id=current_user_id()).order_by(Course.name).all()
    return jsonify({"courses": [{
        "id": course.id, "name": course.name,
        "keyterms": json_load(course.keyterms_json, []), "color": course.color,
        "archived": course.archived, "source_count": len(course.sources),
    } for course in courses]})


@api.post("/courses")
@jwt_required()
@require_json
def create_course():
    data = request.get_json() or {}
    name = str(data.get("name") or "").strip()
    if not name:
        abort(400, description="Course name is required.")
    course = Course(
        user_id=current_user_id(), name=name[:200],
        color=str(data.get("color") or "")[:16] or None,
        keyterms_json=json.dumps(_terms(data.get("keyterms")), ensure_ascii=False),
    )
    db.session.add(course); db.session.commit()
    return jsonify({"id": course.id, "name": course.name}), 201


@api.patch("/courses/<int:course_id>")
@jwt_required()
@require_json
def update_course(course_id: int):
    course = Course.query.filter_by(id=course_id, user_id=current_user_id()).one_or_none()
    if course is None: abort(404, description="This course was not found.")
    data = request.get_json() or {}
    if "name" in data:
        course.name = str(data["name"] or "").strip()[:200] or course.name
    if "keyterms" in data:
        course.keyterms_json = json.dumps(_terms(data["keyterms"]), ensure_ascii=False)
    if "color" in data: course.color = str(data["color"] or "")[:16] or None
    if "archived" in data: course.archived = bool(data["archived"])
    db.session.commit()
    return jsonify({"id": course.id, "name": course.name,
                    "keyterms": json_load(course.keyterms_json, [])})


@api.get("/tags")
@jwt_required()
def list_tags():
    tags = Tag.query.filter_by(user_id=current_user_id()).order_by(Tag.name).all()
    return jsonify({"tags": [{"id": tag.id, "name": tag.name, "color": tag.color,
                              "source_count": len(tag.source_links)} for tag in tags]})


def _terms(value) -> list[str]:
    raw = value if isinstance(value, list) else re.split(r"[,\n]", str(value or ""))
    result = []
    for value in raw:
        term = str(value).strip()
        if term and term.casefold() not in {item.casefold() for item in result}:
            result.append(term[:120])
        if len(result) == 100: break
    return result


# --- Concepts and study planning --------------------------------------------

@api.get("/concepts")
@jwt_required()
def concepts():
    values = Concept.query.filter_by(user_id=current_user_id()).order_by(Concept.name).all()
    return jsonify({"concepts": [_concept_payload(value) for value in values]})


@api.get("/concepts/<int:concept_id>")
@jwt_required()
def concept_detail(concept_id: int):
    concept = Concept.query.filter_by(id=concept_id, user_id=current_user_id()).one_or_none()
    if concept is None: abort(404, description="This concept was not found.")
    payload = _concept_payload(concept)
    payload["mentions"] = []
    for link in concept.links:
        source = db.session.get(Source, link.source_id)
        if source is None or source.user_id != current_user_id(): continue
        section = db.session.get(Section, link.section_id) if link.section_id else None
        payload["mentions"].append({
            "source_id": source.id, "source_title": source.title,
            "section_id": section.id if section else None,
            "section_title": section.title if section else None,
            "ts_ms": section.start_ms if section else 0,
            "weight": link.weight,
        })
    return jsonify(payload)


def _concept_payload(concept: Concept) -> dict:
    source_ids = sorted({link.source_id for link in concept.links})
    quiz = QuizItem.query.filter(QuizItem.source_id.in_(source_ids)).all() if source_ids else []
    latest = {}
    if quiz:
        for attempt in Attempt.query.filter(
            Attempt.user_id == current_user_id(),
            Attempt.quiz_item_id.in_([item.id for item in quiz]),
        ).order_by(Attempt.answered_at).all(): latest[attempt.quiz_item_id] = attempt
    attempted = list(latest.values())
    mastery = round(sum(1 for attempt in attempted if attempt.correct) / len(attempted) * 100) if attempted else 0
    return {"id": concept.id, "name": concept.name, "name_my": concept.name_my,
            "source_ids": source_ids, "source_count": len(source_ids), "mastery_pct": mastery}


@api.get("/study-plans")
@jwt_required()
def study_plans():
    plans = ExamPlan.query.filter_by(user_id=current_user_id(), archived=False).order_by(ExamPlan.exam_date).all()
    return jsonify({"plans": [_plan(plan) for plan in plans]})


@api.post("/study-plans")
@jwt_required()
@require_json
def create_study_plan():
    data = request.get_json() or {}
    try: exam_date = datetime.strptime(str(data.get("exam_date")), "%Y-%m-%d").date()
    except ValueError: abort(400, description="Exam date must use YYYY-MM-DD.")
    if exam_date < date.today(): abort(400, description="Choose today or a future exam date.")
    ids = _owned_lecture_ids(data.get("source_ids"))
    if not ids: abort(400, description="Choose at least one lecture source.")
    name = str(data.get("name") or "").strip()[:240] or "Upcoming exam"
    plan = ExamPlan(user_id=current_user_id(), name=name,
                    exam_date=exam_date, source_ids_json=json.dumps(ids))
    db.session.add(plan); db.session.commit()
    return jsonify(_plan(plan)), 201


@api.delete("/study-plans/<int:plan_id>")
@jwt_required()
def delete_study_plan(plan_id: int):
    plan = ExamPlan.query.filter_by(id=plan_id, user_id=current_user_id()).one_or_none()
    if plan is None: abort(404, description="This study plan was not found.")
    db.session.delete(plan); db.session.commit()
    return "", 204


@api.post("/study-plans/<int:plan_id>/sessions/<session_date>/progress")
@jwt_required()
@require_json
def save_study_session_progress(plan_id: int, session_date: str):
    plan = ExamPlan.query.filter_by(id=plan_id, user_id=current_user_id()).one_or_none()
    if plan is None: abort(404, description="This study plan was not found.")
    try: datetime.strptime(session_date, "%Y-%m-%d")
    except ValueError: abort(400, description="Session date must use YYYY-MM-DD.")
    storage = json_load(plan.source_ids_json, {})
    assignments = storage.get("assignments", {}) if isinstance(storage, dict) else {}
    session = assignments.get(session_date)
    if not isinstance(session, dict): abort(404, description="This study session was not found.")
    data = request.get_json() or {}
    item_type = str(data.get("item_type") or "")
    try: item_id = int(data.get("item_id"))
    except (TypeError, ValueError): abort(400, description="Choose a valid study item.")
    assigned_key = "quiz_ids" if item_type == "quiz" else "new_card_ids" if item_type == "card" else None
    assigned_ids = set(session.get(assigned_key, [])) if assigned_key else set()
    if item_type == "card": assigned_ids.update(session.get("review_card_ids", []))
    if item_id not in assigned_ids: abort(400, description="This item is not assigned to that session.")
    completed_key = "completed_quiz_ids" if item_type == "quiz" else "completed_card_ids"
    completed = list(dict.fromkeys([*session.get(completed_key, []), item_id]))
    session[completed_key] = completed

    future_date = next((value for value in sorted(assignments) if value > session_date), None)
    if future_date:
        future = assignments[future_date]
        if item_type == "card" and int(data.get("rating") or 0) <= 2:
            future["review_card_ids"] = list(dict.fromkeys([
                *future.get("review_card_ids", []), item_id,
            ]))
        if item_type == "quiz":
            latest = Attempt.query.filter_by(
                user_id=plan.user_id, quiz_item_id=item_id,
            ).order_by(Attempt.answered_at.desc(), Attempt.id.desc()).first()
            if latest is not None and not latest.correct:
                future["quiz_ids"] = list(dict.fromkeys([*future.get("quiz_ids", []), item_id]))
    plan.source_ids_json = json.dumps(storage)
    db.session.commit()
    return jsonify({"session_date": session_date, "item_type": item_type,
                    "item_id": item_id, "completed": True})


def _owned_lecture_ids(values) -> list[int]:
    if not isinstance(values, (list, tuple, set)):
        return []
    try: ids = {int(value) for value in (values or [])}
    except (TypeError, ValueError): return []
    return [source.id for source in Source.query.filter(
        Source.user_id == current_user_id(), Source.kind == SourceKind.LECTURE,
        Source.state == SourceState.READY, Source.archived.is_(False), Source.id.in_(ids),
    ).order_by(Source.id).all()]


def _plan(plan: ExamPlan) -> dict:
    plan_storage = json_load(plan.source_ids_json, [])
    requested_ids = plan_storage.get("source_ids", []) if isinstance(plan_storage, dict) else plan_storage
    sources = Source.query.filter(
        Source.user_id == plan.user_id, Source.kind == SourceKind.LECTURE,
        Source.state == SourceState.READY, Source.archived.is_(False),
        Source.id.in_(requested_ids),
    ).order_by(Source.title, Source.id).all() if requested_ids else []
    source_ids = [source.id for source in sources]
    cards = Card.query.filter(
        Card.source_id.in_(source_ids), Card.suspended.is_(False),
        Card.flagged_bad.is_(False),
    ).all() if source_ids else []
    quizzes = QuizItem.query.filter(
        QuizItem.source_id.in_(source_ids), QuizItem.flagged.is_(False),
        QuizItem.type == "mcq",
    ).all() if source_ids else []
    card_ids = {card.id for card in cards}
    quiz_ids = {item.id for item in quizzes}
    reviewed_card_ids = {
        card_id for card_id, in db.session.query(Review.card_id).filter(
            Review.user_id == plan.user_id, Review.card_id.in_(card_ids),
        ).distinct().all()
    } if card_ids else set()
    latest_attempts = {}
    if quiz_ids:
        for attempt in Attempt.query.filter(
            Attempt.user_id == plan.user_id, Attempt.quiz_item_id.in_(quiz_ids),
        ).order_by(Attempt.answered_at, Attempt.id).all():
            latest_attempts[attempt.quiz_item_id] = attempt
    attempted_quiz_ids = set(latest_attempts)
    correct_quiz_ids = {
        quiz_id for quiz_id, attempt in latest_attempts.items() if attempt.correct
    }
    weak_quiz_ids = attempted_quiz_ids - correct_quiz_ids
    due_review_ids = {
        card_id for card_id, in db.session.query(CardState.card_id).filter(
            CardState.user_id == plan.user_id, CardState.card_id.in_(card_ids),
            or_(CardState.due_at.is_(None), CardState.due_at <= datetime.now(timezone.utc)),
        ).distinct().all()
    } if card_ids else set()

    remaining_cards = len(card_ids - reviewed_card_ids)
    remaining_quiz = len(quiz_ids - attempted_quiz_ids)
    completed = len(reviewed_card_ids) + len(attempted_quiz_ids)
    total = len(card_ids) + len(quiz_ids)
    remaining = remaining_cards + remaining_quiz
    days = max(1, (plan.exam_date - date.today()).days + 1)
    cram = days <= 3 or remaining / days > 40
    card_cap = 40 if cram else 20
    review_cap = 60 if cram else 30
    daily_new_cards = min(card_cap, math.ceil(remaining_cards / days) if remaining_cards else 0)
    quiz_practice_remaining = remaining_quiz + len(weak_quiz_ids)
    daily_quiz = min(20, math.ceil(quiz_practice_remaining / days) if quiz_practice_remaining else 0)
    daily_reviews = min(review_cap, len(due_review_ids))
    completion_pct = round(completed / max(1, total) * 100)
    projected_completed = min(total, completed + days * (daily_new_cards + daily_quiz))
    projected_coverage_pct = round(projected_completed / max(1, total) * 100)
    source_progress = []
    for source in sources:
        source_card_ids = {card.id for card in cards if card.source_id == source.id}
        source_quiz_ids = {item.id for item in quizzes if item.source_id == source.id}
        source_total = len(source_card_ids) + len(source_quiz_ids)
        source_completed = len(source_card_ids & reviewed_card_ids) + len(source_quiz_ids & attempted_quiz_ids)
        source_attempts = source_quiz_ids & attempted_quiz_ids
        source_correct = source_quiz_ids & correct_quiz_ids
        source_remaining_cards = len(source_card_ids - reviewed_card_ids)
        source_remaining_quiz = len(source_quiz_ids - attempted_quiz_ids)
        source_weak = len(source_quiz_ids & weak_quiz_ids)
        source_progress.append({
            "id": source.id,
            "title": source.title,
            "total_items": source_total,
            "completed_items": source_completed,
            "remaining_items": max(0, source_total - source_completed),
            "completion_pct": round(source_completed / max(1, source_total) * 100),
            "remaining_cards": source_remaining_cards,
            "remaining_quiz": source_remaining_quiz,
            "due_reviews": len(source_card_ids & due_review_ids),
            "weak_quiz": source_weak,
            "quiz_accuracy_pct": round(len(source_correct) / len(source_attempts) * 100)
            if source_attempts else None,
        })
    focus_sources = sorted(
        source_progress,
        key=lambda source: (
            -source["weak_quiz"], -source["due_reviews"],
            source["completion_pct"], -source["remaining_items"], source["title"].casefold(),
        ),
    )
    plan_storage = _ensure_plan_storage(
        plan, plan_storage, source_ids, cards, quizzes, due_review_ids,
        reviewed_card_ids, correct_quiz_ids, weak_quiz_ids,
    )
    schedule = _stored_plan_schedule(plan_storage, cards, quizzes, sources)
    today = next((session for session in schedule if session["date"] == date.today().isoformat()), None)
    today_tasks = _today_session_tasks(today)
    estimated_minutes = sum(task["minutes"] for task in today_tasks)
    break_minutes = 5 if estimated_minutes >= 35 else 0
    estimated_minutes += break_minutes
    quiz_accuracy = round(len(correct_quiz_ids) / len(attempted_quiz_ids) * 100) if attempted_quiz_ids else None
    if remaining == 0 and not weak_quiz_ids:
        phase, strategy = "Maintenance", "Keep only the scheduled reviews. Your coverage work is complete."
    elif cram:
        phase, strategy = "Cram safely", "Cover every lecture once, then spend the remaining time on retrieval and mistakes."
    elif completion_pct < 35:
        phase, strategy = "Build foundations", "Learn small card batches, then test them immediately with practice questions."
    elif weak_quiz_ids or completion_pct < 75:
        phase, strategy = "Guided practice", "Prioritize weak quiz areas while preserving spaced-review intervals."
    else:
        phase, strategy = "Consolidate", "Use closed-book practice and spaced reviews; avoid unnecessary rereading."
    return {
        "id": plan.id, "name": plan.name, "exam_date": plan.exam_date.isoformat(),
        "days_remaining": max(0, (plan.exam_date - date.today()).days),
        "source_ids": source_ids, "source_count": len(source_ids), "remaining_items": remaining,
        "practice_items_remaining": remaining + len(weak_quiz_ids),
        "total_items": total, "completed_items": completed,
        "completion_pct": completion_pct,
        "daily_reviews": daily_reviews,
        "daily_new_cards": daily_new_cards,
        "daily_quiz": daily_quiz,
        "estimated_minutes": estimated_minutes,
        "break_minutes": break_minutes,
        "cram_mode": cram,
        "projected_coverage_pct": projected_coverage_pct,
        "phase": phase,
        "strategy": strategy,
        "quiz_accuracy_pct": quiz_accuracy,
        "weak_quiz_count": len(weak_quiz_ids),
        "today_tasks": today_tasks,
        "schedule": schedule,
        "schedule_days_total": days,
        "sources": focus_sources,
    }


def _ensure_plan_storage(
    plan: ExamPlan,
    storage,
    source_ids: list[int],
    cards: list[Card],
    quizzes: list[QuizItem],
    due_review_ids: set[int],
    reviewed_card_ids: set[int],
    correct_quiz_ids: set[int],
    weak_quiz_ids: set[int],
) -> dict:
    if isinstance(storage, dict) and isinstance(storage.get("assignments"), dict):
        return storage
    total_days = max(1, min(366, (plan.exam_date - date.today()).days + 1))
    dates = [(date.today() + timedelta(days=offset)).isoformat() for offset in range(total_days)]
    assignments = {value: {
        "new_card_ids": [], "review_card_ids": [], "quiz_ids": [],
        "completed_card_ids": [], "completed_quiz_ids": [],
    } for value in dates}
    learning_days = max(1, min(total_days, math.ceil(total_days * .6)))
    new_cards = [
        card.id for card in cards
        if card.id not in reviewed_card_ids and card.id not in due_review_ids
    ]
    quiz_work = [item.id for item in quizzes if item.id in weak_quiz_ids]
    quiz_work.extend(item.id for item in quizzes if item.id not in correct_quiz_ids and item.id not in quiz_work)
    card_batch = max(1, math.ceil(len(new_cards) / learning_days)) if new_cards else 0
    quiz_batch = max(1, math.ceil(len(quiz_work) / learning_days)) if quiz_work else 0
    for offset in range(learning_days):
        assigned_cards = new_cards[offset * card_batch:(offset + 1) * card_batch]
        assigned_quiz = quiz_work[offset * quiz_batch:(offset + 1) * quiz_batch]
        assignments[dates[offset]]["new_card_ids"] = assigned_cards
        assignments[dates[offset]]["quiz_ids"] = assigned_quiz
        for interval in (1, 3, 7):
            if offset + interval < total_days:
                review_ids = assignments[dates[offset + interval]]["review_card_ids"]
                assignments[dates[offset + interval]]["review_card_ids"] = list(dict.fromkeys([
                    *review_ids, *assigned_cards,
                ]))
    assignments[dates[0]]["review_card_ids"] = list(dict.fromkeys([
        *assignments[dates[0]]["review_card_ids"], *sorted(due_review_ids),
    ]))
    storage = {"version": 1, "source_ids": source_ids, "assignments": assignments}
    plan.source_ids_json = json.dumps(storage)
    db.session.commit()
    return storage


def _stored_plan_schedule(storage: dict, cards: list[Card], quizzes: list[QuizItem], sources: list[Source]) -> list[dict]:
    assignments = storage.get("assignments", {})
    all_dates = sorted(assignments)
    today_value = date.today().isoformat()
    today_index = next((index for index, value in enumerate(all_dates) if value >= today_value), len(all_dates) - 1)
    start = max(0, today_index - 3)
    visible_dates = all_dates[start:start + 14]
    card_map = {card.id: card for card in cards}
    quiz_map = {item.id: item for item in quizzes}
    source_map = {source.id: source for source in sources}
    schedule = []
    for value in visible_dates:
        raw = assignments[value]
        new_ids = [item_id for item_id in raw.get("new_card_ids", []) if item_id in card_map]
        review_ids = [item_id for item_id in raw.get("review_card_ids", []) if item_id in card_map and item_id not in new_ids]
        quiz_ids = [item_id for item_id in raw.get("quiz_ids", []) if item_id in quiz_map]
        completed_cards = set(raw.get("completed_card_ids", []))
        completed_quiz = set(raw.get("completed_quiz_ids", []))
        assigned_card_ids = [*review_ids, *new_ids]
        completed_count = len(set(assigned_card_ids) & completed_cards) + len(set(quiz_ids) & completed_quiz)
        total_count = len(assigned_card_ids) + len(quiz_ids)
        cards_payload = []
        for item_id in assigned_card_ids:
            card = card_map[item_id]
            cards_payload.append({
                "id": card.id, "source_id": card.source_id,
                "source_title": source_map[card.source_id].title,
                "front": card.front, "back": card.back, "ts_ms": card.ts_ms,
                "assignment_type": "review" if item_id in review_ids else "new",
                "completed": item_id in completed_cards,
                "fsrs": json.loads(card.state.fsrs_json) if card.state and card.state.fsrs_json else None,
            })
        quiz_payload = []
        for item_id in quiz_ids:
            item = quiz_map[item_id]
            normalized = normalize_mcq(json.loads(item.options_json or "[]"), item.answer)
            if not normalized: continue
            options, answer = normalized
            quiz_payload.append({
                "id": item.id, "source_id": item.source_id,
                "source_title": source_map[item.source_id].title,
                "stem": item.stem, "options": options, "answer": answer,
                "explanation": item.explanation, "completed": item.id in completed_quiz,
            })
        session_date = datetime.strptime(value, "%Y-%m-%d").date()
        status = "rest" if not total_count else "complete" if completed_count >= total_count else "missed" if value < today_value else "today" if value == today_value else "upcoming"
        minutes = len(review_ids) + len(new_ids) * 2 + len(quiz_ids) * 2
        source_titles = list(dict.fromkeys([
            *[card_map[item_id].source.title for item_id in assigned_card_ids],
            *[quiz_map[item_id].source.title for item_id in quiz_ids],
        ]))
        schedule.append({
            "date": value,
            "label": "Today" if value == today_value else "Tomorrow" if value == (date.today() + timedelta(days=1)).isoformat() else session_date.strftime("%a"),
            "status": status, "reviews": len(review_ids), "new_cards": len(new_ids),
            "quiz": len(quiz_ids), "estimated_minutes": minutes + (5 if minutes >= 35 else 0),
            "completed_count": completed_count, "total_count": total_count,
            "completion_pct": round(completed_count / max(1, total_count) * 100),
            "new_cards_remaining": len(set(new_ids) - completed_cards),
            "reviews_remaining": len(set(review_ids) - completed_cards),
            "quiz_remaining": len(set(quiz_ids) - completed_quiz),
            "source_titles": source_titles, "cards": cards_payload, "quiz_items": quiz_payload,
            "recap": {
                "cards": [card_map[item_id].front for item_id in assigned_card_ids if item_id in completed_cards],
                "quiz": [quiz_map[item_id].stem for item_id in quiz_ids if item_id in completed_quiz],
            },
        })
    return schedule


def _today_session_tasks(today: dict | None) -> list[dict]:
    if not today: return []
    tasks = []
    values = (
        ("review", "Spaced review", today["reviews_remaining"], "review cards", 1, "cards"),
        ("cards", "Active-recall flashcards", today["new_cards_remaining"], "new cards", 2, "cards"),
        ("quiz", "Closed-book practice", today["quiz_remaining"], "questions", 2, "quiz"),
    )
    for kind, title, count, unit, minutes, icon in values:
        if not count: continue
        tasks.append({
            "id": f"{today['date']}-{kind}", "kind": kind, "title": title,
            "description": "Complete this assignment here. UniSync will remember it for this day.",
            "count": count, "unit": unit, "minutes": count * minutes,
            "action": "session", "session_date": today["date"], "start_kind": kind,
            "icon": icon,
        })
    return tasks


# --- Search and transcript-grounded Q&A ------------------------------------

@api.get("/search")
@jwt_required()
def search():
    query = str(request.args.get("q") or "").strip()
    if len(query) < 2: return jsonify({"query": query, "results": []})
    sources = Source.query.filter_by(user_id=current_user_id())
    kind = request.args.get("kind")
    if kind in {SourceKind.LECTURE, SourceKind.MEETING}: sources = sources.filter_by(kind=kind)
    lang = request.args.get("lang")
    if lang: sources = sources.filter_by(lang=lang[:8])
    source_map = {source.id: source for source in sources.all()}
    if not source_map: return jsonify({"query": query, "results": []})
    ids, pattern, results = list(source_map), f"%{query}%", []

    def add(item_type, rows, text_field="text", ts_field="ts_ms"):
        for row in rows:
            text = getattr(row, text_field) or ""
            source = source_map[row.source_id]
            results.append({"type": item_type, "id": row.id, "source_id": source.id,
                            "source_title": source.title, "source_kind": source.kind,
                            "text": text, "snippet": _snippet(text, query),
                            "ts_ms": getattr(row, ts_field, 0) or 0})

    add("transcript", Segment.query.filter(Segment.source_id.in_(ids), Segment.text.ilike(pattern)).limit(30), "text", "start_ms")
    add("section", Section.query.filter(Section.source_id.in_(ids), or_(Section.title.ilike(pattern), Section.summary_md.ilike(pattern))).limit(20), "summary_md", "start_ms")
    add("card", Card.query.filter(Card.source_id.in_(ids), or_(Card.front.ilike(pattern), Card.back.ilike(pattern))).limit(20), "front")
    add("action", ActionItem.query.filter(ActionItem.source_id.in_(ids), ActionItem.text.ilike(pattern)).limit(20))
    add("decision", Decision.query.filter(Decision.source_id.in_(ids), Decision.text.ilike(pattern)).limit(20))
    results.sort(key=lambda item: (item["source_title"].casefold(), item["ts_ms"]))
    return jsonify({"query": query, "results": results[:75]})


def _snippet(text: str, query: str, width: int = 190) -> str:
    index = text.casefold().find(query.casefold())
    if index < 0: return text[:width]
    start = max(0, index - width // 3)
    return ("…" if start else "") + text[start:start + width] + ("…" if start + width < len(text) else "")


@api.get("/sources/<int:source_id>/chat")
@jwt_required()
def chat_history(source_id: int):
    source = _source(source_id)
    rows = ChatMessage.query.filter_by(user_id=current_user_id(), source_id=source.id).order_by(ChatMessage.created_at).all()
    return jsonify({"messages": [{"id": row.id, "role": row.role, "text": row.text,
                                  "citations": json_load(row.citations_json, [])} for row in rows]})


@api.post("/sources/<int:source_id>/chat")
@jwt_required()
@require_json
def ask_source(source_id: int):
    source = _source(source_id)
    question = str((request.get_json() or {}).get("question") or "").strip()
    if not question: abort(400, description="Ask a question about this source.")
    if len(question) > 4000: abort(413, description="Questions are limited to 4,000 characters.")
    previous = ChatMessage.query.filter_by(
        user_id=current_user_id(), source_id=source.id,
    ).order_by(ChatMessage.created_at.desc()).limit(8).all()
    history = [{"role": row.role, "text": row.text} for row in reversed(previous)]
    from app.services.chat import answer_question
    reply = answer_question(source, question, history)
    user_row = ChatMessage(user_id=current_user_id(), source_id=source.id, role="user", text=question)
    answer_row = ChatMessage(user_id=current_user_id(), source_id=source.id, role="assistant", text=reply.answer,
                             citations_json=json.dumps(reply.citations, ensure_ascii=False))
    db.session.add_all([user_row, answer_row]); db.session.commit()
    return jsonify({"answer": reply.answer, "citations": reply.citations,
                    "scope": reply.scope, "accepted": reply.accepted}), 201


# --- Source correction, safety, and carry-forward ---------------------------

@api.post("/sources/<int:source_id>/regenerate")
@jwt_required()
def regenerate(source_id: int):
    source = _source(source_id)
    if source.state != SourceState.READY: abort(409, description="Wait until this source is ready.")
    source.state, source.pct = SourceState.GENERATING, 70
    db.session.commit()
    from app.tasks.pipeline import regenerate_source
    regenerate_source(source.id)
    return jsonify({"source_id": source.id, "state": source.state}), 202


@api.post("/segments/<int:segment_id>/split")
@jwt_required()
@require_json
def split_segment(segment_id: int):
    segment = Segment.query.join(Source).filter(Segment.id == segment_id, Source.user_id == current_user_id()).one_or_none()
    if segment is None: abort(404, description="This transcript segment was not found.")
    data = request.get_json() or {}
    offset = int(data.get("offset") or 0)
    if offset <= 0 or offset >= len(segment.text): abort(400, description="Choose a split point inside the segment text.")
    left, right = segment.text[:offset].strip(), segment.text[offset:].strip()
    if not left or not right: abort(400, description="Both split segments need text.")
    ratio = offset / len(segment.text)
    midpoint = segment.start_ms + round((segment.end_ms - segment.start_ms) * ratio)
    new = Segment(source_id=segment.source_id, idx=segment.idx + 1, start_ms=midpoint,
                  end_ms=segment.end_ms, speaker_id=segment.speaker_id, text=right, edited=True)
    segment.text, segment.end_ms, segment.edited = left, midpoint, True
    later = Segment.query.filter(Segment.source_id == segment.source_id, Segment.idx > segment.idx).all()
    for item in later: item.idx += 1
    db.session.add(new); db.session.commit()
    return jsonify({"left_id": segment.id, "right_id": new.id}), 201


@api.post("/segments/<int:segment_id>/merge-next")
@jwt_required()
def merge_segment(segment_id: int):
    segment = Segment.query.join(Source).filter(Segment.id == segment_id, Source.user_id == current_user_id()).one_or_none()
    if segment is None: abort(404, description="This transcript segment was not found.")
    next_segment = Segment.query.filter(Segment.source_id == segment.source_id, Segment.idx > segment.idx).order_by(Segment.idx).first()
    if next_segment is None: abort(409, description="There is no following segment to merge.")
    segment.text = f"{segment.text.rstrip()} {next_segment.text.lstrip()}"
    segment.end_ms, segment.edited = next_segment.end_ms, True
    db.session.delete(next_segment); db.session.commit()
    return jsonify({"id": segment.id, "text": segment.text, "end_ms": segment.end_ms})


PII_PATTERNS = {
    "email": re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
    "phone": re.compile(r"(?<!\w)(?:\+?\d[\d ()-]{7,}\d)"),
    "card": re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
}


@api.post("/sources/<int:source_id>/pii")
@jwt_required()
@require_json
def redact_pii(source_id: int):
    source = _source(source_id)
    mode = str((request.get_json() or {}).get("mode") or "highlight")
    if mode not in {"highlight", "mask"}: abort(400, description="Choose highlight or mask.")
    matches = []
    for segment in source.segments:
        text = segment.text
        for category, pattern in PII_PATTERNS.items():
            for found in pattern.finditer(text):
                matches.append({"segment_id": segment.id, "category": category,
                                "text": found.group(0), "ts_ms": segment.start_ms})
            if mode == "mask": text = pattern.sub(f"[{category.upper()} REDACTED]", text)
        if mode == "mask" and text != segment.text:
            segment.text, segment.edited = text, True
    if mode == "mask": db.session.commit()
    return jsonify({"mode": mode, "matches": matches, "count": len(matches)})


@api.get("/sources/<int:source_id>/agenda")
@jwt_required()
def meeting_agenda(source_id: int):
    source = _source(source_id)
    if source.kind != SourceKind.MEETING: abort(400, description="Agenda carry-forward is for meetings.")
    previous = Source.query.filter(Source.user_id == source.user_id, Source.kind == SourceKind.MEETING,
                                   Source.id != source.id, Source.created_at < source.created_at).order_by(Source.created_at.desc()).first()
    questions = OpenQuestion.query.filter_by(source_id=previous.id, resolved=False).all() if previous else []
    return jsonify({"previous_source_id": previous.id if previous else None,
                    "questions": [{"id": item.id, "text": item.text, "ts_ms": item.ts_ms} for item in questions]})


# --- Exports ----------------------------------------------------------------

@api.get("/sources/<int:source_id>/export/<fmt>")
@jwt_required()
def export_source(source_id: int, fmt: str):
    source = _source(source_id)
    base = _slug(source.title)
    if fmt == "markdown" and source.kind == SourceKind.LECTURE:
        return _download(exports.study_markdown(source, request.host_url.rstrip("/")), f"{base}-study-notes.md", "text/markdown")
    if fmt == "pdf":
        translations = translate.load_source_translations(source, "my")
        try:
            if source.kind == SourceKind.LECTURE:
                data = exports.lecture_study_notes_pdf(source, translations)
                filename = f"{base}-detailed-study-notes.pdf"
            else:
                data = exports.meeting_minutes_pdf(source, translations)
                filename = f"{base}-detailed-meeting-minutes.pdf"
        except RuntimeError as exc: abort(503, description=str(exc))
        return _download(data, filename, "application/pdf")
    abort(404, description="This export format is not available.")


@api.get("/sources/<int:source_id>/glossary")
@jwt_required()
def glossary(source_id: int):
    source = _source(source_id)
    terms = []
    for section in source.sections:
        terms.extend(json_load(section.terms_json, []))
    unique = {}
    for term in terms:
        name = str(term.get("term") or "").strip()
        if name: unique[name.casefold()] = term
    return jsonify({"terms": list(unique.values())})


# --- Web Push ---------------------------------------------------------------

@api.get("/push/config")
@jwt_required()
def push_config():
    key = current_app.config.get("VAPID_PUBLIC_KEY", "")
    return jsonify({"configured": bool(key), "public_key": key})


@api.post("/tts")
@jwt_required()
@require_json
def text_to_speech():
    text = str((request.get_json() or {}).get("text") or "").strip()
    if not text: abort(400, description="Choose some text to read aloud.")
    if len(text) > 5000: abort(413, description="Read-aloud is limited to 5,000 characters at a time.")
    api_key = current_app.config.get("ELEVENLABS_API_KEY")
    if not api_key: abort(503, description="Server read-aloud is not configured.")
    voice = current_app.config["ELEVENLABS_TTS_VOICE_ID"]
    model = current_app.config["ELEVENLABS_TTS_MODEL"]
    digest = hashlib.sha256(f"{voice}:{model}:{text}".encode()).hexdigest()
    path = Path(current_app.config["TTS_DIR"]) / f"{digest}.mp3"
    if not path.exists():
        import httpx
        try:
            response = httpx.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                params={"output_format": "mp3_44100_128"},
                headers={"xi-api-key": api_key, "Content-Type": "application/json"},
                json={"text": text, "model_id": model}, timeout=120,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            abort(502, description="Read-aloud could not be generated. Try again shortly.")
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(response.content); temporary.replace(path)
    return send_file(path, mimetype="audio/mpeg", conditional=True, etag=True)


@api.post("/push/subscriptions")
@jwt_required()
@require_json
def subscribe_push():
    data = request.get_json() or {}
    endpoint, keys = str(data.get("endpoint") or ""), data.get("keys") or {}
    if not endpoint or not keys.get("p256dh") or not keys.get("auth"):
        abort(400, description="The browser push subscription is incomplete.")
    row = PushSubscription.query.filter_by(user_id=current_user_id(), endpoint=endpoint).one_or_none()
    if row is None:
        row = PushSubscription(user_id=current_user_id(), endpoint=endpoint,
                               p256dh=str(keys["p256dh"]), auth=str(keys["auth"]))
        db.session.add(row)
    else:
        row.p256dh, row.auth = str(keys["p256dh"]), str(keys["auth"])
        row.last_used_at = datetime.now(timezone.utc)
    db.session.commit()
    return jsonify({"subscribed": True}), 201


@api.delete("/push/subscriptions")
@jwt_required()
@require_json
def unsubscribe_push():
    endpoint = str((request.get_json() or {}).get("endpoint") or "")
    PushSubscription.query.filter_by(user_id=current_user_id(), endpoint=endpoint).delete()
    db.session.commit()
    return "", 204
