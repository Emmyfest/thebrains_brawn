from flask import Flask, jsonify, render_template, request
from flask_login import current_user
from sqlalchemy import event
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import ROOT, build_config
from . import models_modules  # noqa: F401  (registers the module tables)
from .extensions import csrf, db, limiter, login_manager, migrate


def create_app(overrides=None):
    app = Flask(__name__, root_path=str(ROOT), instance_path=str(ROOT / "instance"),
                template_folder="templates", static_folder="static")
    app.config.update(build_config(ROOT / "instance", overrides))
    if app.config["PRODUCTION"]:
        # Render puts one proxy in front of the app.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    login_manager.init_app(app)

    # Registered before CSRF protection, which reads the request body.
    @app.before_request
    def body_limit():
        # Only signed-in users may send large (file upload) requests.
        if not (request.mimetype == "multipart/form-data" and current_user.is_authenticated):
            request.max_content_length = 256 * 1024

    csrf.init_app(app)
    limiter.init_app(app)
    with app.app_context():
        if db.engine.dialect.name == "sqlite":
            # SQLite ignores foreign keys unless asked; PostgreSQL always enforces them.
            event.listen(db.engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))

    from . import (academy, admin, auth, booking, cli, crm, dashboard, documents, helpers, insights, learning,
                   pages, projects, public, records, reports, security, wbs)  # noqa: F401  (wbs adds project routes)
    for module in (public, pages, auth, security, dashboard, admin, academy, learning, booking, projects,
                   documents, crm, records, reports, insights):
        app.register_blueprint(module.bp)
    app.register_blueprint(booking.admin)

    cli.register(app)
    helpers.register(app)

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "frame-src https://www.youtube-nocookie.com https://player.vimeo.com; "
            "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        if app.config["PRODUCTION"]:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        # Signed-in and password pages must not be cached.
        if request.blueprint and request.blueprint not in ("public", "pages") and (
                request.blueprint == "auth" or request.path.startswith(("/app", "/booking/", "/login"))):
            response.headers["Cache-Control"] = "no-store"
        return response

    def error_page(code, title, text):
        def handler(_error):
            if code == 500:
                db.session.rollback()
            if request.path.startswith("/api/"):
                return jsonify(ok=False, message=f"{title}. {text}"), code
            return render_template("errors/error.html", code=code, title=title, text=text), code
        app.register_error_handler(code, handler)

    error_page(403, "Access denied", "Your account does not have permission to view this page.")
    error_page(413, "File too large", "Uploads can be up to 10 MB.")
    error_page(404, "Page not found", "The page you asked for does not exist.")
    error_page(429, "Too many attempts", "Please wait a little and try again.")
    error_page(500, "Something went wrong", "The problem has been logged. Please try again.")
    return app
