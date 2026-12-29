"""Screens for every register in registers.py: list, add, edit, delete, print and export."""
import csv
import io
import secrets
from datetime import date, timedelta

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from . import forms
from .dashboard import csv_safe
from .extensions import db
from .helpers import today
from .models import User
from .models_modules import Project, Record
from .projects import leads, visible
from .registers import BY_KEY, GROUPS, REGISTERS, lines_of
from .services import audit
from .services.notify import notify, notify_permission

bp = Blueprint("records", __name__, url_prefix="/app/m")

# What someone may change on a record that is about them, without manage permission.
SELF_FIELDS = {"appraisal": ("self_comment",), "keyresult": ("current", "checkin")}
GRIDS = {  # register: (row field, row values top to bottom, column field, column values)
    "risk": ("likelihood", ("5", "4", "3", "2", "1"), "impact", ("1", "2", "3", "4", "5")),
    "stakeholder": ("power", ("High", "Medium", "Low"), "interest", ("Low", "Medium", "High")),
    "talent": ("potential", ("High", "Medium", "Low"), "performance", ("Low", "Medium", "High")),
}
PREFIX = {"ticket": "TK", "dsr": "DR", "invoice": "INV", "estimate": "EST", "incident": "IN"}
SLA_DAYS = {"High": 1, "Medium": 3, "Low": 5}


def new_reference(key):
    return f"{PREFIX[key]}-{secrets.token_hex(4).upper()}" if key in PREFIX else None


def definition(key):
    return BY_KEY.get(key) or abort(404)


def manages(reg):
    if reg.group == "planning":
        return current_user.can("projects.manage")
    return current_user.can(reg.manage)


def sees_all(reg):
    if reg.group == "planning":
        return current_user.can("projects.view_all") or current_user.can("projects.manage")
    return current_user.can(reg.view) or manages(reg)


def can_open(reg):
    if reg.group == "planning":
        return current_user.can("dashboard.view")
    return sees_all(reg) or reg.self_view or reg.open_form


def query(reg):
    rows = db.session.query(Record).filter(Record.register == reg.key)
    if reg.group == "planning":
        projects = visible().with_entities(Project.id)
        allowed = [Record.project_id.in_(projects), Record.owner_id == current_user.id]
        if sees_all(reg):
            allowed.append(Record.project_id.is_(None))
        return rows.filter(or_(*allowed))
    # Everyone with view access sees all; otherwise only what names or was raised by them.
    if not sees_all(reg):
        mine = [Record.created_by_id == current_user.id]
        if reg.self_view:
            mine.append(Record.owner_id == current_user.id)
        if reg.key == "approval":
            mine.append(Record.data["approver"].as_integer() == current_user.id)
        return rows.filter(or_(*mine))
    return rows


def can_create(reg, project=None):
    if project is not None:
        return reg.project and leads(project)
    return manages(reg) or reg.open_form


def editable_fields(reg, row):
    """Names of the fields this person may change; None means all of them."""
    if manages(reg) or (row.project and leads(row.project)):
        return None
    mine = current_user.id
    if reg.group == "planning" and row.owner_id == mine:
        return None
    if reg.key == "approval":
        if str(row.data.get("approver")) == str(mine):
            return ("reply",)
        if row.created_by_id == mine and row.status == "pending":
            return tuple(f.name for f in reg.fields if f.name != "reply")
    if row.owner_id == mine and reg.key in SELF_FIELDS:
        if reg.key != "appraisal" or row.status == "self_review":
            return SELF_FIELDS[reg.key]
    return ()


def people():
    return [u for u in db.session.query(User).filter_by(active=True).order_by(User.full_name)
            if u.can("dashboard.view")]


def ref_rows(key):
    return query(BY_KEY[key]).order_by(Record.title).limit(500).all()


