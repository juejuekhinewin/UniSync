"""Lazy, cached translations for generated source content."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import and_, or_

from app.config import Config
from app.extensions import db
from app.models import (
    ActionItem, Commitment, Decision, MindNode, OpenQuestion, Translation,
)
from app.services.deepseek import complete_json
from app.services.prompts import TRANSLATE_SYSTEM


MYANMAR_LANGS = {"my", "mya", "bur", "mm"}


def is_myanmar_language(lang: str | None) -> bool:
    base = (lang or "").lower().replace("_", "-").split("-", 1)[0]
    return base in MYANMAR_LANGS


@dataclass(frozen=True, slots=True)
class TextTarget:
    entity_type: str
    entity_id: int
    field: str
    text: str

    @property
    def key(self) -> str:
        return f"{self.entity_type}.{self.entity_id}.{self.field}"


def source_targets(source) -> list[TextTarget]:
    targets: list[TextTarget] = []

    def add(entity_type: str, entity_id: int, field: str, value) -> None:
        text = str(value or "").strip()
        if text:
            targets.append(TextTarget(entity_type, entity_id, field, text))

    add("source", source.id, "summary_md", source.summary_md)
    if source.kind == "meeting":
        for model, entity_type in (
            (ActionItem, "action_item"),
            (Decision, "decision"),
            (OpenQuestion, "open_question"),
            (Commitment, "commitment"),
        ):
            for item in model.query.filter_by(source_id=source.id).all():
                add(entity_type, item.id, "text", item.text)
        return targets

    for section in source.sections:
        add("section", section.id, "title", section.title)
        add("section", section.id, "summary_md", section.summary_md)
        for index, term in enumerate(json.loads(section.terms_json or "[]")):
            if isinstance(term, dict):
                add("section", section.id, f"term_{index}", term.get("term"))
                add("section", section.id, f"definition_{index}", term.get("definition"))
    for card in source.cards:
        add("card", card.id, "front", card.front)
        add("card", card.id, "back", card.back)
    for item in source.quiz_items:
        add("quiz_item", item.id, "stem", item.stem)
        add("quiz_item", item.id, "answer", item.answer)
        add("quiz_item", item.id, "explanation", item.explanation)
        for index, option in enumerate(json.loads(item.options_json or "[]")):
            add("quiz_item", item.id, f"option_{index}", option)
    for node in MindNode.query.filter_by(source_id=source.id).all():
        add("mind_node", node.id, "label", node.label)
        add("mind_node", node.id, "note", node.note)
    return targets


def load_source_translations(source, lang: str = "my") -> dict[tuple[str, int, str], str]:
    targets = source_targets(source)
    grouped: dict[str, set[int]] = defaultdict(set)
    for target in targets:
        grouped[target.entity_type].add(target.entity_id)
    if not grouped:
        return {}
    clauses = [
        and_(Translation.entity_type == entity_type, Translation.entity_id.in_(entity_ids))
        for entity_type, entity_ids in grouped.items()
    ]
    rows = Translation.query.filter(Translation.lang == lang, or_(*clauses)).all()
    allowed = {(x.entity_type, x.entity_id, x.field) for x in targets}
    return {
        (row.entity_type, row.entity_id, row.field): row.text
        for row in rows
        if (row.entity_type, row.entity_id, row.field) in allowed
    }


def translate_source(source, lang: str = "my") -> dict[tuple[str, int, str], str]:
    targets = source_targets(source)
    cached = load_source_translations(source, lang)
    missing = [
        target for target in targets
        if (target.entity_type, target.entity_id, target.field) not in cached
    ]
    if missing:
        payload = {target.key: target.text for target in missing}
        result = complete_json(
            TRANSLATE_SYSTEM,
            json.dumps(payload, ensure_ascii=False),
            max_tokens=Config.DEEPSEEK_GENERATION_MAX_TOKENS,
            thinking=False,
        )
        by_key = {target.key: target for target in missing}
        for key, value in result.data.items():
            target = by_key.get(key)
            text = str(value or "").strip()
            if target is None or not text:
                continue
            row = Translation(
                entity_type=target.entity_type,
                entity_id=target.entity_id,
                lang=lang,
                field=target.field,
                text=text,
            )
            db.session.add(row)
        db.session.commit()
        cached = load_source_translations(source, lang)
    return cached


def delete_source_translations(source) -> None:
    targets = source_targets(source)
    keys = {(x.entity_type, x.entity_id) for x in targets}
    for entity_type, entity_id in keys:
        Translation.query.filter_by(
            entity_type=entity_type, entity_id=entity_id
        ).delete(synchronize_session=False)


def delete_entity_translations(entity_type: str, entity_id: int) -> None:
    Translation.query.filter_by(
        entity_type=entity_type, entity_id=entity_id
    ).delete(synchronize_session=False)
