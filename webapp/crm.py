"""Prospects, clients, interactions and proposals."""
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from . import forms
from .extensions import db
from .helpers import today
from .models import Enquiry, Organisation, User, utcnow
from .models_modules import Booking, Client, Interaction, Project, Proposal
from .permissions import require
from .services import audit, storage
from .services.notify import notify

bp = Blueprint("crm", __name__, url_prefix="/app/crm")

STAGES = {"new": "New", "contacted": "Contacted", "qualified": "Qualified", "proposal": "Proposal",
          "negotiation": "Negotiation", "won": "Won", "lost": "Lost"}
KINDS = {"note": "Note", "call": "Call", "email": "Email", "meeting": "Meeting"}
PROPOSAL_STATUSES = {"draft": "Draft", "sent": "Sent", "accepted": "Accepted", "declined": "Declined"}
SOURCES = ["Website", "Booking", "Referral", "Event", "Social media", "Other"]


def manager():
    if not current_user.can("crm.manage"):
        abort(403)


def staff():
    return [u for u in db.session.query(User).filter_by(active=True).order_by(User.full_name)
            if u.can("crm.view")]


def organisation_named(name):
    if not name:
        return None
    row = db.session.query(Organisation).filter(func.lower(Organisation.name) == name.lower()).first()
    if not row:
        row = Organisation(name=name)
        db.session.add(row)
        db.session.flush()
    return row


@bp.get("/")
@require("crm.view")
def home():
    rows = db.session.query(Client).all()
    now = today()
    open_rows = [c for c in rows if c.stage not in ("won", "lost")]
    due = sorted((c for c in open_rows if c.follow_up and c.follow_up <= now), key=lambda c: c.follow_up)
    closed = [c for c in rows if c.stage in ("won", "lost")]
    won = sum(c.stage == "won" for c in closed)
    value = sum((p.amount for c in open_rows for p in c.proposals if p.status in ("draft", "sent")), Decimal(0))
    kpis = [("Open prospects", len(open_rows), "#list"), ("Clients", won, url_for(".home", status="won")),
            ("Follow-ups due", len(due), "#due"),
            ("Conversion rate", f"{round(100 * won / len(closed))}%" if closed else "–", "#list"),
            ("Open proposal value", f"₦{value:,.0f}", "#list")]
    charts = []
    if rows:
        sources = {}
        for c in rows:
            sources[c.source or "Unknown"] = sources.get(c.source or "Unknown", 0) + 1
        charts = [{"id": "stages", "title": "Pipeline", "type": "bar", "label": "Records",
                   "labels": list(STAGES.values()), "values": [sum(c.stage == s for c in rows) for s in STAGES]},
                  {"id": "sources", "title": "Lead sources", "type": "doughnut", "label": "Records",
                   "labels": list(sources), "values": list(sources.values())}]
    query = db.session.query(Client)
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.outerjoin(Organisation).filter(or_(
            *(c.icontains(term, autoescape=True) for c in (Client.name, Client.email, Organisation.name))))
    if request.args.get("status") in STAGES:
        query = query.filter(Client.stage == request.args["status"])
    listed, page, pages, total = forms.page_of(query.order_by(Client.id.desc()))
    return render_template("app/crm/home.html", rows=listed, page=page, pages=pages, total=total, kpis=kpis,
                           charts=charts, due=due, stages=STAGES)


def read_client(row):
    name, email = forms.line("name"), forms.line("email", 254).lower()
    if not name or (email and not forms.EMAIL.fullmatch(email)):
        flash("Enter a name, and a valid email if you give one.", "error")
        return False
    row.name, row.email, row.phone = name, email, forms.line("phone", 50)
    row.organisation = organisation_named(forms.line("organisation"))
    row.source = forms.line("source", 60)
    row.service_interest = forms.line("service_interest")
    row.follow_up = forms.day("follow_up")
    row.notes = forms.block("notes", 5000)
    manager_id = request.form.get("manager_id", type=int)
    person = next((u for u in staff() if u.id == manager_id), None)
    if person and person.id != row.manager_id:
        notify(person, "Relationship assigned to you", name, "/app/crm", "crm")
    row.manager = person
    set_stage(row, forms.choice("stage", STAGES, row.stage or "new"))
    return True


def set_stage(row, stage):
    if row.stage and row.stage != stage:
        row.interactions.append(Interaction(kind="note", author_id=current_user.id,
                                            text=f"Stage: {STAGES[row.stage]} to {STAGES[stage]}"))
    row.stage = stage
    row.converted_at = (row.converted_at or utcnow()) if stage == "won" else None


def form_data():
    return {"stages": STAGES, "sources": SOURCES, "people": staff()}


