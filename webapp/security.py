"""Two-step sign-in, offboarding, the permission matrix and personal-data tools."""
import base64
import hashlib
import io
import json
import secrets

import segno
from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, session,
                   url_for)
from flask_login import current_user, login_required, login_user
from sqlalchemy import func

from . import auth, forms
from .extensions import db, limiter
from .models import Enquiry, Permission, Role, User, utcnow
from .models_modules import Booking, Client, Record
from .permissions import can_edit_user, require
from .services import audit, settings, totp

bp = Blueprint("security", __name__)
SENSITIVE = ("users.manage", "roles.manage", "settings.manage", "hr.manage", "compliance.manage")


def digest(code):
    return hashlib.sha256(code.strip().lower().encode()).hexdigest()


def mfa_required(user):
    value = settings.get("require_mfa")
    on = value == "1" if value else current_app.config["PRODUCTION"]
    return bool(on and any(user.can(code) for code in SENSITIVE))


@bp.before_app_request
def enforce_enrolment():
    """Administrators must set up two-step sign-in before using the system."""
    if (current_user.is_authenticated and request.path.startswith("/app") and not current_user.totp_enabled
            and request.endpoint != "security.setup" and mfa_required(current_user)):
        flash("Your role requires two-step sign-in. Please set it up to continue.", "warn")
        return redirect(url_for("security.setup"))


@bp.route("/login/verify", methods=["GET", "POST"])
@limiter.limit("10 per 5 minutes", methods=["POST"])
def verify():
    pending = session.get("mfa_user")
    user = db.session.get(User, pending[0]) if pending else None
    if not user or not user.active or user.session_version != pending[1] or utcnow().timestamp() - pending[2] > 300:
        session.pop("mfa_user", None)
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        code = request.form.get("code", "")[:40]
        step = totp.verify(user.totp_secret, code, user.totp_last_step)
        saved = [c for c in user.recovery_codes.split(",") if c]
        if step or digest(code) in saved:
            if step:
                user.totp_last_step = step
            else:
                user.recovery_codes = ",".join(c for c in saved if c != digest(code))
                audit.record("auth.recovery_code_used", user.email, actor=user)
            user.failed_logins, user.last_login_at = 0, utcnow()
            audit.record("auth.login", user.email, "two-step", actor=user)
            db.session.commit()
            target = session.get("mfa_next")
            session.clear()
            login_user(user)
            session.permanent = True
            return redirect(auth.safe_next(target))
        user.failed_logins += 1
        if user.failed_logins >= auth.MAX_FAILURES:
            from datetime import timedelta
            user.locked_until = utcnow() + timedelta(minutes=auth.LOCK_MINUTES)
            user.failed_logins = 0
            session.pop("mfa_user", None)
            audit.record("auth.locked", user.email)
        db.session.commit()
        flash("That code is not right.", "error")
        if "mfa_user" not in session:
            return redirect(url_for("auth.login"))
    return render_template("auth/verify.html")


@bp.route("/app/security", methods=["GET", "POST"])
@login_required
def setup():
    user = current_user._get_current_object()
    codes = None
    if request.method == "POST":
        action = request.form.get("action")
        if action == "enable" and not user.totp_enabled:
            step = totp.verify(session.get("totp_setup", ""), request.form.get("code", "")) \
                if session.get("totp_setup") else None
            if not step:
                flash("That code is not right. Check the time on your phone and try the newest code.", "error")
            else:
                codes = [secrets.token_hex(5) for _ in range(8)]
                user.totp_secret, user.totp_enabled, user.totp_last_step = session.pop("totp_setup"), True, step
                user.recovery_codes = ",".join(digest(c) for c in codes)
                audit.record("auth.mfa_enabled", user.email)
                db.session.commit()
        elif action == "disable" and user.totp_enabled:
            if not auth.check_password(user, request.form.get("password", "")[:128]):
                flash("Enter your current password to turn it off.", "error")
            else:
                user.totp_enabled, user.totp_secret, user.recovery_codes = False, None, ""
                audit.record("auth.mfa_disabled", user.email)
                db.session.commit()
                flash("Two-step sign-in is off.", "success")
    secret = qr = None
    if not user.totp_enabled:
        secret = session.setdefault("totp_setup", totp.new_secret())
        out = io.BytesIO()
        segno.make(totp.uri(secret, user.email), error="m").save(out, kind="svg", scale=4, xmldecl=False,
                                                                 light="#ffffff", border=2)
        qr = out.getvalue().decode()
    return render_template("app/security.html", secret=secret, qr=qr, codes=codes, required=mfa_required(user))


