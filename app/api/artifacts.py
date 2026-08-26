"""User-owned CRUD endpoints for generated lecture and meeting artifacts."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from flask import abort, jsonify, request
from flask_jwt_extended import jwt_required

from app.api import api
from app.api.helpers import current_user_id, require_json
from app.extensions import db
from app.models import (
    ActionItem, Card, Commitment, Decision, MindNode, OpenQuestion, QuizItem,
    Section, Source, Speaker,
)
from app.services.quizzes import normalize_mcq
from app.services.myanmar import normalize_text
from app.services.translate import delete_entity_translations


@dataclass(frozen=True)
class ArtifactSpec:
    model: type
    required: tuple[str, ...]
    fields: tuple[str, ...]


SPECS = {
    "sections": ArtifactSpec(Section, ("title",), ("title", "summary", "start_ms", "end_ms", "order", "terms")),
    "cards": ArtifactSpec(Card, ("front", "back"), ("front", "back", "ts_ms", "difficulty", "suspended", "flagged_bad", "section_id")),
    "quiz": ArtifactSpec(QuizItem, ("stem", "answer"), ("type", "stem", "options", "answer", "explanation", "ts_ms", "bloom", "section_id")),
    "actions": ArtifactSpec(ActionItem, ("text",), ("text", "owner_speaker_id", "due_date", "ts_ms", "confidence", "status", "confirmed")),
    "decisions": ArtifactSpec(Decision, ("text",), ("text", "ts_ms")),
    "questions": ArtifactSpec(OpenQuestion, ("text",), ("text", "ts_ms", "resolved")),
    "commitments": ArtifactSpec(Commitment, ("text",), ("text", "owner_speaker_id", "soft_deadline", "ts_ms")),
    "mindnodes": ArtifactSpec(MindNode, ("label",), ("label", "note", "ts_ms", "parent_id", "order", "depth")),
}

SOURCE_KINDS = {
    "lecture": {"sections", "cards", "quiz", "mindnodes"},
    "meeting": {"actions", "decisions", "questions", "commitments"},
}

ENTITY_TYPES = {
    "sections": "section", "cards": "card", "quiz": "quiz_item",
    "actions": "action_item", "decisions": "decision",
    "questions": "open_question", "commitments": "commitment",
    "mindnodes": "mind_node",
}


def _owned_source(source_id: int) -> Source:
    source = Source.query.filter_by(id=source_id, user_id=current_user_id()).one_or_none()
    if source is None:
        abort(404, description="This source was not found.")
    return source


def _owned_item(kind: str, item_id: int):
    spec = SPECS.get(kind)
    if spec is None:
        abort(404, description="This artifact type was not found.")
    item = (spec.model.query.join(Source, spec.model.source_id == Source.id).filter(
        spec.model.id == item_id, Source.user_id == current_user_id()
    ).one_or_none())
    if item is None:
        abort(404, description="This item was not found.")
    return spec, item, item.source_id


@api.get("/sources/<int:source_id>/summary")
@jwt_required()
def get_summary(source_id: int):
    source = _owned_source(source_id)
    return jsonify({"source_id": source.id, "summary": source.summary_md or ""})


@api.put("/sources/<int:source_id>/summary")
@jwt_required()
@require_json
def put_summary(source_id: int):
    source = _owned_source(source_id)
    summary = str((request.get_json() or {}).get("summary") or "").strip()
    if not summary:
        abort(400, description="Write a summary before saving.")
    delete_entity_translations("source", source.id)
    source.summary_md = summary[:12000]
    db.session.commit()
    return jsonify({"source_id": source.id, "summary": source.summary_md})


@api.delete("/sources/<int:source_id>/summary")
@jwt_required()
def delete_summary(source_id: int):
    source = _owned_source(source_id)
    delete_entity_translations("source", source.id)
    source.summary_md = None
    db.session.commit()
    return "", 204


@api.post("/sources/<int:source_id>/artifacts/<kind>")
@jwt_required()
@require_json
def create_artifact(source_id: int, kind: str):
    source = _owned_source(source_id)
    spec = SPECS.get(kind)
    if spec is None:
        abort(404, description="This artifact type was not found.")
    if kind not in SOURCE_KINDS.get(source.kind, set()):
        abort(400, description=f"{kind.title()} cannot be added to a {source.kind}.")
    data = request.get_json() or {}
    for field in spec.required:
        if not str(data.get(field) or "").strip():
            abort(400, description=f"{field.replace('_', ' ').title()} is required.")
    item = spec.model(source_id=source.id)
    if kind in {"cards", "mindnodes"}:
        item.user_created = True
    _apply(item, source, kind, data, creating=True)
    db.session.add(item)
    db.session.commit()
    return jsonify(_serialize(kind, item)), 201


@api.patch("/artifacts/<kind>/<int:item_id>")
@jwt_required()
@require_json
def update_artifact(kind: str, item_id: int):
    _, item, source_id = _owned_item(kind, item_id)
    source = _owned_source(source_id)
    if kind not in SOURCE_KINDS.get(source.kind, set()):
        abort(400, description=f"{kind.title()} cannot be added to a {source.kind}.")
    _apply(item, source, kind, request.get_json() or {}, creating=False)
    delete_entity_translations(ENTITY_TYPES[kind], item.id)
    db.session.commit()
    return jsonify(_serialize(kind, item))


@api.delete("/artifacts/<kind>/<int:item_id>")
@jwt_required()
def delete_artifact(kind: str, item_id: int):
    _, item, _ = _owned_item(kind, item_id)
    delete_entity_translations(ENTITY_TYPES[kind], item.id)
    db.session.delete(item)
    db.session.commit()
    return "", 204


def _apply(item, source: Source, kind: str, data: dict[str, Any], *, creating: bool) -> None:
    spec = SPECS[kind]
    unknown = set(data) - set(spec.fields)
    if unknown:
        abort(400, description=f"Unknown fields: {', '.join(sorted(unknown))}.")

    text_limits = {
        "title": 400, "front": 4000, "back": 4000, "stem": 4000,
        "answer": 4000, "explanation": 4000, "text": 4000,
        "summary": 12000, "label": 400, "note": 4000, "soft_deadline": 120,
    }
    for field, limit in text_limits.items():
        if field in data:
            value = normalize_text(str(data[field] or "")).strip()
            if field in spec.required and not value:
                abort(400, description=f"{field.replace('_', ' ').title()} cannot be empty.")
            target = "summary_md" if field == "summary" else field
            setattr(item, target, value[:limit])

    duration_ms = max(0, int(source.duration_s * 1000))
    for field in ("ts_ms", "start_ms", "end_ms"):
        if field in data:
            value = _integer(data[field], field, 0)
            setattr(item, field, min(value, duration_ms) if duration_ms else value)
    for field in ("order", "depth"):
        if field in data:
            setattr(item, field, _integer(data[field], field, 0))
    if creating and kind == "sections" and "order" not in data:
        item.order = Section.query.filter_by(source_id=source.id).count()

    if "difficulty" in data:
        item.difficulty = min(5, max(1, _integer(data["difficulty"], "difficulty", 3)))
    if "confidence" in data:
        try:
            item.confidence = min(1.0, max(0.0, float(data["confidence"])))
        except (TypeError, ValueError):
            abort(400, description="Confidence must be a number from 0 to 1.")
    for field in ("suspended", "flagged_bad", "confirmed", "resolved"):
        if field in data:
            setattr(item, field, bool(data[field]))

    if "type" in data:
        if data["type"] != "mcq":
            abort(400, description="Quiz questions must be four-option MCQs.")
        item.type = "mcq"
    if "bloom" in data:
        if data["bloom"] not in {"recall", "apply", "analyze"}:
            abort(400, description="Choose a valid Bloom level.")
        item.bloom = data["bloom"]
    if "status" in data:
        if data["status"] not in {"open", "done", "dismissed"}:
            abort(400, description="Choose a valid action status.")
        item.status = data["status"]
    if "options" in data:
        options = data["options"] if isinstance(data["options"], list) else []
        item.options_json = json.dumps([str(x).strip()[:1000] for x in options if str(x).strip()], ensure_ascii=False)
    if "terms" in data:
        terms = data["terms"] if isinstance(data["terms"], list) else []
        clean = []
        for raw in terms[:100]:
            if isinstance(raw, dict) and str(raw.get("term") or "").strip():
                clean.append({"term": str(raw["term"]).strip()[:300], "definition": str(raw.get("definition") or "").strip()[:2000]})
        item.terms_json = json.dumps(clean, ensure_ascii=False)
    if "due_date" in data:
        item.due_date = _date(data["due_date"])
    for field in ("owner_speaker_id", "section_id", "parent_id"):
        if field in data:
            setattr(item, field, _related_id(source, field, data[field], item))
    if kind == "quiz":
        normalized = normalize_mcq(json.loads(item.options_json or "[]"), item.answer)
        if normalized is None:
            abort(400, description="Quiz questions require exactly four unique options and an answer matching one option.")
        options, answer = normalized
        item.type = "mcq"
        item.options_json = json.dumps(options, ensure_ascii=False)
        item.answer = answer


def _integer(value, field: str, default: int) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        if value in (None, ""):
            return default
        abort(400, description=f"{field.replace('_', ' ').title()} must be a number.")


def _date(value):
    if value in (None, ""):
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        abort(400, description="Due date must use YYYY-MM-DD.")


def _related_id(source: Source, field: str, value, item) -> int | None:
    if value in (None, ""):
        return None
    try:
        related_id = int(value)
    except (TypeError, ValueError):
        abort(400, description=f"{field.replace('_', ' ').title()} must be a number.")
    model = {"owner_speaker_id": Speaker, "section_id": Section, "parent_id": MindNode}[field]
    related = model.query.filter_by(id=related_id, source_id=source.id).one_or_none()
    if related is None or (field == "parent_id" and getattr(item, "id", None) == related_id):
        abort(400, description=f"Choose a {field.replace('_id', '').replace('_', ' ')} from this source.")
    return related_id


def _serialize(kind: str, item) -> dict:
    data = {"id": item.id, "source_id": item.source_id}
    for field in SPECS[kind].fields:
        target = "summary_md" if field == "summary" else field
        value = getattr(item, target, None)
        if field == "due_date":
            value = value.isoformat() if value else None
        elif field == "options":
            value = json.loads(item.options_json or "[]")
        elif field == "terms":
            value = json.loads(item.terms_json or "[]")
        data[field] = value
    return data
