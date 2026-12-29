"""Department document spaces with versions and an activity log."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from . import forms
from .extensions import db
from .models import Role, User
from .models_modules import Department, Document, DocumentEvent, DocumentVersion, Folder
from .services import audit, storage
from .services.notify import notify

bp = Blueprint("documents", __name__, url_prefix="/app/documents")


@bp.before_request
@login_required
def allowed():
    if not (current_user.can("documents.view") or current_user.can("documents.manage")):
        abort(403)


def has_access(user, department):
    return user.can("documents.manage") or (
        user.can("documents.view") and any(r in department.roles for r in user.roles))


def departments():
    return [d for d in db.session.query(Department).order_by(Department.name) if has_access(current_user, d)]


def load(document_id):
    row = db.session.get(Document, document_id)
    if not row or not has_access(current_user, row.department):
        abort(404)
    return row


def event(document, action):
    document.events.append(DocumentEvent(action=action[:120], actor_id=current_user.id))


@bp.get("/")
def home():
    spaces = departments()
    ids = [d.id for d in spaces]
    query = db.session.query(Document).filter(Document.department_id.in_(ids),
                                              Document.archived == (request.args.get("status") == "archived"))
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.filter(or_(Document.title.icontains(term, autoescape=True),
                                 Document.category.icontains(term, autoescape=True)))
    for key, column in (("department", Document.department_id), ("folder", Document.folder_id)):
        value = request.args.get(key, type=int)
        if value:
            query = query.filter(column == value)
    rows, page, pages, total = forms.page_of(query.order_by(Document.id.desc()))
    folders = db.session.query(Folder).filter(Folder.department_id.in_(ids)).order_by(Folder.name).all()
    names = {d.id: d.name for d in spaces}
    return render_template("app/documents/home.html", rows=rows, page=page, pages=pages, total=total,
                           spaces=spaces, folders=folders, names=names, uploads=bool(storage.folder()))


@bp.post("/upload")
def upload():
    department = forms.get_or_404(Department, request.form.get("department_id", type=int))
    if not has_access(current_user, department):
        abort(403)
    title = forms.line("title")
    if not title:
        flash("Enter a title and choose a file.", "error")
        return redirect(url_for(".home"))
    try:
        record = storage.save(request.files.get("file"))
    except storage.UploadError as error:
        flash(str(error), "error")
        return redirect(url_for(".home"))
    if not record:
        flash("Enter a title and choose a file.", "error")
        return redirect(url_for(".home"))
    folder = db.session.get(Folder, request.form.get("folder_id", type=int) or 0)
    document = Document(department=department, title=title, category=forms.line("category", 120),
                        folder=folder if folder and folder.department_id == department.id else None,
                        owner_id=current_user.id)
    document.versions.append(DocumentVersion(number=1, file=record))
    event(document, "Uploaded")
    db.session.add(document)
    db.session.flush()
    for person in db.session.query(User).filter(User.active, User.id != current_user.id):
        if any(r in department.roles for r in person.roles) and person.can("documents.view"):
            notify(person, "Document shared", f"{title} ({department.name})",
                   f"/app/documents/{document.id}", "documents")
    db.session.commit()
    flash("Document uploaded.", "success")
    return redirect(url_for(".detail", document_id=document.id))


@bp.route("/<int:document_id>", methods=["GET", "POST"])
def detail(document_id):
    row = load(document_id)
    can_edit = current_user.can("documents.manage") or row.owner_id == current_user.id
    if request.method == "POST":
        if not can_edit:
            abort(403)
        action = request.form.get("action")
        if action == "version":
            try:
                record = storage.save(request.files.get("file"))
            except storage.UploadError as error:
                flash(str(error), "error")
                return redirect(request.path)
            if record:
                number = max(v.number for v in row.versions) + 1
                row.versions.append(DocumentVersion(number=number, file=record, note=forms.line("note", 300)))
                event(row, f"Uploaded version {number}")
        elif action == "edit":
            row.title = forms.line("title") or row.title
            row.category = forms.line("category", 120)
            folder = db.session.get(Folder, request.form.get("folder_id", type=int) or 0)
            row.folder = folder if folder and folder.department_id == row.department_id else None
            event(row, "Details changed")
        elif action == "archive":
            row.archived = not row.archived
            event(row, "Archived" if row.archived else "Restored")
            audit.record("document.archived" if row.archived else "document.restored", row.title)
        else:
            abort(400)
        db.session.commit()
        return redirect(request.path)
    folders = db.session.query(Folder).filter_by(department_id=row.department_id).order_by(Folder.name).all()
    return render_template("app/documents/detail.html", document=row, can_edit=can_edit, folders=folders)


@bp.get("/<int:document_id>/download/<int:number>")
def download(document_id, number):
    row = load(document_id)
    version = next((v for v in row.versions if v.number == number), None) or abort(404)
    response = storage.send(version.file)
    event(row, f"Downloaded version {number}")
    db.session.commit()
    return response


@bp.post("/folders")
def add_folder():
    department = forms.get_or_404(Department, request.form.get("department_id", type=int))
    if not has_access(current_user, department):
        abort(403)
    name = forms.line("name", 160)
    if name and not db.session.query(Folder).filter_by(department_id=department.id, name=name).first():
        db.session.add(Folder(department_id=department.id, name=name))
        db.session.commit()
    return redirect(url_for(".home", department=department.id))


@bp.route("/departments", methods=["GET", "POST"])
def manage_departments():
    if not current_user.can("documents.manage"):
        abort(403)
    roles = db.session.query(Role).order_by(Role.id).all()
    if request.method == "POST":
        ident = request.form.get("id", type=int)
        row = forms.get_or_404(Department, ident) if ident else Department()
        name = forms.line("name", 160)
        clash = db.session.query(Department).filter(func.lower(Department.name) == name.lower(),
                                                    Department.id != (ident or 0)).first()
        if not name or clash:
            flash("Give the department a unique name.", "error")
        else:
            row.name = name
            chosen = set(request.form.getlist("roles"))
            row.roles = [r for r in roles if str(r.id) in chosen]
            db.session.add(row)
            audit.record("document.department", name, ", ".join(r.name for r in row.roles) or "no roles")
            db.session.commit()
            flash("Department saved.", "success")
        return redirect(request.path)
    return render_template("app/documents/departments.html", roles=roles,
                           departments=db.session.query(Department).order_by(Department.name).all())
