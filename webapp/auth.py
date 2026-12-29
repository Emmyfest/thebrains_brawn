from datetime import timedelta
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import func

from .extensions import db, limiter
from .forms import EMAIL
from .models import Role, User, aware, utcnow
from .services import audit, settings
from .services import email as mail

bp = Blueprint("auth", __name__)
hasher = PasswordHasher()
DUMMY_HASH = hasher.hash("not-a-real-password")
MAX_FAILURES, LOCK_MINUTES = 5, 15
LINK_HOURS = {"invite": 72, "reset": 1}
COMMON = {"password123", "password1234", "1234567890", "qwertyuiop", "brainsandbrawn", "letmein123"}


def find_user(address):
    return db.session.query(User).filter(func.lower(User.email) == address.strip().lower()).first()


def password_problem(password, confirm, user_email):
    if password != confirm:
        return "The two passwords do not match."
    if not 10 <= len(password) <= 128:
        return "Use between 10 and 128 characters."
    if password.lower() in COMMON or password.lower() == user_email.lower() or len(set(password)) < 5:
        return "That password is too easy to guess."
    return None


def set_password(user, password):
    user.password_hash = hasher.hash(password)
    user.session_version = (user.session_version or 1) + 1
    user.failed_logins, user.locked_until = 0, None


def check_password(user, password):
    try:
        hasher.verify(user.password_hash if user and user.password_hash else DUMMY_HASH, password)
    except (Argon2Error, InvalidHashError):
        return False
    return bool(user and user.password_hash)


def serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="password-link")


def password_link(user, purpose):
    # The hash fragment makes each link stop working once the password changes.
    token = serializer().dumps({"id": user.id, "p": purpose, "v": user.session_version,
                                "h": (user.password_hash or "")[-12:]})
    return current_app.config["BASE_URL"] + url_for("auth.choose_password", token=token)


def send_password_link(user, purpose):
    link = password_link(user, purpose)
    text = (f"Hello {user.full_name},\n\nUse this link to set your Brains & Brawn password:\n{link}\n\n"
            f"It works once and expires in {LINK_HOURS[purpose]} hour(s). "
            "If you did not expect it, ignore this email.")
    sent = mail.send(user.email, "Set your Brains & Brawn password", text)
    if not sent and not current_app.config["PRODUCTION"]:
        current_app.logger.warning("Email not sent. Development password link for %s: %s", user.email, link)
    return sent, link


def user_from_token(token):
    for purpose, hours in LINK_HOURS.items():
        try:
            data = serializer().loads(token, max_age=hours * 3600)
        except BadData:
            continue
        if data.get("p") != purpose:
            continue
        user = db.session.get(User, data.get("id"))
        if (user and user.active and user.session_version == data.get("v")
                and (user.password_hash or "")[-12:] == data.get("h")):
            return user
    return None


def safe_next(target):
    parts = urlsplit(target or "")
    if target and not parts.scheme and not parts.netloc and target.startswith("/") and "\\" not in target \
            and not target.startswith("//"):
        return target
    return url_for("dashboard.home")


@bp.route("/register", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def register():
    """Visitors create learner accounts only; staff are invited."""
    if not settings.registration_open():
        abort(404)
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.home"))
    if request.method == "POST":
        name = " ".join(request.form.get("full_name", "").split())[:160]
        address = request.form.get("email", "").strip().lower()[:254]
        password = request.form.get("password", "")
        problem = password_problem(password, request.form.get("confirm", ""), address)
        if not name or not EMAIL.fullmatch(address):
            flash("Enter your name and a valid email address.", "error")
        elif problem:
            flash(problem, "error")
        elif find_user(address):
            flash("That address cannot be registered. If it is yours, sign in or reset the password.", "error")
        else:
            user = User(email=address, full_name=name, session_version=1,
                        roles=[db.session.query(Role).filter_by(slug="learner").one()])
            set_password(user, password)
            db.session.add(user)
            audit.record("user.registered", address, actor=user)
            db.session.commit()
            flash("Account created. You can now sign in.", "success")
            return redirect(url_for(".login", next=request.args.get("next")))
    return render_template("auth/register.html")


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.home"))
    if request.method == "POST":
        user = find_user(request.form.get("email", ""))
        locked = bool(user and user.locked_until and aware(user.locked_until) > utcnow())
        valid = check_password(user, request.form.get("password", "")[:128])
        if valid and user.active and not locked:
            if hasher.check_needs_rehash(user.password_hash):
                user.password_hash = hasher.hash(request.form["password"])
            if user.totp_enabled:
                db.session.commit()
                session.clear()
                session["mfa_user"] = [user.id, user.session_version, utcnow().timestamp()]
                session["mfa_next"] = request.args.get("next")
                return redirect(url_for("security.verify"))
            user.failed_logins, user.locked_until, user.last_login_at = 0, None, utcnow()
            audit.record("auth.login", user.email, actor=user)
            db.session.commit()
            session.clear()
            login_user(user)
            session.permanent = True
            return redirect(safe_next(request.args.get("next")))
        if user and not locked:
            user.failed_logins += 1
            if user.failed_logins >= MAX_FAILURES:
                user.locked_until = utcnow() + timedelta(minutes=LOCK_MINUTES)
                user.failed_logins = 0
                audit.record("auth.locked", user.email)
        audit.record("auth.login_failed", request.form.get("email", ""))
        db.session.commit()
        flash(f"Sign in failed. Check your details. Five wrong tries lock an account for {LOCK_MINUTES} minutes.", "error")
    return render_template("auth/login.html", can_register=settings.registration_open())


@bp.post("/logout")
@login_required
def logout():
    audit.record("auth.logout", current_user.email)
    db.session.commit()
    logout_user()
    session.clear()
    flash("You have signed out.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def forgot_password():
    if request.method == "POST":
        user = find_user(request.form.get("email", ""))
        if user and user.active:
            send_password_link(user, "reset")
            audit.record("auth.reset_requested", user.email)
            db.session.commit()
        flash("If that address has an account, a reset link is on its way. "
              "If nothing arrives, ask your administrator for a link.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html")


@bp.route("/set-password/<token>", methods=["GET", "POST"])
@limiter.limit("20 per hour")
def choose_password(token):
    user = user_from_token(token)
    if not user:
        flash("That link is invalid, used or expired. Request a new one.", "error")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        problem = password_problem(password, request.form.get("confirm", ""), user.email)
        if problem:
            flash(problem, "error")
        else:
            set_password(user, password)
            user.email_verified_at = user.email_verified_at or utcnow()
            audit.record("auth.password_set", user.email, actor=user)
            db.session.commit()
            logout_user()
            flash("Password saved. You can now sign in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/set_password.html", account=user)
