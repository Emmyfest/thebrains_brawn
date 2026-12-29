import re

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_, text
from sqlalchemy.exc import SQLAlchemyError

from .auth import find_user, send_password_link
from .extensions import db
from .models import AuditLog, Organisation, Permission, Role, User
from .permissions import can_edit_user, can_grant, require
from .services import audit
from .services import email as mail
from .services.notify import notify

bp = Blueprint("admin", __name__, url_prefix="/app/admin")


def page_of(query, per_page=20):
    total = query.count()
    pages = max((total + per_page - 1) // per_page, 1)
    number = min(max(request.args.get("page", 1, type=int), 1), pages)
    return query.offset((number - 1) * per_page).limit(per_page).all(), number, pages, total


@bp.get("/users")
@require("users.view")
def users():
    query = db.session.query(User)
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.filter(or_(User.full_name.icontains(term, autoescape=True),
                                 User.email.icontains(term, autoescape=True)))
    rows, page, pages, total = page_of(query.order_by(User.full_name))
    return render_template("app/users.html", rows=rows, page=page, pages=pages, total=total)


def form_roles():
    ids = {int(v) for v in request.form.getlist("roles") if v.isdigit()}
    return db.session.query(Role).filter(Role.id.in_(ids)).all() if ids else []


def show_link(user):
    """Email a setup link; if email fails, show it once to the administrator."""
    sent, link = send_password_link(user, "invite")
    if sent:
        flash(f"A password setup link was emailed to {user.email}.", "success")
        return None
    return link


def user_page(user, link=None):
    return render_template("app/user_form.html", account=user, link=link,
                           roles=db.session.query(Role).order_by(Role.id).all(), can_grant=can_grant,
                           organisations=db.session.query(Organisation).order_by(Organisation.name).all())


def form_organisation():
    ident = request.form.get("organisation_id", type=int)
    return db.session.get(Organisation, ident) if ident else None


@bp.route("/users/new", methods=["GET", "POST"])
@require("users.manage")
def new_user():
    if request.method == "POST":
        name = " ".join(request.form.get("full_name", "").split())[:160]
        address = request.form.get("email", "").strip().lower()[:254]
        roles = form_roles()
        if not name or not re.fullmatch(r"[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+", address):
            flash("Enter a name and a valid email address.", "error")
        elif find_user(address):
            flash("An account with that email already exists.", "error")
        elif not roles:
            flash("Choose at least one role.", "error")
        elif not all(can_grant(current_user, r) for r in roles):
            abort(403)
        else:
            user = User(full_name=name, email=address, roles=roles, session_version=1,
                        organisation=form_organisation())
            db.session.add(user)
            db.session.flush()
            audit.record("user.created", address, ", ".join(r.name for r in roles))
            notify(user, "Welcome to Brains & Brawn", "Your account has been created.", "/app/profile")
            db.session.commit()
            link = show_link(user)
            return user_page(user, link) if link else redirect(url_for(".edit_user", user_id=user.id))
    return user_page(None)


def founders_besides(user):
    return any(u.is_founder for u in db.session.query(User).filter(User.active, User.id != user.id))


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@require("users.manage")
def edit_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if not can_edit_user(current_user, user):
        abort(403)
    if request.method == "POST":
        if request.form.get("action") == "link":
            if not user.active:
                flash("Activate the account first.", "error")
                return user_page(user)
            audit.record("user.link_issued", user.email)
            db.session.commit()
            return user_page(user, show_link(user))
        name = " ".join(request.form.get("full_name", "").split())[:160]
        roles = form_roles()
        active = request.form.get("active") == "1"
        # Roles the editor cannot grant are left exactly as they were.
        kept = [r for r in user.roles if not can_grant(current_user, r)]
        if not all(can_grant(current_user, r) for r in roles):
            abort(403)
        roles += kept
        losing_founder = user.is_founder and (not active or not any(r.is_superuser for r in roles))
        if not name or not roles:
            flash("A name and at least one role are required.", "error")
        elif user == current_user and not active:
            flash("You cannot deactivate your own account.", "error")
        elif losing_founder and not founders_besides(user):
            flash("The company must keep at least one active Founder.", "error")
        else:
            before = f"{', '.join(r.name for r in user.roles)}; active={user.active}"
            if active != user.active:
                user.session_version += 1
            user.full_name, user.roles, user.active = name, roles, active
            user.organisation = form_organisation()
            audit.record("user.updated", user.email,
                         f"Before: {before}. After: {', '.join(r.name for r in roles)}; active={active}")
            notify(user, "Your access was updated", "An administrator changed your account.", "/app/profile")
            db.session.commit()
            flash("User saved.", "success")
            return redirect(url_for(".edit_user", user_id=user.id))
    return user_page(user)


@bp.route("/roles", methods=["GET", "POST"])
@require("roles.manage")
def roles():
    permissions = db.session.query(Permission).order_by(Permission.code).all()
    if request.method == "POST":
        role = db.session.get(Role, request.form.get("role_id", type=int)) or abort(404)
        chosen = set(request.form.getlist("permissions"))
        if role.is_superuser:
            abort(403)
        # A non-Founder may only add or remove permissions they hold.
        if not current_user.is_founder and not (chosen ^ role.codes) <= current_user.permission_codes:
            abort(403)
        before = sorted(role.codes)
        role.permissions = [p for p in permissions if p.code in chosen]
        audit.record("role.permissions", role.name,
                     f"Before: {', '.join(before) or 'none'}. After: {', '.join(sorted(role.codes)) or 'none'}")
        db.session.commit()
        flash(f"{role.name} saved.", "success")
        return redirect(url_for(".roles"))
    return render_template("app/roles.html", permissions=permissions,
                           roles=db.session.query(Role).order_by(Role.id).all())


@bp.get("/audit")
@require("audit.view")
def audit_log():
    query = db.session.query(AuditLog)
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.filter(or_(AuditLog.action.icontains(term, autoescape=True),
                                 AuditLog.target.icontains(term, autoescape=True)))
    rows, page, pages, total = page_of(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()), 30)
    return render_template("app/audit.html", rows=rows, page=page, pages=pages, total=total)


@bp.get("/system")
@require("system.view")
def system():
    try:
        version = db.session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except SQLAlchemyError:
        db.session.rollback()
        version = None
    checks = [
        ("Database", True, db.engine.dialect.name),
        ("Database migration", bool(version), version or "none"),
        ("Email (Brevo key set)", mail.configured(),
         "Key present. This does not confirm delivery." if mail.configured() else "BREVO_API_KEY is not set."),
        ("File uploads", bool(current_app.config["UPLOAD_DIR"]),
         "On" if current_app.config["UPLOAD_DIR"] else "Off until UPLOAD_DIR points at permanent storage."),
        ("Production mode", current_app.config["PRODUCTION"],
         "On" if current_app.config["PRODUCTION"] else "Off (local development)"),
    ]
    return render_template("app/system.html", checks=checks)
