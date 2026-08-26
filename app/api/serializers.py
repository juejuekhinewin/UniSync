from __future__ import annotations

import re

from app.api.helpers import json_load
from app.models import ActionItem, Commitment, Decision, MindNode, OpenQuestion
from app.services.quizzes import normalize_mcq


YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def source_card(source) -> dict:
    data = {
        "id": source.id,
        "title": source.title,
        "kind": source.kind,
        "origin": source.origin,
        "duration_s": source.duration_s,
        "state": source.state,
        "stage": source.state,
        "pct": source.pct,
        "error": source.error,
        "error_code": source.error_code,
        "retryable": source.retryable,
        "thumbnail": source.thumbnail_path,
        "favorite": source.favorite,
        "archived": source.archived,
        "created_at": source.created_at.isoformat(),
        "summary": source.summary_md or "",
        "speaker_count": source.speaker_count,
        "is_playable": source.is_playable,
        "course_id": source.course_id,
        "course": source.course.name if source.course else None,
        "tags": [link.tag.name for link in getattr(source, "tag_links", [])],
    }
    if source.kind == "meeting":
        data["action_count"] = ActionItem.query.filter_by(source_id=source.id).count()
    else:
        data["card_count"] = len(source.cards)
        data["section_count"] = len(source.sections)
    return data


def source_detail(source, *, translations: dict | None = None,
                  translation_lang: str | None = None) -> dict:
    translations = translations or {}

    def translated(entity_type: str, entity_id: int, field: str) -> str | None:
        return translations.get((entity_type, entity_id, field))

    data = source_card(source)
    speaker_names = {s.id: s.display_name for s in source.speakers}
    quiz = []
    for item in source.quiz_items:
        normalized = normalize_mcq(json_load(item.options_json, []), item.answer)
        if normalized is None:
            continue
        options, answer = normalized
        quiz.append({
            "id": item.id,
            "section_id": item.section_id,
            "type": "mcq",
            "stem": item.stem,
            "stem_my": translated("quiz_item", item.id, "stem"),
            "options": options,
            "options_my": [
                translated("quiz_item", item.id, f"option_{index}")
                for index, _ in enumerate(options)
            ],
            "answer": answer,
            "answer_my": translated("quiz_item", item.id, "answer"),
            "explanation": item.explanation,
            "explanation_my": translated("quiz_item", item.id, "explanation"),
            "ts_ms": item.ts_ms,
            "bloom": item.bloom,
        })

    data.update({
        "lang": source.lang,
        "retention": source.retention,
        "keyterms": json_load(source.keyterms_json, []),
        "tags": [link.tag.name for link in getattr(source, "tag_links", [])],
        "summary_my": translated("source", source.id, "summary_md"),
        "translation_lang": translation_lang if translations else None,
        "media_url": f"/api/sources/{source.id}/media" if source.is_playable else None,
        "media_kind": (
            "video" if source.playback_mime == "video/mp4" else "audio"
        ) if source.is_playable else None,
        "media_mime": source.playback_mime,
        "speakers": [{
            "id": s.id,
            "label": s.label,
            "name": s.name,
            "display_name": s.display_name,
            "talk_ms": s.talk_ms,
            "sample_start_ms": s.sample_start_ms,
            "is_self": s.is_self,
        } for s in source.speakers],
        "segments": [{
            "id": seg.id,
            "start_ms": seg.start_ms,
            "end_ms": seg.end_ms,
            "speaker_id": seg.speaker_id,
            "speaker": speaker_names.get(seg.speaker_id, "Speaker"),
            "text": seg.text,
            "confidence": seg.confidence,
            "edited": seg.edited,
        } for seg in source.segments],
    })
    if source.kind == "meeting":
        data["actions"] = [{
            "id": x.id, "text": x.text,
            "text_my": translated("action_item", x.id, "text"),
            "owner": x.owner.display_name if x.owner else None,
            "due_date": x.due_date.isoformat() if x.due_date else None,
            "ts_ms": x.ts_ms, "confidence": x.confidence,
            "status": x.status, "confirmed": x.confirmed,
            "owner_speaker_id": x.owner_speaker_id,
        } for x in ActionItem.query.filter_by(source_id=source.id).all()]
        data["decisions"] = [
            {"id": x.id, "text": x.text,
             "text_my": translated("decision", x.id, "text"), "ts_ms": x.ts_ms}
            for x in Decision.query.filter_by(source_id=source.id).all()
        ]
        data["questions"] = [
            {"id": x.id, "text": x.text,
             "text_my": translated("open_question", x.id, "text"),
             "ts_ms": x.ts_ms, "resolved": x.resolved}
            for x in OpenQuestion.query.filter_by(source_id=source.id).all()
        ]
        data["commitments"] = [
            {"id": x.id, "text": x.text,
             "text_my": translated("commitment", x.id, "text"),
             "owner": x.owner.display_name if x.owner else None,
             "owner_speaker_id": x.owner_speaker_id,
             "soft_deadline": x.soft_deadline, "ts_ms": x.ts_ms}
            for x in Commitment.query.filter_by(source_id=source.id).all()
        ]
        return data

    data.update({
        "youtube_video_id": (
            source.external_id
            if source.origin in {"youtube_captions", "youtube_asr"}
            and YOUTUBE_VIDEO_ID_RE.fullmatch(source.external_id or "")
            else None
        ),
        "sections": [{
            "id": section.id,
            "order": section.order,
            "title": section.title,
            "title_my": translated("section", section.id, "title"),
            "start_ms": section.start_ms,
            "end_ms": section.end_ms,
            "summary": section.summary_md,
            "summary_my": translated("section", section.id, "summary_md"),
            "terms": [{
                **term,
                "term_my": translated("section", section.id, f"term_{index}"),
                "definition_my": translated(
                    "section", section.id, f"definition_{index}"
                ),
            } for index, term in enumerate(json_load(section.terms_json, []))],
        } for section in source.sections],
        "cards": [{
            "id": card.id,
            "section_id": card.section_id,
            "front": card.front,
            "front_my": translated("card", card.id, "front"),
            "back": card.back,
            "back_my": translated("card", card.id, "back"),
            "ts_ms": card.ts_ms,
            "difficulty": card.difficulty,
            "suspended": card.suspended,
        } for card in source.cards if not card.flagged_bad],
        "quiz": quiz,
        "mindnodes": [{
            "id": node.id, "parent_id": node.parent_id, "order": node.order,
            "section_id": node.section_id,
            "depth": node.depth, "label": node.label, "note": node.note or "",
            "label_my": translated("mind_node", node.id, "label"),
            "note_my": translated("mind_node", node.id, "note"),
            "ts_ms": node.ts_ms,
        } for node in MindNode.query.filter_by(source_id=source.id).order_by(
            MindNode.depth, MindNode.order, MindNode.id
        ).all()],
    })
    return data
