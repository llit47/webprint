from pathlib import Path

from flask import Flask

from .config import MAX_UPLOAD_MB


def create_app():
    # Import tutaj, bo pozostałe pakiety korzystają z webprint.config.
    from .routes import register_routes

    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(
        __name__,
        template_folder=str(base_dir / "templates"),
        static_folder=str(base_dir / "static"),
    )
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
    register_routes(app)
    return app
