"""Configuration. Everything environment-driven; nothing secret is hard-coded."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    # --- core ---
    SECRET_KEY = os.environ.get("FLASK_SECRET", "dev-secret")
    ENV = os.environ.get("FLASK_ENV", "production")
    DEBUG = ENV == "development"
    AUTO_CREATE_DB = os.environ.get("AUTO_CREATE_DB", "1" if DEBUG else "0") == "1"
    ENABLE_DEMO = os.environ.get("ENABLE_DEMO", "1" if DEBUG else "0") == "1"

    # --- storage layout ---
    DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data")).resolve()
    DB_DIR = DATA_DIR / "db"
    MEDIA_DIR = DATA_DIR / "media"
    AUDIO_DIR = DATA_DIR / "audio"
    TMP_DIR = DATA_DIR / "tmp"
    TTS_DIR = DATA_DIR / "tts"

    # --- database ---
    # app.db and queue.db are deliberately separate files: the queue is
    # write-churny and would otherwise block application reads (SQLite has a
    # single writer per database file).
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{DB_DIR / 'app.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    QUEUE_DB = str(DB_DIR / "queue.db")
    HUEY_IMMEDIATE = os.environ.get("HUEY_IMMEDIATE", "0") == "1"

    # --- auth ---
    JWT_SECRET_KEY = os.environ.get("JWT_SECRET", "dev-jwt-secret")
    JWT_ACCESS_TOKEN_EXPIRES = 60 * 60 * 24          # 24h
    JWT_REFRESH_TOKEN_EXPIRES = 60 * 60 * 24 * 30    # 30d
    JWT_TOKEN_LOCATION = ["headers", "query_string"]
    JWT_QUERY_STRING_NAME = "jwt"
    PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:5173")
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = _int("SMTP_PORT", 587)
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", "UniSyn <noreply@unisyn.local>")

    # --- uploads ---
    # Uploads are streamed (or sent in resumable chunks), so Flask must not
    # reject a request based on the recording's total size.
    MAX_CONTENT_LENGTH = None
    MAX_DURATION_S = _int("MAX_DURATION_S", 10 * 3600)   # Scribe's own ceiling

    # --- quota ---
    DEFAULT_MINUTES_QUOTA = _int("DEFAULT_MINUTES_QUOTA", 600)

    # --- ElevenLabs ---
    ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY", "")
    ELEVENLABS_MODEL = os.environ.get("ELEVENLABS_MODEL", "scribe_v2")
    ELEVENLABS_TTS_MODEL = os.environ.get("ELEVENLABS_TTS_MODEL", "eleven_multilingual_v2")
    ELEVENLABS_TTS_VOICE_ID = os.environ.get("ELEVENLABS_TTS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")
    EL_WEBHOOK_SECRET = os.environ.get("EL_WEBHOOK_SECRET", "")
    CALLBACK_URL = os.environ.get("CALLBACK_URL", "")
    EL_TIMEOUT_S = _int("EL_TIMEOUT_S", 3600)
    EL_MAX_KEYTERMS = 100

    # --- YouTube lectures ---
    YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
    YTDLP_JS_RUNTIME = os.environ.get("YTDLP_JS_RUNTIME", "node")
    YTDLP_JS_RUNTIME_PATH = os.environ.get("YTDLP_JS_RUNTIME_PATH", "")
    YTDLP_COOKIE_FILE = os.environ.get("YTDLP_COOKIE_FILE", "")

    # --- DeepSeek ---
    DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
    DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash")
    DEEPSEEK_MODEL_PRO = os.environ.get("DEEPSEEK_MODEL_PRO", "deepseek-v4-pro")
    # v4-flash is a reasoning model: reasoning tokens are drawn from max_tokens
    # BEFORE any answer is emitted. Too low a ceiling returns HTTP 200 with an
    # empty content string. See docs/API-NOTES.md.
    DEEPSEEK_MAX_TOKENS = _int("DEEPSEEK_MAX_TOKENS", 16000)
    DEEPSEEK_GENERATION_MAX_TOKENS = _int("DEEPSEEK_GENERATION_MAX_TOKENS", 10000)
    DEEPSEEK_TIMEOUT_S = _int("DEEPSEEK_TIMEOUT_S", 900)

    # --- web push ---
    VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "")
    VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
    VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "mailto:admin@unisyn.local")

    # --- media serving ---
    # When set, Flask authenticates then hands the bytes to nginx via
    # X-Accel-Redirect. When unset (local dev, no nginx) Flask serves the file
    # itself with Range support.
    USE_X_ACCEL = os.environ.get("USE_X_ACCEL", "0") == "1"
    X_ACCEL_PREFIX = os.environ.get("X_ACCEL_PREFIX", "/_media")

    @classmethod
    def ensure_dirs(cls) -> None:
        for d in (cls.DB_DIR, cls.MEDIA_DIR, cls.AUDIO_DIR, cls.TMP_DIR, cls.TTS_DIR):
            d.mkdir(parents=True, exist_ok=True)


class TestConfig(Config):
    TESTING = True
    AUTO_CREATE_DB = False
    ENABLE_DEMO = True
    HUEY_IMMEDIATE = True
    YOUTUBE_API_KEY = ""
    YTDLP_COOKIE_FILE = ""
    DATA_DIR = BASE_DIR / "data" / "_test"
    DB_DIR = DATA_DIR / "db"
    MEDIA_DIR = DATA_DIR / "media"
    AUDIO_DIR = DATA_DIR / "audio"
    TMP_DIR = DATA_DIR / "tmp"
    TTS_DIR = DATA_DIR / "tts"
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{DB_DIR / 'app.db'}"
    QUEUE_DB = str(DB_DIR / "queue.db")
