import csv
import io

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, logout_user
from sqlalchemy import or_

from .auth import check_password, password_problem, set_password
from .extensions import db, limiter
from .models import ENQUIRY_STATUSES, Enquiry, Notification, UserPhoto, utcnow
from .permissions import require
from .services import audit, photos
from .services.notify import CATEGORIES
from . import overview

bp = Blueprint("dashboard", __name__, url_prefix="/app")


@bp.get("/")
@login_required
def home():
    if not current_user.can("dashboard.view"):
        return render_template("app/portal.html")
    return render_template("app/home.html", **overview.home_data())


@bp.get("/search")
@require("dashboard.view")
def search():
    term = request.args.get("q", "").strip()[:100]
    groups = overview.search(term) if len(term) >= 2 else []
    return render_template("app/search.html", term=term, groups=groups)


def filtered_enquiries():
    query = db.session.query(Enquiry)
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.filter(or_(*(c.icontains(term, autoescape=True)
                                   for c in (Enquiry.name, Enquiry.email, Enquiry.organisation, Enquiry.message))))
    status = request.args.get("status", "")
    if status in ENQUIRY_STATUSES:
        query = query.filter_by(status=status)
    return query.order_by(Enquiry.created_at.desc(), Enquiry.id.desc())


@bp.get("/enquiries")
@require("enquiries.view")
def enquiries():
    number = max(request.args.get("page", 1, type=int), 1)
    query = filtered_enquiries()
    total = query.count()
    pages = max((total + 14) // 15, 1)
    number = min(number, pages)
    rows = query.offset((number - 1) * 15).limit(15).all()
    return render_template("app/enquiries.html", rows=rows, page=number, pages=pages, total=total,
                           statuses=ENQUIRY_STATUSES)


@bp.route("/enquiries/<int:enquiry_id>", methods=["GET", "POST"])
@require("enquiries.view")
def enquiry(enquiry_id):
    row = db.session.get(Enquiry, enquiry_id) or abort(404)
    if request.method == "POST":
        if not current_user.can("enquiries.manage"):
            abort(403)
        status = request.form.get("status")
        if status not in ENQUIRY_STATUSES:
            abort(400)
        if status != row.status:
            audit.record("enquiry.status", f"Enquiry #{row.id}", f"{row.status} to {status}")
            row.status = status
            db.session.commit()
        flash("Enquiry updated.", "success")
        return redirect(url_for(".enquiry", enquiry_id=row.id))
    return render_template("app/enquiry.html", row=row, statuses=ENQUIRY_STATUSES)


@bp.post("/enquiries/<int:enquiry_id>/delete")
@require("enquiries.manage")
def delete_enquiry(enquiry_id):
    row = db.session.get(Enquiry, enquiry_id) or abort(404)
    audit.record("enquiry.deleted", str(row.id))
    db.session.delete(row)
    db.session.commit()
    flash("Enquiry deleted.", "success")
    return redirect(url_for(".enquiries"))


def csv_safe(value):
    """Stop spreadsheet programs treating visitor text as a formula."""
    value = str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


@bp.get("/enquiries.csv")
@require("enquiries.view")
def enquiries_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    fields = ["created_at", "name", "organisation", "email", "phone", "area", "message", "status"]
    writer.writerow(fields)
    for row in filtered_enquiries():
        writer.writerow([csv_safe(getattr(row, f)) for f in fields])
    audit.record("enquiry.export", "CSV")
    db.session.commit()
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=enquiries.csv"})


@bp.get("/notifications")
@login_required
def notifications():
    rows = (db.session.query(Notification).filter_by(user_id=current_user.id)
            .order_by(Notification.created_at.desc()).limit(100).all())
    return render_template("app/notifications.html", rows=rows)


@bp.post("/notifications/read")
@login_required
def notifications_read():
    query = db.session.query(Notification).filter_by(user_id=current_user.id, read_at=None)
    one = request.form.get("id", type=int)
    if one:
        query = query.filter_by(id=one)
    query.update({"read_at": utcnow()})
    db.session.commit()
    return redirect(url_for(".notifications"))


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        name = " ".join(request.form.get("full_name", "").split())[:160]
        if not name:
            flash("Enter your name.", "error")
        else:
            current_user.full_name = name
            current_user.phone = request.form.get("phone", "").strip()[:50]
            audit.record("user.profile", current_user.email)
            db.session.commit()
            flash("Profile saved.", "success")
        return redirect(url_for(".profile"))
    return render_template("app/profile.html", categories=CATEGORIES)


@bp.get("/photo")
@login_required
def photo():
    """Only ever the signed-in person's own picture."""
    row = current_user.photo or abort(404)
    return Response(row.data, mimetype="image/jpeg")


@bp.post("/profile/photo")
@login_required
@limiter.limit("20 per hour")
def upload_photo():
    try:
        data = photos.prepare(request.files.get("photo"))
    except ValueError as problem:
        flash(str(problem), "error")
        return redirect(url_for(".profile"))
    if not current_user.photo:
        current_user.photo = UserPhoto()
    current_user.photo.data, current_user.photo.updated_at = data, utcnow()
    audit.record("user.photo", current_user.email)
    db.session.commit()
    flash("Photo saved.", "success")
    return redirect(url_for(".home"))


@bp.post("/profile/photo/remove")
@login_required
def remove_photo():
    if current_user.photo:
        current_user.photo = None
        audit.record("user.photo_removed", current_user.email)
        db.session.commit()
        flash("Photo removed.", "success")
    return redirect(url_for(".profile"))


@bp.post("/profile/notifications")
@login_required
def notification_settings():
    wanted = set(request.form.getlist("categories"))
    current_user.muted = ",".join(k for k in CATEGORIES if k not in wanted)
    db.session.commit()
    flash("Notification settings saved.", "success")
    return redirect(url_for(".profile"))


@bp.post("/profile/password")
@login_required
@limiter.limit("10 per hour")
def change_password():
    password = request.form.get("password", "")
    if not check_password(current_user, request.form.get("current", "")[:128]):
        flash("Your current password is not correct.", "error")
    elif problem := password_problem(password, request.form.get("confirm", ""), current_user.email):
        flash(problem, "error")
    else:
        set_password(current_user, password)
        audit.record("auth.password_changed", current_user.email)
        db.session.commit()
        logout_user()
        flash("Password changed. Sign in with the new one.", "success")
        return redirect(url_for("auth.login"))
    return redirect(url_for(".profile"))
