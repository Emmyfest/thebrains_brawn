"""Date-filtered reports with CSV export, and system settings."""
import csv
import io

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import forms
from .extensions import db
from .helpers import today
from .models import Organisation, User, aware
from .models_modules import (Booking, Client, Course, Document, DocumentEvent, Enrolment, Interaction, Project,
                             QuizAttempt, Task)
from .permissions import require
from .services import audit, learning, retention, settings, storage
from .services import booking as booking_rules
from .services import email as mail

bp = Blueprint("reports", __name__, url_prefix="/app")


def day_of(value):
    return aware(value).astimezone(booking_rules.LOCAL).date() if value else None


def between(value, start, end):
    value = day_of(value) if hasattr(value, "hour") else value
    if value is None:
        return not (start or end)
    return (not start or value >= start) and (not end or value <= end)


def everything(model):
    return db.session.query(model).all()


def courses_report(start, end):
    rows = []
    for c in everything(Course):
        items = [e for e in c.enrolments if e.status in ("active", "completed") and between(e.enrolled_at, start, end)]
        done = sum(e.status == "completed" for e in items)
        scores = [a.percent for e in items for a in e.attempts if a.percent is not None]
        rows.append([c.title, learning.COURSE_STATUSES[c.status], len(items), done,
                     f"{round(100 * done / len(items))}%" if items else "–",
                     f"{round(sum(scores) / len(scores))}%" if scores else "–"])
    return ["Course", "Status", "Enrolments", "Completed", "Completion rate", "Average quiz score"], rows


def learners_report(start, end):
    rows = [[e.user.full_name, e.user.email, e.course.title, e.status, f"{learning.percent(e)}%",
             day_of(e.enrolled_at), day_of(e.completed_at) or ""]
            for e in everything(Enrolment) if between(e.enrolled_at, start, end)]
    return ["Learner", "Email", "Course", "Status", "Progress", "Enrolled", "Completed"], rows


def bookings_report(start, end):
    rows = [[b.reference, b.name, b.service.name, f"{booking_rules.local(b.starts_at):%Y-%m-%d %H:%M}",
             b.consultant.full_name if b.consultant else "", b.status]
            for b in everything(Booking) if between(b.starts_at, start, end)]
    return ["Reference", "Client", "Service", "When", "With", "Status"], rows


def projects_report(start, end):
    rows = [[p.name, p.status, p.manager.full_name if p.manager else "", p.due_date or "", f"{p.progress}%",
             sum(t.status != "done" for t in p.tasks),
             sum(e.kind in ("risk", "issue") and not e.resolved for e in p.entries)]
            for p in everything(Project) if between(p.created_at, start, end)]
    return ["Project", "Status", "Manager", "Deadline", "Progress", "Open tasks", "Open risks and issues"], rows


def staff_report(start, end):
    """Task assignments, filtered by deadline."""
    rows = []
    tasks = [t for t in everything(Task) if between(t.due_date, start, end)]
    for user in db.session.query(User).filter_by(active=True).order_by(User.full_name):
        mine = [t for t in tasks if t.assignee_id == user.id]
        if mine:
            rows.append([user.full_name, sum(t.status != "done" for t in mine),
                         sum(t.status == "done" for t in mine),
                         sum(bool(t.status != "done" and t.due_date and t.due_date < today()) for t in mine)])
    return ["Person", "Open tasks", "Done", "Overdue"], rows


def crm_report(start, end):
    rows = [[c.name, c.organisation.name if c.organisation else "", c.stage, c.source,
             c.manager.full_name if c.manager else "",
             sum(between(i.created_at, start, end) for i in c.interactions), day_of(c.created_at)]
            for c in everything(Client) if between(c.created_at, start, end)
            or any(between(i.created_at, start, end) for i in c.interactions)]
    return ["Contact", "Organisation", "Stage", "Source", "Manager", "Interactions", "Added"], rows


def documents_report(start, end):
    rows = [[f"{booking_rules.local(e.created_at):%Y-%m-%d %H:%M}", d.title, d.department.name,
             e.actor.full_name if e.actor else "", e.action]
            for d in everything(Document) for e in d.events if between(e.created_at, start, end)]
    return ["When", "Document", "Department", "Person", "Action"], sorted(rows, reverse=True)


REPORTS = {"courses": ("Course performance", courses_report), "learners": ("Learner activity", learners_report),
           "bookings": ("Bookings", bookings_report), "projects": ("Project performance", projects_report),
           "staff": ("Staff assignments", staff_report), "crm": ("Client activity", crm_report),
           "documents": ("Document activity", documents_report)}


def safe(value):
    value = str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


@bp.get("/reports")
@require("reports.view")
def reports():
    key = request.args.get("report", "bookings")
    if key not in REPORTS:
        abort(404)
    start = booking_rules.parse_day(request.args.get("from"))
    end = booking_rules.parse_day(request.args.get("to"))
    title, build = REPORTS[key]
    headers, rows = build(start, end)
    if request.args.get("format") == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(headers)
        writer.writerows([safe(v) for v in row] for row in rows)
        audit.record("report.export", title)
        db.session.commit()
        return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={key}-report.csv"})
    return render_template("app/reports.html", reports=REPORTS, key=key, title=title, headers=headers,
                           rows=rows[:500], total=len(rows))


TEXT_SETTINGS = ("company_name", "company_phone", "company_address")


@bp.route("/settings", methods=["GET", "POST"])
@require("settings.manage")
def system_settings():
    if request.method == "POST":
        if request.form.get("action") == "organisation":
            name = forms.line("name")
            ident = request.form.get("id", type=int)
            row = forms.get_or_404(Organisation, ident) if ident else Organisation()
            clash = db.session.query(Organisation).filter(Organisation.name == name,
                                                          Organisation.id != (ident or 0)).first()
            if not name or clash:
                flash("Give the organisation a unique name.", "error")
                return redirect(request.path)
            row.name = name
            db.session.add(row)
        elif request.form.get("action") == "retention":
            for key, (label, lowest, _) in retention.RULES.items():
                value = forms.integer(f"retention_{key}", 0, 0, 600)
                if value and value < lowest:
                    flash(f"{label}: use at least {lowest} months, or 0 to keep.", "error")
                    db.session.rollback()
                    return redirect(request.path)
                settings.put(f"retention_{key}", str(value))
        else:
            for key in TEXT_SETTINGS:
                settings.put(key, forms.line(key, 300))
            settings.put("registration_open", "1" if request.form.get("registration_open") else "0")
            settings.put("whatsapp", "".join(c for c in forms.line("whatsapp", 20) if c.isdigit()))
            settings.put("require_mfa", "1" if request.form.get("require_mfa") else "0")
            settings.put("assignment_pass_mark", str(forms.integer("assignment_pass_mark", 50, 0, 100)))
        audit.record("settings.changed", request.form.get("action") or "general")
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(request.path)
    return render_template("app/settings.html", get=settings.get, rules=retention.RULES, open_=settings.registration_open(),
                           mfa_on=settings.get("require_mfa") == "1" or (not settings.get("require_mfa")
                                                                        and current_app.config["PRODUCTION"]),
                           mail_ready=mail.configured(), uploads=storage.folder(),
                           organisations=db.session.query(Organisation).order_by(Organisation.name).all())