@bp.route("/new", methods=["GET", "POST"])
@require("crm.manage")
def new():
    if request.method == "POST":
        row = Client()
        if read_client(row):
            db.session.add(row)
            audit.record("crm.created", row.name)
            db.session.commit()
            return redirect(url_for(".client", client_id=row.id))
    return render_template("app/crm/new.html", client=None, **form_data())


@bp.route("/<int:client_id>", methods=["GET", "POST"])
@require("crm.view")
def client(client_id):
    row = forms.get_or_404(Client, client_id)
    if request.method == "POST":
        manager()
        action = request.form.get("action")
        if action == "edit":
            if not read_client(row):
                db.session.rollback()
                return redirect(request.path)
        elif action == "interaction":
            text = forms.block("text", 3000)
            if text:
                row.interactions.append(Interaction(kind=forms.choice("kind", KINDS, "note"), text=text,
                                                    author_id=current_user.id))
                row.follow_up = forms.day("follow_up") or row.follow_up
        elif action == "proposal":
            title = forms.line("title")
            try:
                amount = Decimal(request.form.get("amount", "0").replace(",", "") or "0")
                if not (amount.is_finite() and 0 <= amount < Decimal("1e11")):
                    raise InvalidOperation
                upload = storage.save(request.files.get("file"))
            except InvalidOperation:
                flash("Enter a valid amount.", "error")
                return redirect(request.path)
            except storage.UploadError as error:
                flash(str(error), "error")
                return redirect(request.path)
            if title:
                row.proposals.append(Proposal(title=title, amount=amount, file=upload))
        elif action == "proposal_status":
            for item in row.proposals:
                if item.id == request.form.get("id", type=int):
                    item.status = forms.choice("status", PROPOSAL_STATUSES)
        else:
            abort(400)
        db.session.commit()
        flash("Saved.", "success")
        return redirect(request.path)
    bookings = enquiries = []
    if row.email:
        if current_user.can("bookings.view"):
            bookings = db.session.query(Booking).filter(Booking.email == row.email).all()
        if current_user.can("enquiries.view"):
            enquiries = db.session.query(Enquiry).filter(func.lower(Enquiry.email) == row.email).all()
    return render_template("app/crm/client.html", client=row, kinds=KINDS, bookings=bookings,
                           enquiries=enquiries, proposal_statuses=PROPOSAL_STATUSES, **form_data())


@bp.post("/<int:client_id>/project")
@require("crm.view")
def start_project(client_id):
    """Carry the client's details into a new project, so nothing is typed twice."""
    if not current_user.can("projects.manage"):
        abort(403)
    client = forms.get_or_404(Client, client_id)
    accepted = [p.title for p in client.proposals if p.status == "accepted"]
    project = Project(name=(accepted[0] if accepted else f"{client.name}: {client.service_interest or 'engagement'}")[:200],
                      status="planning", organisation=client.organisation, manager_id=current_user.id,
                      objectives=client.service_interest or "", scope=client.notes or "")
    db.session.add(project)
    client.interactions.append(Interaction(kind="note", text=f"Project started: {project.name}",
                                           author_id=current_user.id))
    audit.record("project.created", project.name, f"From client {client.name}")
    db.session.commit()
    return redirect(url_for("projects.detail", project_id=project.id))


@bp.get("/proposals/<int:proposal_id>/file")
@require("crm.view")
def proposal_file(proposal_id):
    row = forms.get_or_404(Proposal, proposal_id)
    return storage.send(row.file) if row.file else abort(404)


def from_record(source, name, email, phone, interest, organisation="", note=""):
    row = db.session.query(Client).filter(func.lower(Client.email) == email.lower()).first()
    if not row:
        row = Client(name=name, email=email.lower(), phone=phone, source=source, service_interest=interest[:200],
                     organisation=organisation_named(organisation), stage="new", manager_id=current_user.id)
        db.session.add(row)
        if note:
            row.interactions.append(Interaction(kind="note", text=note, author_id=current_user.id))
        audit.record("crm.created", name, f"From {source.lower()}")
        db.session.commit()
    return redirect(url_for(".client", client_id=row.id))


@bp.post("/from-enquiry/<int:enquiry_id>")
@require("crm.manage")
def from_enquiry(enquiry_id):
    if not current_user.can("enquiries.view"):
        abort(403)
    e = forms.get_or_404(Enquiry, enquiry_id)
    return from_record("Website", e.name, e.email, e.phone, e.area, e.organisation, e.message)


@bp.post("/from-booking/<int:booking_id>")
@require("crm.manage")
def from_booking(booking_id):
    if not current_user.can("bookings.view"):
        abort(403)
    b = forms.get_or_404(Booking, booking_id)
    return from_record("Booking", b.name, b.email, b.phone, b.service.name, note=b.message)
