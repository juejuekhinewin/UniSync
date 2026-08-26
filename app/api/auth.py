from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import secrets

from flask import abort, current_app, jsonify, request
from flask_jwt_extended import create_access_token, create_refresh_token, jwt_required

from app.api import api
from app.api.helpers import current_user_id, require_json
from app.extensions import db
from app.models import PasswordResetToken, User


def _user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name or user.email.split("@", 1)[0],
        "locale": user.locale,
        "minutes_used": round(user.minutes_used, 1),
        "minutes_quota": round(user.minutes_quota, 1),
        "minutes_remaining": round(user.minutes_remaining, 1),
        "minutes_saved": round(user.minutes_saved, 1),
        "daily_new_cards": user.daily_new_cards,
        "quota_resets_at": user.quota_resets_at.isoformat() if user.quota_resets_at else None,
    }


def _session(user: User) -> dict:
    identity = str(user.id)
    return {
        "access_token": create_access_token(identity=identity),
        "refresh_token": create_refresh_token(identity=identity),
        "user": _user_payload(user),
    }


@api.post("/auth/register")
@require_json
def register():
    data = request.get_json() or {}
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    name = str(data.get("name") or "").strip()[:120]
    if "@" not in email or len(email) > 255:
        abort(400, description="Enter a valid email address.")
    if len(password) < 8:
        abort(400, description="Use at least 8 characters for your password.")
    if User.query.filter_by(email=email).first():
        abort(409, description="An account already uses this email address.")
    user = User(
        email=email,
        name=name or None,
        pw_hash="",
        minutes_quota=float(current_app.config["DEFAULT_MINUTES_QUOTA"]),
        quota_resets_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return jsonify(_session(user)), 201


@api.post("/auth/login")
@require_json
def login():
    data = request.get_json() or {}
    email = str(data.get("email") or "").strip().lower()
    user = User.query.filter_by(email=email).one_or_none()
    if user is None or not user.check_password(str(data.get("password") or "")):
        abort(401, description="The email or password is incorrect.")
    return jsonify(_session(user))


@api.post("/auth/refresh")
@jwt_required(refresh=True)
def refresh():
    user = User.query.get_or_404(current_user_id())
    return jsonify({"access_token": create_access_token(identity=str(user.id))})


@api.post("/auth/password-reset")
@require_json
def request_password_reset():
    email = str((request.get_json() or {}).get("email") or "").strip().lower()
    user = User.query.filter_by(email=email).one_or_none()
    raw_token = None
    if user:
        raw_token = secrets.token_urlsafe(32)
        PasswordResetToken.query.filter_by(user_id=user.id, used_at=None).delete()
        db.session.add(PasswordResetToken(
            user_id=user.id, token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        ))
        db.session.commit()
        _send_password_reset(email, raw_token)
    payload = {"message": "If that account exists, a password-reset link has been prepared."}
    if current_app.debug and raw_token:
        payload["dev_reset_token"] = raw_token
    return jsonify(payload), 202


@api.post("/auth/password-reset/confirm")
@require_json
def confirm_password_reset():
    data = request.get_json() or {}
    token = str(data.get("token") or "")
    password = str(data.get("password") or "")
    if len(password) < 8: abort(400, description="Use at least 8 characters for your password.")
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = PasswordResetToken.query.filter_by(token_hash=digest, used_at=None).one_or_none()
    now = datetime.now(timezone.utc)
    expires = row.expires_at.replace(tzinfo=timezone.utc) if row and row.expires_at.tzinfo is None else (row.expires_at if row else now)
    if row is None or expires <= now: abort(400, description="This reset link is invalid or has expired.")
    user = db.session.get(User, row.user_id)
    user.set_password(password); row.used_at = now; db.session.commit()
    return jsonify({"message": "Your password has been updated."})


def _send_password_reset(email: str, token: str) -> None:
    host = current_app.config.get("SMTP_HOST")
    if not host:
        current_app.logger.info("Password reset requested for %s; configure SMTP_HOST to deliver it.", email)
        return
    import smtplib
    from email.message import EmailMessage
    link = f"{current_app.config['PUBLIC_URL'].rstrip('/')}/?reset={token}"
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = current_app.config["SMTP_FROM"], email, "Reset your UniSyn password"
    message.set_content(f"Open this link within one hour to reset your password:\n\n{link}")
    try:
        with smtplib.SMTP(host, current_app.config["SMTP_PORT"], timeout=20) as client:
            client.starttls()
            if current_app.config.get("SMTP_USER"):
                client.login(current_app.config["SMTP_USER"], current_app.config["SMTP_PASSWORD"])
            client.send_message(message)
    except (OSError, smtplib.SMTPException):
        current_app.logger.exception("Unable to deliver password reset email to %s", email)


@api.post("/auth/demo")
def demo_session():
    if not current_app.config.get("ENABLE_DEMO"):
        abort(404, description="Demo mode is disabled.")
    from app.services.demo import seed_demo

    return jsonify(_session(seed_demo()))


@api.get("/me")
def me():
    user = User.query.get_or_404(current_user_id())
    return jsonify(_user_payload(user))


@api.patch("/me")
@require_json
def update_me():
    user = User.query.get_or_404(current_user_id())
    data = request.get_json() or {}
    if "locale" in data and data["locale"] in {"en", "my"}:
        user.locale = data["locale"]
    if "name" in data:
        user.name = str(data["name"] or "").strip()[:120] or None
    if "daily_new_cards" in data:
        user.daily_new_cards = max(1, min(100, int(data["daily_new_cards"])))
    db.session.commit()
    return jsonify(_user_payload(user))


@api.get("/me/usage")
def usage():
    from app.services.storage import bytes_used

    user = User.query.get_or_404(current_user_id())
    return jsonify({
        "minutes_used": round(user.minutes_used, 1),
        "minutes_quota": round(user.minutes_quota, 1),
        "minutes_remaining": round(user.minutes_remaining, 1),
        "minutes_saved": round(user.minutes_saved, 1),
        "bytes_used": bytes_used(),
        "resets_at": user.quota_resets_at.isoformat() if user.quota_resets_at else None,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    })
