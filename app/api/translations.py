from __future__ import annotations

from flask import abort, jsonify, request
from flask_jwt_extended import jwt_required

from app.api import api
from app.api.helpers import current_user_id
from app.api.serializers import source_detail
from app.models import Source
from app.services import translate
from app.services.deepseek import LLMError


def _source(source_id: int) -> Source:
    source = Source.query.filter_by(id=source_id, user_id=current_user_id()).one_or_none()
    if source is None:
        abort(404, description="This source was not found.")
    return source


@api.post("/sources/<int:source_id>/translate")
@jwt_required()
def translate_source(source_id: int):
    source = _source(source_id)
    lang = str(request.args.get("lang") or "my").lower()[:8]
    if lang != "my":
        abort(400, description="Myanmar is the available translation language.")
    if translate.is_myanmar_language(source.lang):
        abort(400, description="This source is already in Myanmar language.")
    try:
        translations = translate.translate_source(source, lang)
    except LLMError as exc:
        abort(503 if exc.retryable else 400, description=str(exc))
    return jsonify(source_detail(source, translations=translations, translation_lang=lang))
