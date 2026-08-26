"""Shared extension singletons, plus the SQLite connection setup.

The pragmas below are not optional tuning — they are what make SQLite safe and
usable for concurrent web traffic. They must be applied to *every* connection,
which is why this hangs off the engine-level ``connect`` event.
"""
from __future__ import annotations

import logging
import sqlite3

from flask_jwt_extended import JWTManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from huey import SqliteHuey
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase

from app.config import Config

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)
migrate = Migrate()
jwt = JWTManager()

# File-backed queue — no Redis process to run or babysit. Kept in its own
# database file so queue writes never block application reads.
Config.ensure_dirs()
huey = SqliteHuey(filename=Config.QUEUE_DB, immediate=Config.HUEY_IMMEDIATE)

_VEC_AVAILABLE: bool | None = None


def _load_sqlite_vec(dbapi_conn: sqlite3.Connection) -> bool:
    """Load the sqlite-vec extension. Returns False if unavailable.

    Vector search degrades to full-text-only rather than taking the app down,
    so a missing extension is logged once and tolerated.
    """
    global _VEC_AVAILABLE
    try:
        import sqlite_vec

        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        if _VEC_AVAILABLE is None:
            _VEC_AVAILABLE = True
        return True
    except Exception as exc:  # pragma: no cover - environment dependent
        if _VEC_AVAILABLE is None:
            log.warning("sqlite-vec unavailable, vector search disabled: %s", exc)
            _VEC_AVAILABLE = False
        return False


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record) -> None:
    if not isinstance(dbapi_conn, sqlite3.Connection):
        return
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")      # readers never block writers
    cur.execute("PRAGMA busy_timeout=5000")     # wait for the writer, don't fail
    cur.execute("PRAGMA synchronous=NORMAL")    # safe under WAL, much faster
    cur.execute("PRAGMA foreign_keys=ON")       # SQLite defaults this OFF
    cur.close()
    _load_sqlite_vec(dbapi_conn)


def vec_available() -> bool:
    return bool(_VEC_AVAILABLE)
