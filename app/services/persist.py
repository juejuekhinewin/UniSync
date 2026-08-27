"""Write validated transcript and artifact objects to the relational model."""
from __future__ import annotations

import json

from app.extensions import db
from app.models import (
    ActionItem, Card, Commitment, Concept, ConceptLink, Decision, MindNode,
    OpenQuestion, QuizItem, Section, Segment, Source, Speaker,
)
from app.services.translate import delete_source_translations


def transcript(source: Source, result, *, raw_words: dict | None = None,
               lang: str | None = None, lang_confidence: float | None = None) -> None:
    source.segments.clear()
    source.speakers.clear()
    db.session.flush()
    by_label: dict[str, Speaker] = {}
    for stat in result.speakers:
        speaker = Speaker(
            source_id=source.id, label=stat.label, talk_ms=stat.talk_ms,
            sample_start_ms=stat.sample_start_ms, sample_end_ms=stat.sample_end_ms,
        )
        db.session.add(speaker)
        by_label[stat.label] = speaker
    db.session.flush()
    for idx, item in enumerate(result.segments):
        db.session.add(Segment(
            source_id=source.id, idx=idx, start_ms=item.start_ms, end_ms=item.end_ms,
            speaker_id=by_label[item.speaker_label].id, text=item.text,
            confidence=item.confidence,
        ))
    source.duration_s = max(source.duration_s, result.duration_ms / 1000)
    source.speaker_count = len(result.speakers)
    source.lang = lang or source.lang
    source.lang_confidence = lang_confidence
    if raw_words is not None:
        source.raw_words_json = json.dumps(raw_words, ensure_ascii=False)
    db.session.commit()


def lecture(source: Source, artifacts, raw_json: str) -> None:
    # Keep review history when a regenerated card's question is unchanged and
    # always preserve cards/nodes the learner created manually.
    old_cards = {card.front.casefold(): card for card in source.cards if not card.user_created}
    user_cards = [card for card in source.cards if card.user_created]
    user_nodes = [{
        "label": node.label, "note": node.note, "ts_ms": node.ts_ms,
        "parent_label": node.parent.label if node.parent else None,
        "order": node.order, "depth": node.depth,
    } for node in MindNode.query.filter_by(source_id=source.id, user_created=True).all()]
    _clear_artifacts(source, keep_cards=True)
    source.summary_md = artifacts.summary_md
    source.lang = artifacts.lang or source.lang
    source.raw_llm_json = raw_json
    sections: list[Section] = []
    for item in artifacts.sections:
        section = Section(
            source_id=source.id, order=item.order, start_ms=item.start_ms,
            end_ms=item.end_ms, title=item.title, summary_md=item.summary_md,
            terms_json=json.dumps(item.terms, ensure_ascii=False),
        )
        db.session.add(section)
        sections.append(section)
    db.session.flush()
    used_card_ids = {card.id for card in user_cards}
    for item in artifacts.cards:
        section = _section_for(sections, item.ts_ms)
        card = old_cards.get(item.front.casefold())
        if card is None:
            card = Card(source_id=source.id, front=item.front, back=item.back)
            db.session.add(card)
        card.section_id = section.id if section else None
        card.back, card.ts_ms, card.difficulty = item.back, item.ts_ms, item.difficulty
        used_card_ids.add(card.id)
    for card in list(source.cards):
        if card.id not in used_card_ids and not card.user_created:
            db.session.delete(card)
    for item in artifacts.quiz:
        section = _section_for(sections, item.ts_ms)
        db.session.add(QuizItem(
            source_id=source.id, section_id=section.id if section else None,
            type=item.type, stem=item.stem, options_json=json.dumps(item.options, ensure_ascii=False),
            answer=item.answer, explanation=item.explanation, ts_ms=item.ts_ms,
            bloom=item.bloom,
        ))
    _mindmap(source.id, artifacts.mindmap, sections)
    db.session.flush()
    generated_nodes = {
        node.label.casefold(): node
        for node in MindNode.query.filter_by(source_id=source.id).all()
    }
    for raw in user_nodes:
        parent = generated_nodes.get(str(raw["parent_label"] or "").casefold())
        db.session.add(MindNode(
            source_id=source.id, parent_id=parent.id if parent else None,
            order=raw["order"], depth=min(4, (parent.depth + 1) if parent else raw["depth"]),
            label=raw["label"], note=raw["note"], ts_ms=raw["ts_ms"], user_created=True,
        ))
    _concepts(source, artifacts.main_topics, artifacts.concepts, sections)
    db.session.commit()


