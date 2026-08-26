"""UniSyn Flask application factory."""
from __future__ import annotations

from importlib import import_module
from pathlib import Path

from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from app.config import Config
from app.extensions import db, jwt, migrate


def create_app(config_object: type[Config] | Config = Config) -> Flask:
    static_dir = Path(__file__).resolve().parent / "static"
    # Vite emits URLs such as /assets/app.js while the files live under
    # app/static/assets/. Mount the static root at / so those paths line up.
    app = Flask(__name__, static_folder=str(static_dir), static_url_path="")
    app.config.from_object(config_object)

    # Config paths are class attributes, so tests and alternate deployments need
    # their own directory tree created after the selected config is loaded.
    for key in ("DB_DIR", "MEDIA_DIR", "AUDIO_DIR", "TMP_DIR", "TTS_DIR"):
        Path(app.config[key]).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    CORS(app, resources={r"/api/*": {"origins": ["http://localhost:5173"]}})

    # Import all models before create_all / migrations inspect the metadata.
    import_module("app.models")
    from app.api import api

    app.register_blueprint(api)
    _register_errors(app)
    _register_cli(app)
    _register_spa(app, static_dir)

    if app.config.get("AUTO_CREATE_DB"):
        with app.app_context():
            db.create_all()

    return app


def _register_errors(app: Flask) -> None:
    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException):
        if request.path.startswith("/api/"):
            return jsonify({"error": exc.name, "message": exc.description}), exc.code
        return exc

    @app.errorhandler(Exception)
    def unexpected_error(exc: Exception):
        app.logger.exception("Unhandled request error")
        if request.path.startswith("/api/"):
            return jsonify({
                "error": "server_error",
                "message": "Something went wrong. Please try again.",
            }), 500
        raise exc

    @jwt.unauthorized_loader
    def missing_token(reason: str):
        return jsonify({"error": "authentication_required", "message": reason}), 401

    @jwt.invalid_token_loader
    def invalid_token(reason: str):
        return jsonify({"error": "invalid_token", "message": reason}), 422


def _register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db() -> None:
        """Create development database tables."""
        db.create_all()
        print("UniSyn database is ready.")

    @app.cli.command("seed-demo")
    def seed_demo_command() -> None:
        """Create the local demo account and sample learning content."""
        from app.services.demo import seed_demo

        user = seed_demo()
        print(f"Demo ready: {user.email} / demo1234")


def _register_spa(app: Flask, static_dir: Path) -> None:
    @app.get("/")
    @app.get("/<path:path>")
    def spa(path: str = ""):
        if path.startswith("api/"):
            return jsonify({"error": "not_found", "message": "API route not found."}), 404
        candidate = static_dir / path
        if path and candidate.is_file():
            return app.send_static_file(path)
        if (static_dir / "index.html").exists():
            return app.send_static_file("index.html")
        return jsonify({
            "name": "UniSyn API",
            "status": "ready",
            "message": "Build the client with: cd client && npm run build",
        })
