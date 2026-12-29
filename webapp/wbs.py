"""Work breakdown structure page for a project."""
import re
from datetime import date

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import forms
from .extensions import db
from .helpers import today
from .models import aware
from .models_modules import Record
from .projects import bp, leads, load, staff
from .services import audit, schedule
from .services.notify import notify

CODE = re.compile(r"\d{1,3}(\.\d{1,3}){0,4}")
TEXTS = ("deliverable", "outcome", "impact_success", "impact_failure")


def records(project):
    return db.session.query(Record).filter_by(register="wbs", project_id=project.id).all()


def day_or_none(value):
    return date.fromisoformat(value) if value else None


def as_item(r):
    d = r.data
    return {"id": r.id, "code": d["code"], "title": r.title, "duration": d.get("duration", 1),
            "after": d.get("after", []), "earliest": day_or_none(d.get("earliest")), "progress": d.get("progress", 0),
            "budget": d.get("budget", 0), "actual": d.get("actual", 0), "owner": r.owner,
            "baseline_start": day_or_none(d.get("baseline_start")),
            "baseline_finish": day_or_none(d.get("baseline_finish")), "data": d}


def plan(project):
    start = project.start_date or aware(project.created_at).date()
    return schedule.calculate([as_item(r) for r in records(project)], start, today())


@bp.route("/<int:project_id>/wbs", methods=["GET", "POST"])
def wbs(project_id):
    project = load(project_id)
    lead = leads(project)
    rows = records(project)
    if request.method == "POST":
        action = request.form.get("action")
        row = next((r for r in rows if r.id == request.form.get("id", type=int)), None)
        if action == "progress" and row and (lead or row.owner_id == current_user.id):
            row.data = {**row.data, "progress": forms.integer("progress", 0, 0, 100)}
        elif not lead:
            abort(403)
        elif action == "save":
            code, title = forms.line("code", 20), forms.line("title")
            if not CODE.fullmatch(code) or not title:
                flash("Enter a title and a code such as 1, 1.2 or 1.2.3.", "error")
                return redirect(url_for(".wbs", project_id=project.id))
            if any(r.data["code"] == code and r is not row for r in rows):
                flash(f"Code {code} is already used.", "error")
                return redirect(url_for(".wbs", project_id=project.id))
            fresh = row is None
            if fresh:
                row = Record(register="wbs", project_id=project.id, title=title, data={},
                             created_by_id=current_user.id)
                db.session.add(row)
            owner = next((u for u in staff() if u.id == request.form.get("owner", type=int)), None)
            if owner and owner.id != row.owner_id and owner.id != current_user.id:
                notify(owner, "Work package assigned to you", title, f"/app/projects/{project.id}/wbs", "projects")
            earliest = forms.day("earliest")
            row.title, row.owner_id = title, owner.id if owner else None
            row.data = {**row.data, "code": code, "duration": forms.integer("duration", 1, 0, 3650),
                        "after": [c for c in re.split(r"[,\s]+", forms.line("after", 200)) if c],
                        "earliest": earliest.isoformat() if earliest and 2000 <= earliest.year <= 2100 else "",
                        "progress": forms.integer("progress", 0, 0, 100),
                        "budget": forms.integer("budget", 0, 0, 10**12), "actual": forms.integer("actual", 0, 0, 10**12),
                        **{k: forms.block(k, 2000) for k in TEXTS}}
            db.session.flush()
        elif action == "delete" and row:
            gone = row.data["code"]
            for other in rows:
                if other is row or other.data["code"].startswith(gone + "."):
                    db.session.delete(other)
                else:
                    other.data = {**other.data, "after": [c for c in other.data.get("after", [])
                                                          if c != gone and not c.startswith(gone + ".")]}
            db.session.flush()
        elif action == "baseline":
            try:
                computed, _ = plan(project)
            except schedule.ScheduleError as error:
                flash(str(error), "error")
                return redirect(url_for(".wbs", project_id=project.id))
            by_id = {c["id"]: c for c in computed}
            for r in rows:
                r.data = {**r.data, "baseline_start": by_id[r.id]["start"].isoformat(),
                          "baseline_finish": by_id[r.id]["finish"].isoformat()}
            audit.record("project.baseline", project.name)
            flash("Baseline saved. Later changes are compared with it.", "success")
        else:
            abort(400)
        try:
            db.session.flush()
            plan(project)  # refuse changes that would break the schedule
        except schedule.ScheduleError as error:
            db.session.rollback()
            flash(str(error), "error")
            return redirect(url_for(".wbs", project_id=project.id))
        db.session.commit()
        return redirect(url_for(".wbs", project_id=project.id))
    computed, totals = plan(project)
    editing = next((c for c in computed if c["id"] == request.args.get("edit", type=int)), None)
    return render_template("app/projects/wbs.html", project=project, lead=lead, rows=computed, totals=totals,
                           people=staff(), editing=editing)
