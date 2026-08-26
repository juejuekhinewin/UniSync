from flask import Blueprint, jsonify

api = Blueprint("api", __name__, url_prefix="/api")

# Import modules after creating the blueprint so their route decorators attach.
from app.api import artifacts, auth, features, sources, study, translations  # noqa: E402,F401


@api.get("/health")
def health():
    return jsonify({"status": "ok", "service": "unisyn"})


@api.get("/health/youtube")
def youtube_health():
    from app.services.youtube import auth_status

    return jsonify(auth_status())