def options_for(reg):
    out = {}
    for f in reg.fields:
        if f.type == "user":
            out[f.name] = [(str(u.id), u.full_name) for u in people()]
        elif f.type == "ref":
            out[f.name] = [(str(r.id), r.title) for r in ref_rows(f.ref)]
        elif f.type == "select":
            out[f.name] = [(v, v) for v in f.options]
    return out


def show(f, value):
    """A stored value as readable text."""
    if value in (None, ""):
        return "–"
    if f.type == "user":
        person = db.session.get(User, int(value))
        return person.full_name if person else "–"
    if f.type == "ref":
        row = db.session.get(Record, int(value))
        return row.title if row else "–"
    if f.type == "check":
        return "Yes" if value else "No"
    if f.type == "money":
        return f"₦{float(value):,.0f}"
    return str(value)


def read_value(f, choices):
    if f.type == "check":
        return bool(request.form.get(f.name))
    if f.type == "area":
        return forms.block(f.name, 8000)
    value = forms.line(f.name, 300)
    if not value:
        return ""
    if f.type in ("number", "money"):
        try:
            number = float(value.replace(",", ""))
        except ValueError:
            raise ValueError(f"{f.label} must be a number.") from None
        if not -1e12 < number < 1e12:
            raise ValueError(f"{f.label} is out of range.")
        return int(number) if number.is_integer() else number
    if f.type == "date":
        day = forms.day(f.name)
        if not day or not 1950 <= day.year <= 2100:
            raise ValueError(f"{f.label} is not a valid date.")
        return day.isoformat()
    if f.type == "email" and not forms.EMAIL.fullmatch(value):
        raise ValueError(f"{f.label} is not a valid email address.")
    if f.type in ("select", "user", "ref") and value not in {v for v, _ in choices}:
        raise ValueError(f"Choose a listed value for {f.label}.")
    return int(value) if f.type in ("user", "ref") else value


def automatic(reg, data, title):
    """Values the system fills in when they are left empty."""
    now = today()
    if reg.key == "incident" and data.get("personal_data") and data.get("found_on") and not data.get("due"):
        data["due"] = (date.fromisoformat(data["found_on"]) + timedelta(days=3)).isoformat()
    if reg.key == "dsr" and not data.get("due"):
        data["due"] = (now + timedelta(days=30)).isoformat()
    if reg.key == "ticket" and not data.get("due"):
        data["due"] = (now + timedelta(days=SLA_DAYS.get(data.get("priority"), 3))).isoformat()
    return data


def index_columns(row):
    """Copy the fields used for filtering and reminders into real columns."""
    owner = row.data.get("owner") or row.data.get("person")
    row.owner_id = int(owner) if owner else None
    due = row.data.get("due")
    row.due_date = date.fromisoformat(due) if due else None


def save(reg, row, allowed):
    """Read the posted form into a record. Returns an error message or None."""
    choices = options_for(reg)
    data = dict(row.data or {})
    title = row.title
    if allowed is None:
        title = forms.line("title")
        if not title:
            return f"Enter the {reg.title_label.lower()}."
    try:
        for f in reg.fields:
            if allowed is None or f.name in allowed:
                data[f.name] = read_value(f, choices.get(f.name, []))
                if f.required and data[f.name] in ("", None):
                    return f"{f.label} is required."
    except ValueError as error:
        return str(error)
    status = row.status or reg.statuses[0]
    wanted = request.form.get("status", "")
    approver = reg.key == "approval" and str(data.get("approver")) == str(current_user.id)
    if wanted in reg.statuses and (allowed is None or approver):
        status = wanted
    if reg.key == "approval" and not row.id:
        status = "pending"
    if reg.key == "responsibility":
        status = "assigned" if data.get("owner") else "unassigned"
    data = automatic(reg, data, title)
    if reg.validate:
        error = reg.validate(row, data, status, current_user)
        if error:
            return error
    before_owner, before_status = row.owner_id, row.status
    row.title, row.data, row.status = title, data, status
    index_columns(row)
    link = f"/app/m/{reg.key}"
    if row.owner_id and row.owner_id != before_owner and row.owner_id != current_user.id:
        notify(db.session.get(User, row.owner_id), f"Assigned to you: {reg.title}", row.title, link, "projects")
    if reg.key == "approval" and data.get("approver") and not row.id:
        notify(db.session.get(User, data["approver"]), "Approval requested", row.title, link, "projects")
    if reg.key == "approval" and before_status == "pending" and status != "pending" and row.created_by_id:
        notify(db.session.get(User, row.created_by_id), f"Request {status}", row.title, link, "projects")
    return None


