from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import wraps

from huey import crontab

from app.extensions import huey


def _in_app(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        from app import create_app
        app = create_app()
        with app.app_context():
            return fn(*args, **kwargs)
    return wrapped


@huey.periodic_task(crontab(minute="0"))
@_in_app
def cleanup_temporary_uploads():
    from app.services.storage import sweep_tmp
    return sweep_tmp(older_than_s=3600)


@huey.periodic_task(crontab(day_of_week="0", hour="4", minute="10"))
@_in_app
def sweep_orphan_blobs():
    from app.extensions import db
    from app.models import BlobRef
    from app.services.storage import path_for
    rows = BlobRef.query.filter(BlobRef.refcount <= 0).all()
    for row in rows:
        path_for(row.digest, row.kind).unlink(missing_ok=True)
        db.session.delete(row)
    db.session.commit()
    return len(rows)


@huey.periodic_task(crontab(minute="*/5"))
@_in_app
def recover_stalled_jobs():
    from app.extensions import db
    from app.models import Source, SourceState, utcnow
    from app.tasks.pipeline import process_source
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    jobs = Source.query.filter(
        Source.state.notin_(SourceState.TERMINAL), Source.started_at < cutoff,
    ).all()
    for source in jobs:
        source.error = "Processing stalled and was resumed automatically."
        process_source(source.id)
    db.session.commit()
    return len(jobs)


@huey.periodic_task(crontab(hour="3", minute="15"))
@_in_app
def reset_monthly_quotas():
    from app.extensions import db
    from app.models import User
    now = datetime.now(timezone.utc)
    users = User.query.filter(User.quota_resets_at.isnot(None), User.quota_resets_at <= now).all()
    for user in users:
        user.minutes_used = 0
        user.quota_resets_at = now + timedelta(days=30)
    db.session.commit()
    return len(users)


@huey.periodic_task(crontab(minute="*/15"))
def disk_capacity_pct():
    from app.services.storage import disk_usage_pct
    return disk_usage_pct()
