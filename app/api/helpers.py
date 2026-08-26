from __future__ import annotations

import json
from functools import wraps

from flask import abort
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request


def current_user_id() -> int:
    verify_jwt_in_request()
    try:
        return int(get_jwt_identity())
    except (TypeError, ValueError):
        abort(401, description="The login session is invalid.")


def owned(model, object_id: int, user_field: str = "user_id"):
    user_id = current_user_id()
    obj = model.query.filter_by(id=object_id, **{user_field: user_id}).one_or_none()
    if obj is None:
        abort(404, description="This item was not found.")
    return obj


def json_load(value, default):
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def require_json(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        from flask import request

        if not request.is_json:
            abort(415, description="Send this request as JSON.")
        return fn(*args, **kwargs)

    return wrapped
