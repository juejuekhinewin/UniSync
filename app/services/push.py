from __future__ import annotations

import json
import logging

from app.config import Config

log = logging.getLogger(__name__)


def send_ready(source) -> int:
    if not Config.VAPID_PRIVATE_KEY:
        return 0
    from pywebpush import WebPushException, webpush
    from app.extensions import db
    from app.models import PushSubscription

    sent = 0
    subscriptions = PushSubscription.query.filter_by(user_id=source.user_id).all()
    payload = json.dumps({
        "title": f"{source.title} is ready",
        "body": "Open UniSyn to review the transcript and generated material.",
        "url": f"/?source={source.id}",
    })
    for subscription in subscriptions:
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=payload,
                vapid_private_key=Config.VAPID_PRIVATE_KEY,
                vapid_claims={"sub": Config.VAPID_SUBJECT},
                timeout=15,
            )
            sent += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in {404, 410}:
                db.session.delete(subscription)
            else:
                log.warning("push delivery failed: %s", exc)
    db.session.commit()
    return sent
