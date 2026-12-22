"""QuizFlow application factory."""
import hashlib
import logging
import os
import secrets
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request
from flask.sessions import SecureCookieSessionInterface
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .core import ApiError
from .models import Setting, db
from .schema import ensure_schema

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIRED = ("DATABASE_URL", "ADMIN_PASSWORD")
WEAK_PASSWORDS = {"admin", "admin123", "password", "changeme"}

CSP = ("default-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")

# Addresses the first version of the site used.
OLD_URLS = {
    "/index.html": "/", "/login": "/join", "/login.html": "/join", "/quiz.html": "/quiz",
    "/admin.html": "/admin", "/admin-login.html": "/admin", "/admin-payments.html": "/admin",
    "/teacher-dashboard.html": "/admin", "/pricing.html": "/pricing", "/payment.html": "/pay",
}


def missing_settings(config):
    missing = [name for name in REQUIRED if not config.get(name)]
    if str(config.get("ADMIN_PASSWORD", "")).lower() in WEAK_PASSWORDS:
        missing.append("ADMIN_PASSWORD (too easy to guess)")
    return missing


def stored_secret_key(app):
    """The signing key kept in the database, created on first use."""
    ensure_schema(app)
    row = db.session.get(Setting, "secret_key")
    if not row:
        db.session.add(Setting(key="secret_key", value=secrets.token_hex(32)))
        try:
            db.session.commit()
        except IntegrityError:  # another instance created it first
            db.session.rollback()
        row = db.session.get(Setting, "secret_key")
    return row.value


class Sessions(SecureCookieSessionInterface):
    """Finds the signing key before the first session is read, if SECRET_KEY is not set."""

    def open_session(self, app, request):
        if not app.secret_key and request.path.startswith("/api/") and not missing_settings(app.config):
            try:
                app.secret_key = stored_secret_key(app)
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Could not load the signing key")
        return super().open_session(app, request)


def create_app(overrides=None):
    load_dotenv(os.path.join(ROOT, ".env"))
    app = Flask(__name__, root_path=ROOT, static_folder="static", template_folder="templates")
    settings = {name: os.getenv(name, "") for name in (*REQUIRED, "SECRET_KEY")}
    settings.update(overrides or {})
    app.config.update(settings)

    url = settings["DATABASE_URL"].replace("postgres://", "postgresql://", 1)
    on_vercel = bool(os.getenv("VERCEL"))
    app.config.update(
        # Pages must still render with no database configured; the API answers 503.
        SQLALCHEMY_DATABASE_URI=url or "sqlite://",
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True, "pool_recycle": 240} if url else {},
        MAX_CONTENT_LENGTH=4 * 1024 * 1024,  # Vercel's own limit is 4.5 MB
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=on_vercel or os.getenv("COOKIE_SECURE", "").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        SEND_FILE_MAX_AGE_DEFAULT=timedelta(hours=1),
    )
    app.logger.setLevel(logging.INFO)
    if on_vercel or os.getenv("TRUST_PROXY", "").lower() == "true":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    db.init_app(app)
    app.session_interface = Sessions()

    from . import billing, student, studio
    for module in (student, studio, billing):
        app.register_blueprint(module.bp)
    _register_guards(app)
    _register_pages(app, billing, on_vercel)
    return app


def _register_guards(app):
    @app.before_request
    def guard_api():
        if not request.path.startswith("/api/") or request.path == "/api/health":
            return
        missing = missing_settings(app.config)
        if missing:
            app.logger.error("Missing settings: %s", ", ".join(missing))
            raise ApiError("QuizFlow is not set up yet. Ask the site owner to finish the setup.", 503)
        # Other sites cannot send this header without permission, which blocks CSRF.
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-QuizFlow") != "1":
            raise ApiError("This request did not come from QuizFlow.", 403)
        if not app.secret_key:
            raise ApiError("QuizFlow cannot reach its database. Try again in a minute.", 503)
        ensure_schema(app)

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.is_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(ApiError)
    def api_error(error):
        db.session.rollback()
        return jsonify(success=False, message=error.message, **error.extra), error.status

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            message = "That file is too large." if error.code == 413 else error.name
            return jsonify(success=False, message=message), error.code
        return render_template("error.html", code=error.code), error.code

    @app.errorhandler(Exception)
    def crash(error):
        app.logger.exception("Unhandled error on %s", request.path)
        if isinstance(error, SQLAlchemyError):
            db.session.rollback()
        if request.path.startswith("/api/"):
            return jsonify(success=False, message="Something went wrong on our side. Try again."), 500
        return render_template("error.html", code=500), 500


def _register_pages(app, billing, on_vercel):
    versions = {}

    @app.url_defaults
    def version_assets(endpoint, values):
        """Adds a content hash, so a deploy never mixes old scripts with new pages."""
        name = values.get("filename", "")
        if endpoint != "static" or name.startswith("fonts/"):
            return
        if name not in versions or app.debug:
            with open(os.path.join(app.static_folder, name), "rb") as file:
                versions[name] = hashlib.sha256(file.read()).hexdigest()[:10]
        values["v"] = versions[name]

    @app.context_processor
    def shared():
        return {"analytics": on_vercel}

    @app.get("/")
    def home():
        return render_template("index.html", plans=billing.PLANS)

    @app.get("/join")
    def join_page():
        return render_template("join.html")

    @app.get("/quiz")
    def quiz_page():
        return render_template("quiz.html")

    @app.get("/admin")
    def admin_page():
        return render_template("studio.html")

    @app.get("/pricing")
    def pricing_page():
        return render_template("pricing.html", plans=billing.PLANS, days=billing.PLAN_DAYS)

    @app.get("/pay")
    def pay_page():
        plan = request.args.get("plan")
        return render_template("pay.html", plans=billing.PLANS, wallets=billing.wallets(),
                               selected=plan if plan in billing.PLANS else "Standard")

    @app.get("/pay/status")
    def pay_status_page():
        return render_template("pay_status.html")

    for old, new in OLD_URLS.items():
        app.add_url_rule(old, "old_" + old.strip("/").replace(".", "_"), lambda new=new: redirect(new, 301))

    @app.get("/api/health")
    def health():
        missing = missing_settings(app.config)
        if missing:  # names only, never values; the API stays off until these are set
            return jsonify(status="not configured", missing=[m.split()[0] for m in missing]), 503
        try:
            db.session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            app.logger.exception("Health check failed")
            return jsonify(status="database unavailable"), 503
        return jsonify(status="ok")