def meeting(source: Source, artifacts, raw_json: str) -> None:
    _clear_artifacts(source)
    source.summary_md = artifacts.summary_md
    source.raw_llm_json = raw_json
    speakers = {s.label: s for s in source.speakers}
    for item in artifacts.actions:
        owner = speakers.get(item.owner_label)
        db.session.add(ActionItem(
            source_id=source.id, text=item.text,
            owner_speaker_id=owner.id if owner else None,
            due_date=item.due_date, ts_ms=item.ts_ms,
            confidence=item.confidence, confirmed=item.confidence >= 0.7,
        ))
    for item in artifacts.decisions:
        db.session.add(Decision(source_id=source.id, text=item.text, ts_ms=item.ts_ms))
    for item in artifacts.questions:
        db.session.add(OpenQuestion(source_id=source.id, text=item.text, ts_ms=item.ts_ms))
    for item in artifacts.commitments:
        owner = speakers.get(item.owner_label)
        db.session.add(Commitment(
            source_id=source.id, text=item.text,
            owner_speaker_id=owner.id if owner else None,
            soft_deadline=item.soft_deadline or None, ts_ms=item.ts_ms,
        ))
    db.session.commit()


def _clear_artifacts(source: Source, *, keep_cards: bool = False) -> None:
    delete_source_translations(source)
    ConceptLink.query.filter_by(source_id=source.id).delete(synchronize_session=False)
    models = [ActionItem, Decision, OpenQuestion, Commitment, MindNode, QuizItem]
    if not keep_cards:
        models.append(Card)
    models.append(Section)
    for model in models:
        model.query.filter_by(source_id=source.id).delete(synchronize_session=False)
    db.session.flush()


def _section_for(sections: list[Section], ts_ms: int) -> Section | None:
    return next((s for s in sections if s.start_ms <= ts_ms <= s.end_ms), None)


def _mindmap(source_id: int, root, sections: list[Section]) -> None:
    def add(item, parent_id=None, order=0):
        if item is None:
            return
        node = MindNode(
            source_id=source_id, parent_id=parent_id, order=order,
            section_id=(section.id if (
                item.ts_ms is not None and (section := _section_for(sections, item.ts_ms))
            ) else None),
            depth=item.depth, label=item.label, ts_ms=item.ts_ms, note=item.note or None,
        )
        db.session.add(node)
        db.session.flush()
        for idx, child in enumerate(item.children):
            add(child, node.id, idx)
    add(root)


def _concepts(source: Source, main_topics: list[str], names: list[str],
              sections: list[Section]) -> None:
    # Weight 2.0 is an explicit primary-topic marker. Legacy concept links used
    # 1.0 for every extracted concept, so keeping the bands separate prevents
    # older incidental concepts from silently becoming main topics.
    weighted = [(name, 2.0) for name in main_topics]
    weighted.extend((name, 0.35) for name in names)
    seen = set()
    for name, weight in weighted:
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        slug = "-".join(name.lower().split())[:200]
        concept = Concept.query.filter_by(user_id=source.user_id, slug=slug).one_or_none()
        if concept is None:
            concept = Concept(user_id=source.user_id, name=name, slug=slug)
            db.session.add(concept)
            db.session.flush()
        exists = ConceptLink.query.filter_by(
            concept_id=concept.id, source_id=source.id, section_id=None
        ).one_or_none()
        if not exists:
            db.session.add(ConceptLink(
                concept_id=concept.id, source_id=source.id, section_id=None, weight=weight
            ))
        else:
            exists.weight = max(exists.weight, weight)