@bp.post("/app/admin/users/<int:user_id>/offboard")
@require("users.manage")
def offboard(user_id):
    """Leaver: close the account, remove every role and end all sessions at once."""
    user = forms.get_or_404(User, user_id)
    if not can_edit_user(current_user, user) or user.id == current_user.id:
        abort(403)
    if user.is_founder and not any(u.is_founder and u.active and u.id != user.id
                                   for u in db.session.query(User)):
        flash("The company must keep at least one active Founder.", "error")
        return redirect(url_for("admin.edit_user", user_id=user.id))
    before = ", ".join(r.name for r in user.roles)
    user.active, user.roles, user.password_hash = False, [], None
    user.totp_enabled, user.totp_secret, user.recovery_codes = False, None, ""
    user.photo = None
    user.session_version += 1
    audit.record("user.offboarded", user.email, f"Removed roles: {before or 'none'}")
    db.session.commit()
    flash("Access removed. The person's records are kept. Reassign their open work.", "success")
    return redirect(url_for("admin.edit_user", user_id=user.id))


@bp.get("/app/permission-matrix")
@require("roles.manage")
def matrix():
    roles = db.session.query(Role).order_by(Role.id).all()
    permissions = db.session.query(Permission).order_by(Permission.code).all()
    if request.args.get("format") == "csv":
        lines = [",".join(['"Permission"'] + [f'"{r.name}"' for r in roles])]
        lines += [",".join([f'"{p.label}"'] + ["Yes" if r.is_superuser or p.code in r.codes else ""
                                              for r in roles]) for p in permissions]
        return Response("\ufeff" + "\n".join(lines), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=permission-matrix.csv"})
    return render_template("app/matrix.html", roles=roles, permissions=permissions)


def holdings(address):
    """Every record that carries this email address."""
    same = lambda column: func.lower(column) == address
    return {
        "account": db.session.query(User).filter(same(User.email)).all(),
        "enquiries": db.session.query(Enquiry).filter(same(Enquiry.email)).all(),
        "bookings": db.session.query(Booking).filter(same(Booking.email)).all(),
        "clients": db.session.query(Client).filter(same(Client.email)).all(),
        "registers": [r for r in db.session.query(Record).filter(Record.register.in_(
            ("ticket", "dsr", "invoice", "candidate"))) if str(r.data.get("email", "")).lower() == address],
    }


def plain(row):
    hidden = {"password_hash", "totp_secret", "recovery_codes", "internal_notes"}
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name not in hidden}


@bp.route("/app/privacy-tools", methods=["GET", "POST"])
@require("compliance.manage")
def privacy_tools():
    address = request.values.get("email", "").strip().lower()[:254]
    found = holdings(address) if address else None
    if request.method == "POST" and found:
        action = request.form.get("action")
        if action == "export":
            payload = {name: [plain(r) for r in rows] for name, rows in found.items()}
            for user, row in zip(found["account"], payload["account"]):
                if user.photo:
                    row["photo_jpeg_base64"] = base64.b64encode(user.photo.data).decode()
            audit.record("privacy.export", address)
            db.session.commit()
            return Response(json.dumps(payload, indent=2, default=str), mimetype="application/json",
                            headers={"Content-Disposition": "attachment; filename=personal-data.json"})
        if action == "erase" and request.form.get("confirm", "").strip().lower() == address:
            for user in found["account"]:
                user.photo = None
            for row in found["enquiries"]:
                db.session.delete(row)
            for row in found["bookings"]:
                row.name, row.email, row.phone, row.message, row.internal_notes = "Erased", "", "", "", ""
            for row in found["clients"]:
                db.session.delete(row)
            for row in found["registers"]:
                if row.register == "candidate":
                    db.session.delete(row)
            # The log keeps only a fingerprint, so the erased address is not stored again.
            audit.record("privacy.erase", hashlib.sha256(address.encode()).hexdigest()[:16])
            db.session.commit()
            flash("Enquiries, client records and applications deleted; bookings anonymised. "
                  "Profile photos are removed. Invoices, complaints and accounts are kept: handle those under your retention rules.", "success")
            return redirect(url_for(".privacy_tools"))
        flash("Type the email address again to confirm erasure.", "error")
    return render_template("app/privacy_tools.html", address=address, found=found)
