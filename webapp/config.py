import os
import secrets
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def database_url(url):
    """Render gives postgres://... ; SQLAlchemy needs the psycopg 3 driver name."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def local_secret(instance):
    """A random key for local development, kept so logins survive restarts."""
    path = instance / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def build_config(instance, overrides=None):
    overrides = overrides or {}
    production = bool(os.getenv("RENDER")) or os.getenv("APP_ENV") == "production"
    instance.mkdir(exist_ok=True)
    secret = overrides.get("SECRET_KEY") or os.getenv("SECRET_KEY")
    url = overrides.get("SQLALCHEMY_DATABASE_URI") or os.getenv("DATABASE_URL")
    if production and not (secret and url):
        raise RuntimeError("SECRET_KEY and DATABASE_URL must be set in production.")
    config = {
        "PRODUCTION": production,
        "SECRET_KEY": secret or local_secret(instance),
        "SQLALCHEMY_DATABASE_URI": database_url(url) if url else f"sqlite:///{instance / 'bb.db'}",
        "SQLALCHEMY_ENGINE_OPTIONS": {"pool_pre_ping": True},
        "MAX_CONTENT_LENGTH": 11 * 1024 * 1024,
        # In production uploads stay off until UPLOAD_DIR points at permanent storage.
        "UPLOAD_DIR": os.getenv("UPLOAD_DIR") or ("" if production else str(instance / "uploads")),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": production,
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=8),
        "REMEMBER_COOKIE_SECURE": production,
        "REMEMBER_COOKIE_HTTPONLY": True,
        # Used to build links in emails. Never taken from the request in production.
        "BASE_URL": (os.getenv("APP_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL")
                     or ("" if production else "http://127.0.0.1:5000")).rstrip("/"),
        "RATELIMIT_STORAGE_URI": "memory://",
        "CONTACT_EMAIL": "thebrains.brawnteams@gmail.com",
    }
    config.update(overrides)
    return config