@bp.before_request
@login_required
def signed_in():
    pass


@bp.get("/")
def hub():
    groups = []
    for key, label in GROUPS.items():
        items = [(r, query(r).count()) for r in REGISTERS if r.group == key and (sees_all(r) if key != "planning" else
                 current_user.can("dashboard.view")) ]
        if items:
            groups.append((key, label, items))
    return render_template("app/records/hub.html", groups=groups)


def filtered(reg):
    rows = query(reg)
    term = request.args.get("q", "").strip()[:100]
    status = request.args.get("status")
    project_id = request.args.get("project", type=int)
    if term:
        rows = rows.filter(Record.title.icontains(term, autoescape=True))
    if status in reg.statuses:
        rows = rows.filter(Record.status == status)
    if project_id:
        rows = rows.filter(Record.project_id == project_id)
    return rows.order_by(Record.due_date.is_(None), Record.due_date, Record.id.desc())


def chosen_project(reg):
    project_id = request.values.get("project", type=int)
    if not project_id:
        return None
    if not reg.project:
        abort(404)
    return visible().filter(Project.id == project_id).first() or abort(404)


@bp.get("/<key>")
def listing(key):
    reg = definition(key)
    if not can_open(reg):
        abort(403)
    project = chosen_project(reg)
    rows, page, pages, total = forms.page_of(filtered(reg), 20)
    grid = None
    if key in GRIDS:
        row_field, row_values, col_field, col_values = GRIDS[key]
        cells = {}
        for r in filtered(reg).all():
            if r.status not in ("closed", "archived"):
                cells.setdefault((str(r.data.get(row_field)), str(r.data.get(col_field))), []).append(r)
        grid = {"rows": row_values, "cols": col_values, "cells": cells,
                "row_label": row_field.title(), "col_label": col_field.title()}
    fields = {f.name: f for f in reg.fields}
    return render_template("app/records/list.html", reg=reg, rows=rows, page=page, pages=pages, total=total,
                           columns=[fields[c] for c in reg.columns], show=show, grid=grid, project=project,
                           computed={r.id: reg.compute(r.data) if reg.compute else {} for r in rows},
                           statuses={s: s.replace("_", " ").capitalize() for s in reg.statuses},
                           can_add=can_create(reg, project), now=today())


@bp.get("/<key>.csv")
def export(key):
    reg = definition(key)
    if not (can_open(reg) and (sees_all(reg) or reg.group == "planning")):
        abort(403)
    out = io.StringIO()
    writer = csv.writer(out)
    rows = filtered(reg).all()
    computed = list(reg.compute(rows[0].data)) if rows and reg.compute else []
    writer.writerow([reg.title_label, "Status", "Project"] + [f.label for f in reg.fields] + computed)
    for r in rows:
        extra = reg.compute(r.data) if reg.compute else {}
        values = [r.title, r.status, r.project.name if r.project else ""]
        values += [show(f, r.data.get(f.name)) for f in reg.fields] + [extra.get(c, "") for c in computed]
        writer.writerow([csv_safe(v) for v in values])
    audit.record("register.export", reg.key)
    db.session.commit()
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={reg.key}.csv"})


