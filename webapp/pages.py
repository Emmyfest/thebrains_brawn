"""Public information pages, public request forms and consent-based page counting."""
import re
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from . import forms
from .content import SERVICES
from .extensions import csrf, db, limiter
from .helpers import today
from .models import Enquiry
from .models_modules import PageView, Record
from .records import SLA_DAYS, new_reference
from .services import acknowledge, settings
from .services.notify import notify_permission

bp = Blueprint("pages", __name__)
FORM_LIMIT = "5 per minute; 20 per hour"

# What each service is for, described as the problem a client brings to us.
PROBLEMS = {
    "Human Resource Management": ["Roles and reporting lines are unclear.", "Hiring and onboarding are slow or inconsistent.",
                                  "Performance conversations happen late, or not at all.", "People records are scattered."],
    "Project Management": ["Deadlines slip and nobody sees it early.", "Scope grows without an agreed decision.",
                           "Ownership of tasks and risks is unclear.", "Reports do not show where delivery really stands."],
}
SEGMENTS = ("Public sector", "Large company", "Small or medium business", "Development sector", "Individual")
CONCERNS = ("People and HR processes", "Project delivery", "Both people and projects", "Training", "Not sure yet")
SIZES = ("1 to 10", "11 to 50", "51 to 250", "More than 250")
URGENCY = {"Within a month": 3, "In one to three months": 2, "Later this year": 1, "Just exploring": 0}
BUDGET = {"Approved": 3, "Being planned": 2, "Not yet": 0}
KINDS = ("Complaint", "Support", "Refund or exception")
REQUESTS = ("Access", "Correction", "Deletion", "Objection", "Portability")


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def described():
    """Services whose wording is finished. Cards still holding placeholders get no page."""
    return {slug(s["title"]): s for s in SERVICES if not s["text"].startswith("[")}


@bp.get("/services")
def services():
    return render_template("site/services.html", services=described(), problems=PROBLEMS)


@bp.get("/services/<name>")
def service(name):
    item = described().get(name) or abort(404)
    return render_template("site/service.html", item=item, problems=PROBLEMS.get(item["title"], []))


def published():
    return db.session.query(Record).filter_by(register="article", status="published")


@bp.get("/insights")
def insights():
    return render_template("site/insights.html", rows=published().order_by(Record.created_at.desc()).all())


@bp.get("/insights/<int:ident>")
def article(ident):
    row = published().filter(Record.id == ident).first() or abort(404)
    return render_template("site/article.html", row=row)


@bp.get("/policies")
def policies():
    return render_template("site/policies.html", cancel_hours=settings.number("booking_cancel_hours"), sla=SLA_DAYS)


@bp.get("/privacy")
def privacy():
    return render_template("site/privacy.html")


@bp.get("/cookies")
def cookies():
    return render_template("site/cookies.html")


def trapped():
    """People never see the hidden field, so anything in it came from a script."""
    return bool(request.form.get("website"))


def person():
    """Name and email common to the public forms, or None after explaining what is wrong."""
    name, email = forms.line("name", 160), forms.line("email", 254).lower()
    if not name or not forms.EMAIL.fullmatch(email):
        flash("Enter your name and a valid email address.", "error")
        return None
    return name, email


def add_record(key, title, status, data, due, permission, label):
    row = Record(register=key, title=title, status=status, data={**data, "due": due.isoformat()}, due_date=due,
                 reference=new_reference(key))
    db.session.add(row)
    notify_permission(permission, label, f"{row.reference}: {title}", f"/app/m/{key}")
    db.session.commit()
    return row


