"""Projects, tasks, milestones, risks and decisions."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from . import forms
from .extensions import db
from .helpers import today
from .models import Organisation, User
from .models_modules import Attachment, Milestone, Project, ProjectEntry, Task, TaskEvent
from .registers import REGISTERS
from .services import audit, storage
from .services.notify import notify, notify_permission

bp = Blueprint("projects", __name__, url_prefix="/app/projects")

STATUSES = {"planning": "Planning", "active": "Active", "on_hold": "On hold", "at_risk": "At risk",
            "completed": "Completed", "archived": "Archived"}
TASK_STATUSES = {"todo": "To do", "doing": "In progress", "review": "In review", "done": "Done"}
PRIORITIES = {"low": "Low", "medium": "Medium", "high": "High"}
ENTRIES = {"comment": "Comment", "risk": "Risk", "issue": "Issue", "decision": "Decision"}


@bp.before_request
@login_required
def internal_only():
    if not current_user.can("dashboard.view"):
        abort(403)


def visible():
    query = db.session.query(Project)
    if current_user.can("projects.view_all") or current_user.can("projects.manage"):
        return query
    return query.filter(or_(Project.manager_id == current_user.id,
                            Project.members.any(id=current_user.id),
                            Project.tasks.any(Task.assignee_id == current_user.id)))


def load(project_id):
    row = visible().filter(Project.id == project_id).first()
    return row or abort(404)


def leads(project):
    return current_user.can("projects.manage") or project.manager_id == current_user.id


def staff():
    return [u for u in db.session.query(User).filter_by(active=True).order_by(User.full_name)
            if u.can("dashboard.view")]


def activity(project, text):
    project.entries.append(ProjectEntry(kind="activity", text=text[:1000], author_id=current_user.id))


@bp.get("/")
def home():
    rows = visible().order_by(Project.created_at.desc()).all()
    now = today()
    open_rows = [p for p in rows if p.status not in ("completed", "archived")]
    tasks = [t for p in rows for t in p.tasks]
    mine = sorted((t for t in tasks if t.assignee_id == current_user.id and t.status != "done"),
                  key=lambda t: (t.due_date is None, t.due_date or now, t.id))
    kpis = [("Open projects", len(open_rows), "#projects"),
            ("Completed", sum(p.status == "completed" for p in rows), "#projects"),
            ("Overdue", sum(bool(p.due_date and p.due_date < now) for p in open_rows), "#projects"),
            ("My open tasks", len(mine), "#mine"),
            ("Awaiting approval", sum(p.closure_requested for p in rows), "#projects")]
    charts = []
    if rows:
        by_status = [(label, sum(p.status == key for p in rows)) for key, label in STATUSES.items()]
        by_status = [x for x in by_status if x[1]]
        load_ = {}
        for t in tasks:
            if t.status != "done" and t.assignee:
                load_[t.assignee.full_name] = load_.get(t.assignee.full_name, 0) + 1
        charts = [{"id": "status", "title": "Projects by status", "type": "doughnut", "label": "Projects",
                   "labels": [a for a, _ in by_status], "values": [b for _, b in by_status]},
                  {"id": "load", "title": "Open tasks per person", "type": "bar", "label": "Tasks",
                   "labels": list(load_), "values": list(load_.values())}]
    status = request.args.get("status")
    term = request.args.get("q", "").strip().lower()
    shown = [p for p in rows if (not status or p.status == status) and term in p.name.lower()]
    return render_template("app/projects/home.html", rows=shown, kpis=kpis, charts=charts, mine=mine,
                           statuses=STATUSES, now=now)


def read_project(row):
    name = forms.line("name")
    if not forms.required(name, message="Enter a project name."):
        return False
    people = {u.id: u for u in staff()}
    row.name = name
    row.objectives, row.scope = forms.block("objectives"), forms.block("scope")
    row.start_date, row.due_date = forms.day("start_date"), forms.day("due_date")
    row.organisation_id = request.form.get("organisation_id", type=int)
    manager_id = request.form.get("manager_id", type=int)
    row.manager = people.get(manager_id)
    row.members = [people[int(v)] for v in request.form.getlist("members") if v.isdigit() and int(v) in people]
    status = forms.choice("status", STATUSES, row.status or "planning")
    if status == "completed" and row.status != "completed" and not current_user.is_founder:
        row.closure_requested = True
        notify_permission("roles.manage", "Approval requested", f"Close project: {name}",
                          f"/app/projects/{row.id}" if row.id else "/app/projects", "projects")
        flash("A Founder must approve completion. The request has been sent.", "warn")
    else:
        row.status = status
        row.closure_requested = False
    return True


def project_form():
    return {"people": staff(), "statuses": STATUSES,
            "organisations": db.session.query(Organisation).order_by(Organisation.name).all()}


@bp.route("/new", methods=["GET", "POST"])
def new():
    if not current_user.can("projects.manage"):
        abort(403)
    if request.method == "POST":
        row = Project(status="planning")
        if read_project(row):
            db.session.add(row)
            activity(row, "Project created")
            audit.record("project.created", row.name)
            for person in set(row.members + ([row.manager] if row.manager else [])):
                notify(person, "Added to a project", row.name, "/app/projects", "projects")
            db.session.commit()
            return redirect(url_for(".detail", project_id=row.id))
    return render_template("app/projects/new.html", project=None, **project_form())


@bp.route("/<int:project_id>", methods=["GET", "POST"])
def detail(project_id):
    row = load(project_id)
    lead = leads(row)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "entry":
            kind, text = forms.choice("kind", ENTRIES), forms.block("text", 3000)
            if text:
                row.entries.append(ProjectEntry(kind=kind, text=text, author_id=current_user.id))
        elif action == "file":
            try:
                record = storage.save(request.files.get("file"))
                if record:
                    row.files.append(Attachment(file=record))
                    activity(row, f"Uploaded {record.original_name}")
            except storage.UploadError as error:
                flash(str(error), "error")
        elif not lead:
            abort(403)
        elif action == "edit":
            before = row.status
            if read_project(row) and before != row.status:
                activity(row, f"Status: {STATUSES[before]} to {STATUSES[row.status]}")
                audit.record("project.status", row.name, f"{before} to {row.status}")
        elif action == "approve":
            if not current_user.is_founder or not row.closure_requested:
                abort(403)
            row.status, row.closure_requested = "completed", False
            activity(row, "Completion approved")
            audit.record("project.completed", row.name)
            notify(row.manager, "Project completion approved", row.name, f"/app/projects/{row.id}", "projects")
        elif action == "milestone":
            title = forms.line("title")
            if title:
                row.milestones.append(Milestone(title=title, due_date=forms.day("due_date")))
        elif action == "toggle_milestone":
            for item in row.milestones:
                if item.id == request.form.get("id", type=int):
                    item.done = not item.done
                    activity(row, f"Milestone {'reached' if item.done else 'reopened'}: {item.title}")
        elif action == "resolve":
            for item in row.entries:
                if item.id == request.form.get("id", type=int) and item.kind in ("risk", "issue"):
                    item.resolved = not item.resolved
        elif action == "task":
            title = forms.line("title")
            if title:
                parent = next((t for t in row.tasks if t.id == request.form.get("parent_id", type=int)), None)
                task = Task(project=row, title=title, parent=parent, due_date=forms.day("due_date"),
                            priority=forms.choice("priority", PRIORITIES, "medium"))
                db.session.add(task)
                assign(task, request.form.get("assignee_id", type=int))
                activity(row, f"Task added: {title}")
        else:
            abort(400)
        db.session.commit()
        return redirect(url_for(".detail", project_id=row.id))
    return render_template("app/projects/detail.html", planning_registers=[r for r in REGISTERS if r.group == "planning"],
                           project=row, lead=lead, entry_kinds=ENTRIES,
                           task_statuses=TASK_STATUSES, priorities=PRIORITIES, now=today(), **project_form())


def assign(task, user_id):
    person = next((u for u in staff() if u.id == user_id), None)
    if person and person.id != task.assignee_id:
        notify(person, "Task assigned to you", task.title, "/app/projects", "projects")
    task.assignee = person
    if person and person not in task.project.members:
        task.project.members.append(person)


def task_of(task_id):
    task = db.session.get(Task, task_id) or abort(404)
    load(task.project_id)
    return task


@bp.route("/tasks/<int:task_id>", methods=["GET", "POST"])
def task(task_id):
    row = task_of(task_id)
    lead = leads(row.project)
    mine = row.assignee_id == current_user.id
    if request.method == "POST":
        action = request.form.get("action")
        history = lambda text: row.events.append(TaskEvent(kind="history", text=text, actor_id=current_user.id))
        if action == "comment":
            text = forms.block("text", 3000)
            if text:
                row.events.append(TaskEvent(kind="comment", text=text, actor_id=current_user.id))
                if not mine:
                    notify(row.assignee, "New comment on your task", row.title,
                           f"/app/projects/tasks/{row.id}", "projects")
        elif action == "file":
            try:
                record = storage.save(request.files.get("file"))
                if record:
                    row.files.append(Attachment(file=record, project_id=row.project_id))
                    history(f"Attached {record.original_name}")
            except storage.UploadError as error:
                flash(str(error), "error")
        elif action == "status" and (lead or mine):
            status = forms.choice("status", TASK_STATUSES)
            if status != row.status:
                history(f"{TASK_STATUSES[row.status]} to {TASK_STATUSES[status]}")
                row.status = status
                if status == "review":
                    notify(row.project.manager, "Task ready for review", row.title,
                           f"/app/projects/tasks/{row.id}", "projects")
        elif action == "edit" and lead:
            row.title = forms.line("title") or row.title
            row.description = forms.block("description")
            row.priority = forms.choice("priority", PRIORITIES, row.priority)
            due = forms.day("due_date")
            if due != row.due_date:
                row.due_date, row.reminded = due, False
                history(f"Deadline set to {due or 'none'}")
            assign(row, request.form.get("assignee_id", type=int))
        elif action == "delete" and lead:
            project_id = row.project_id
            audit.record("project.task_deleted", row.title)
            db.session.delete(row)
            db.session.commit()
            return redirect(url_for(".detail", project_id=project_id))
        else:
            abort(403)
        db.session.commit()
        return redirect(url_for(".task", task_id=row.id))
    return render_template("app/projects/task.html", task=row, lead=lead, mine=mine, people=staff(),
                           task_statuses=TASK_STATUSES, priorities=PRIORITIES)


@bp.get("/<int:project_id>/files/<int:attachment_id>")
def file(project_id, attachment_id):
    row = load(project_id)
    entry = db.session.get(Attachment, attachment_id)
    if not entry or entry.project_id != row.id:
        abort(404)
    return storage.send(entry.file)


@bp.get("/<int:project_id>/report")
def report(project_id):
    return render_template("app/projects/report.html", project=load(project_id), statuses=STATUSES,
                           task_statuses=TASK_STATUSES, now=today())