def form_page(reg, row, project, allowed):
    computed = reg.compute(row.data or {}) if reg.compute and row.id else {}
    return render_template("app/records/form.html", reg=reg, row=row, project=project, allowed=allowed,
                           options=options_for(reg), computed=computed, show=show,
                           projects=visible().order_by(Project.name).all() if reg.project else [],
                           can_delete=bool(row.id) and allowed is None)


@bp.route("/<key>/new", methods=["GET", "POST"])
def new(key):
    reg = definition(key)
    if not can_open(reg):
        abort(403)
    project = chosen_project(reg)
    if reg.group == "planning" and project is None and not manages(reg):
        # Project leads add planning items from inside their project.
        led = [p for p in visible() if leads(p)]
        if not led:
            abort(403)
        if request.method == "GET":
            project = led[0]
    elif not can_create(reg, project):
        abort(403)
    row = Record(register=reg.key, data={}, title="", status="", created_by_id=current_user.id)
    if request.method == "POST":
        target = request.form.get("project", type=int)
        row.project = (visible().filter(Project.id == target).first() or abort(404)) if target and reg.project else None
        if reg.group == "planning" and not (manages(reg) or (row.project and leads(row.project))):
            abort(403)
        error = save(reg, row, None)
        if error:
            flash(error, "error")
        else:
            row.reference = new_reference(reg.key)
            db.session.add(row)
            audit.record(f"{reg.key}.created", row.title)
            if reg.key == "feedback":
                notify_permission("service.manage", "New user feedback", row.title, "/app/m/feedback", "account")
            db.session.commit()
            flash("Saved.", "success")
            if not sees_all(reg) and reg.open_form and reg.key == "feedback":
                return redirect(url_for("dashboard.home"))
            return redirect(url_for(".listing", key=reg.key, project=row.project_id))
    elif reg.key == "estimate":
        row.data = {"overhead": 10, "contingency": 5, "vat": 7.5}
    elif reg.key == "invoice":
        row.data = {"vat": 7.5}
    return form_page(reg, row, project, None)


def load(reg, record_id):
    return query(reg).filter(Record.id == record_id).first() or abort(404)


@bp.route("/<key>/<int:record_id>", methods=["GET", "POST"])
def edit(key, record_id):
    reg = definition(key)
    if not can_open(reg):
        abort(403)
    row = load(reg, record_id)
    allowed = editable_fields(reg, row)
    if request.method == "POST":
        if allowed == ():
            abort(403)
        before = row.status
        if allowed is None and reg.project:
            target = request.form.get("project", type=int)
            project = (visible().filter(Project.id == target).first() or abort(404)) if target else None
            if not (manages(reg) or (project and leads(project)) or (project is None and row.project is None)):
                abort(403)
            row.project = project
        error = save(reg, row, allowed)
        if error:
            db.session.rollback()
            flash(error, "error")
            return redirect(url_for(".edit", key=key, record_id=record_id))
        audit.record(f"{reg.key}.updated", row.title, f"{before} to {row.status}" if before != row.status else "")
        db.session.commit()
        flash("Saved.", "success")
        return redirect(url_for(".edit", key=key, record_id=record_id))
    return form_page(reg, row, row.project, allowed)


@bp.post("/<key>/<int:record_id>/delete")
def delete(key, record_id):
    reg = definition(key)
    row = load(reg, record_id)
    if editable_fields(reg, row) is not None:
        abort(403)
    audit.record(f"{reg.key}.deleted", row.title)
    db.session.delete(row)
    db.session.commit()
    flash("Deleted.", "success")
    return redirect(url_for(".listing", key=key))


@bp.get("/<key>/<int:record_id>/print")
def printable(key, record_id):
    reg = definition(key)
    if not can_open(reg):
        abort(403)
    row = load(reg, record_id)
    return render_template("app/records/print.html", reg=reg, row=row, show=show,
                           items=lines_of(row.data.get("items")),
                           computed=reg.compute(row.data) if reg.compute else {})