@bp.route("/complaints", methods=["GET", "POST"])
@limiter.limit(FORM_LIMIT, methods=["POST"])
def complaints():
    if request.method == "POST":
        if trapped():
            return redirect(url_for(".complaints"))
        who, details, kind = person(), forms.block("details", 3000), forms.choice("kind", KINDS, "Complaint")
        if who and details:
            row = add_record("ticket", forms.line("subject") or kind, "received",
                             {"kind": kind, "name": who[0], "email": who[1], "details": details, "priority": "Medium"},
                             today() + timedelta(days=SLA_DAYS["Medium"]), "service.manage", "New " + kind.lower())
            flash(f"Received. Your reference is {row.reference}. Please keep it.", "success")
            return redirect(url_for(".complaints"))
        if who:
            flash("Tell us what happened.", "error")
    return render_template("site/complaints.html", kinds=KINDS, days=SLA_DAYS["Medium"])


@bp.route("/data-request", methods=["GET", "POST"])
@limiter.limit(FORM_LIMIT, methods=["POST"])
def data_request():
    if request.method == "POST":
        if trapped():
            return redirect(url_for(".data_request"))
        who = person()
        if who:
            row = add_record("dsr", who[0], "received",
                             {"email": who[1], "request": forms.choice("request", REQUESTS, "Access"),
                              "details": forms.block("details", 3000)},
                             today() + timedelta(days=30), "compliance.view", "New personal data request")
            flash(f"Received. Your reference is {row.reference}. We will check your identity before acting.", "success")
            return redirect(url_for(".data_request"))
    return render_template("site/data_request.html", requests=REQUESTS)


@bp.route("/diagnosis", methods=["GET", "POST"])
@limiter.limit(FORM_LIMIT, methods=["POST"])
def diagnosis():
    options = dict(segments=SEGMENTS, concerns=CONCERNS, sizes=SIZES, urgency=URGENCY, budgets=BUDGET)
    if request.method == "POST":
        if trapped():
            return redirect(url_for(".diagnosis"))
        who, problem = person(), forms.block("problem", 2000)
        if who and problem:
            segment = forms.choice("segment", SEGMENTS, SEGMENTS[2])
            concern = forms.choice("concern", CONCERNS, CONCERNS[-1])
            urgency = forms.choice("urgency", URGENCY, "Just exploring")
            budget = forms.choice("budget", BUDGET, "Not yet")
            score = URGENCY[urgency] + BUDGET[budget]
            fit = "High" if score >= 5 else "Medium" if score >= 3 else "Low"
            message = (f"Priority: {fit} ({score} of 6)\nAudience: {segment}\nSector: {forms.line('sector', 120)}\n"
                       f"People: {forms.choice('size', SIZES, SIZES[0])}\nTiming: {urgency}\nBudget: {budget}\n\n"
                       f"{problem}")
            enquiry = Enquiry(name=who[0], email=who[1], organisation=forms.line("organisation"),
                                   phone=forms.line("phone", 50), area=concern, message=message,
                                   email_status="not_sent")
            db.session.add(enquiry)
            notify_permission("enquiries.view", f"New needs assessment ({fit})", f"{who[0]}: {concern}",
                              "/app/enquiries")
            db.session.commit()
            acknowledge.send(enquiry)
            flash(f"Thank you. We have your answers. Your reference is {acknowledge.reference(enquiry)}.", "success")
            return redirect(url_for(".diagnosis"))
        if who:
            flash("Describe the problem in a few words.", "error")
    return render_template("site/diagnosis.html", **options)


@bp.post("/api/pageview")
@csrf.exempt  # anonymous counter; stores a path and a date, nothing about the visitor
@limiter.limit("60 per minute")
def pageview():
    data = request.get_json(silent=True)
    path = str(data.get("path", ""))[:120] if isinstance(data, dict) else ""
    # Only fixed public pages are counted, so no reference numbers or tokens are ever stored.
    if re.fullmatch(r"/(|services(/[a-z0-9-]+)?|insights(/\d+)?|policies|privacy|cookies|complaints|data-request|"
                    r"diagnosis|book(/\d+)?|academy(/\d+)?|verify)", path):
        row = db.session.get(PageView, (today(), path))
        if row:
            row.views = PageView.views + 1
        else:
            db.session.add(PageView(day=today(), path=path, views=1))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
    return "", 204
