"""Academy management for administrators and instructors."""
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from . import forms
from .extensions import db
from .models import Organisation, User, aware, utcnow
from .models_modules import (Assignment, Category, Course, CourseModule, Enrolment, Lesson, LessonMaterial,
                             Question, Quiz, QuizAttempt, Submission)
from .services import audit, learning, storage
from .services.notify import notify

bp = Blueprint("academy", __name__, url_prefix="/app/academy")


@bp.before_request
@login_required
def staff_only():
    if not (current_user.can("courses.manage") or current_user.can("courses.teach")):
        abort(403)


def owned(course):
    if not learning.can_teach(current_user, course):
        abort(403)
    return course


def course_of(model, ident):
    """Fetch a child record and check the user may manage its course."""
    row = forms.get_or_404(model, ident)
    if isinstance(row, Lesson):
        owned(row.module.course)
    elif isinstance(row, (Submission, QuizAttempt)):
        owned(row.enrolment.course)
    else:
        owned(row.course if hasattr(row, "course") else db.session.get(Course, row.course_id))
    return row


def manager_only():
    if not current_user.can("courses.manage"):
        abort(403)


def back(course_id, anchor=""):
    return redirect(url_for(".course", course_id=course_id) + anchor)


@bp.get("/")
def home():
    courses = learning.new_course_query(current_user).order_by(Course.created_at.desc()).all()
    ids = [c.id for c in courses]
    enrolments = db.session.query(Enrolment).filter(Enrolment.course_id.in_(ids)).all()
    live = [e for e in enrolments if e.status in ("active", "completed")]
    completed = sum(e.status == "completed" for e in live)
    scores = [a.percent for e in live for a in e.attempts if a.percent is not None]
    waiting_work = [s for e in live for s in e.submissions if s.score is None]
    waiting_quiz = [a for e in live for a in e.attempts if a.submitted_at and a.percent is None]
    kpis = [("Courses", len(courses), "#courses"),
            ("Published", sum(c.status in learning.LISTED for c in courses), "#courses"),
            ("Drafts", sum(c.status in ("draft", "review") for c in courses), "#courses"),
            ("Learners", len({e.user_id for e in live}), "#recent"),
            ("Active enrolments", sum(e.status == "active" for e in live), "#recent"),
            ("Completion rate", f"{round(100 * completed / len(live)) if live else 0}%", "#recent"),
            ("Average quiz score", f"{round(sum(scores) / len(scores))}%" if scores else "–", "#recent"),
            ("To grade", len(waiting_work) + len(waiting_quiz), "#grading")]
    charts = []
    if live:
        today = utcnow().date()
        weeks = [today - timedelta(days=today.weekday() + 7 * i) for i in range(7, -1, -1)]
        counts = [sum(w <= aware(e.enrolled_at).date() < w + timedelta(days=7) for e in live) for w in weeks]
        per_course = [(c.title[:30], sum(e.course_id == c.id for e in live)) for c in courses]
        charts = [{"id": "weekly", "title": "Enrolments per week", "type": "line", "label": "Enrolments",
                   "labels": [w.strftime("%d %b") for w in weeks], "values": counts},
                  {"id": "courses", "title": "Learners by course", "type": "bar", "label": "Learners",
                   "labels": [t for t, n in per_course if n], "values": [n for _, n in per_course if n]}]
    recent = sorted(enrolments, key=lambda e: e.id, reverse=True)[:10]
    return render_template("app/academy/home.html", courses=courses, kpis=kpis, charts=charts,
                           recent=recent, waiting_work=waiting_work, waiting_quiz=waiting_quiz,
                           categories=db.session.query(Category).order_by(Category.name).all(),
                           statuses=learning.COURSE_STATUSES)


@bp.post("/categories")
def add_category():
    manager_only()
    name = forms.line("name", 120)
    if forms.required(name):
        if db.session.query(Category).filter(func.lower(Category.name) == name.lower()).first():
            flash("That category already exists.", "error")
        else:
            db.session.add(Category(name=name))
            db.session.commit()
            flash("Category added.", "success")
    return redirect(url_for(".home"))


def read_course(course):
    title = forms.line("title")
    if not forms.required(title, message="Enter a course title."):
        return False
    course.title, course.summary = title, forms.line("summary", 300)
    course.description, course.objectives = forms.block("description"), forms.block("objectives")
    course.category_id = request.form.get("category_id", type=int)
    course.duration_hours, course.capacity = forms.integer("duration_hours"), forms.integer("capacity")
    course.access = forms.choice("access", ("open", "approval", "internal"), "open")
    try:
        image = storage.save(request.files.get("thumbnail"), storage.IMAGES)
    except storage.UploadError as error:
        flash(str(error), "error")
        return False
    if image:
        course.thumbnail = image
    if current_user.can("courses.manage"):
        status = forms.choice("status", learning.COURSE_STATUSES, course.status or "draft")
        if status in learning.LISTED and not course.lessons:
            flash("Add at least one lesson before publishing. The course was kept as a draft.", "error")
            status = "draft"
        course.status = status
        ids = [int(v) for v in request.form.getlist("instructors") if v.isdigit()]
        course.instructors = [u for u in db.session.query(User).filter(User.id.in_(ids), User.active)
                              if u.can("courses.teach") or u.can("courses.manage")]
    elif course.status == "draft" and request.form.get("status") == "review":
        course.status = "review"
    return True


def course_form_data():
    teachers = [u for u in db.session.query(User).filter_by(active=True).order_by(User.full_name)
                if u.can("courses.teach") or u.can("courses.manage")]
    return {"categories": db.session.query(Category).order_by(Category.name).all(), "teachers": teachers,
            "statuses": learning.COURSE_STATUSES}


@bp.route("/courses/new", methods=["GET", "POST"])
def new_course():
    manager_only()
    if request.method == "POST":
        course = Course(status="draft")
        if read_course(course):
            db.session.add(course)
            audit.record("course.created", course.title)
            db.session.commit()
            flash("Course created. Now add modules and lessons.", "success")
            return back(course.id)
    return render_template("app/academy/course_new.html", course=None, **course_form_data())


@bp.route("/courses/<int:course_id>", methods=["GET", "POST"])
def course(course_id):
    row = owned(forms.get_or_404(Course, course_id))
    if request.method == "POST":
        before = row.status
        if read_course(row):
            audit.record("course.updated", row.title,
                         f"Status {before} to {row.status}" if before != row.status else "")
            db.session.commit()
            flash("Course saved.", "success")
            return back(row.id)
        db.session.rollback()
    organisations = db.session.query(Organisation).order_by(Organisation.name).all()
    return render_template("app/academy/course.html", course=row, percent=learning.percent,
                           organisations=organisations, **course_form_data())


@bp.post("/courses/<int:course_id>/modules")
def add_module(course_id):
    row = owned(forms.get_or_404(Course, course_id))
    title = forms.line("title")
    if forms.required(title):
        row.modules.append(CourseModule(title=title, position=len(row.modules) + 1))
        db.session.commit()
    return back(course_id, "#content")


@bp.post("/modules/<int:module_id>")
def edit_module(module_id):
    row = course_of(CourseModule, module_id)
    course_id = row.course_id
    if request.form.get("action") == "delete":
        audit.record("course.module_deleted", row.title)
        db.session.delete(row)
    else:
        row.title = forms.line("title") or row.title
        row.position = forms.integer("position", row.position, 1, 999)
    db.session.commit()
    return back(course_id, "#content")


@bp.post("/modules/<int:module_id>/lessons")
def add_lesson(module_id):
    row = course_of(CourseModule, module_id)
    title = forms.line("title")
    if forms.required(title):
        lesson = Lesson(title=title, position=len(row.lessons) + 1)
        row.lessons.append(lesson)
        db.session.commit()
        return redirect(url_for(".lesson", lesson_id=lesson.id))
    return back(row.course_id, "#content")


@bp.route("/lessons/<int:lesson_id>", methods=["GET", "POST"])
def lesson(lesson_id):
    row = course_of(Lesson, lesson_id)
    course_id = row.module.course_id
    if request.method == "POST":
        action = request.form.get("action")
        if action == "delete":
            audit.record("course.lesson_deleted", row.title)
            db.session.delete(row)
            db.session.commit()
            return back(course_id, "#content")
        if action == "remove_file":
            for material in list(row.materials):
                if material.id == request.form.get("material_id", type=int):
                    row.materials.remove(material)
        else:
            video = forms.line("video_url", 300)
            if video and not learning.embed_url(video):
                flash("Use a YouTube or Vimeo link for videos.", "error")
                video = row.video_url
            row.title = forms.line("title") or row.title
            row.position = forms.integer("position", row.position, 1, 999)
            row.body, row.video_url = forms.block("body"), video
            try:
                record = storage.save(request.files.get("material"))
                if record:
                    row.materials.append(LessonMaterial(file=record))
            except storage.UploadError as error:
                flash(str(error), "error")
        db.session.commit()
        flash("Lesson saved.", "success")
        return redirect(url_for(".lesson", lesson_id=row.id))
    return render_template("app/academy/lesson.html", lesson=row)


@bp.post("/courses/<int:course_id>/questions")
def add_question(course_id):
    owned(forms.get_or_404(Course, course_id))
    kind = forms.choice("kind", ("mcq", "tf", "short"))
    prompt, answer = forms.block("prompt", 2000), forms.line("answer", 500)
    options = "\n".join(filter(None, (" ".join(o.split()) for o in forms.block("options", 3000).split("\n"))))
    if kind == "tf":
        answer = answer.capitalize()
    valid = prompt and answer and {
        "mcq": len(options.split("\n")) >= 2 and answer in options.split("\n"),
        "tf": answer in ("True", "False"), "short": True}[kind]
    if valid:
        db.session.add(Question(course_id=course_id, kind=kind, prompt=prompt, answer=answer,
                                options=options if kind == "mcq" else "",
                                points=forms.integer("points", 1, 1, 100)))
        db.session.commit()
        flash("Question added to the bank.", "success")
    else:
        flash("Check the question. For multiple choice the answer must match one option exactly; "
              "for true/false it must be True or False.", "error")
    return back(course_id, "#quizzes")


@bp.post("/courses/<int:course_id>/quizzes")
def add_quiz(course_id):
    owned(forms.get_or_404(Course, course_id))
    title = forms.line("title")
    if forms.required(title):
        quiz = Quiz(course_id=course_id, title=title, pass_mark=forms.integer("pass_mark", 70, 0, 100),
                    attempts_allowed=forms.integer("attempts", 3, 1, 50), minutes=forms.integer("minutes", 0, 0, 600))
        db.session.add(quiz)
        db.session.commit()
        return redirect(url_for(".quiz", quiz_id=quiz.id))
    return back(course_id, "#quizzes")


@bp.route("/quizzes/<int:quiz_id>", methods=["GET", "POST"])
def quiz(quiz_id):
    row = course_of(Quiz, quiz_id)
    bank = db.session.query(Question).filter_by(course_id=row.course_id).order_by(Question.id).all()
    if request.method == "POST":
        if request.form.get("action") == "delete":
            course_id = row.course_id
            audit.record("course.quiz_deleted", row.title)
            db.session.delete(row)
            db.session.commit()
            return back(course_id, "#quizzes")
        row.title = forms.line("title") or row.title
        row.pass_mark = forms.integer("pass_mark", row.pass_mark, 0, 100)
        row.attempts_allowed = forms.integer("attempts", row.attempts_allowed, 1, 50)
        row.minutes = forms.integer("minutes", row.minutes, 0, 600)
        row.show_answers = request.form.get("show_answers") == "1"
        if row.attempts:
            flash("Learners have started this quiz, so its questions were left unchanged.", "warn")
        else:
            chosen = set(request.form.getlist("questions"))
            row.questions = [q for q in bank if str(q.id) in chosen]
        db.session.commit()
        flash("Quiz saved.", "success")
        return redirect(url_for(".quiz", quiz_id=row.id))
    return render_template("app/academy/quiz.html", quiz=row, bank=bank)


@bp.post("/courses/<int:course_id>/assignments")
def add_assignment(course_id):
    owned(forms.get_or_404(Course, course_id))
    title = forms.line("title")
    if forms.required(title):
        db.session.add(Assignment(course_id=course_id, title=title, instructions=forms.block("instructions"),
                                  due_date=forms.day("due_date")))
        db.session.commit()
    return back(course_id, "#assignments")


@bp.post("/assignments/<int:assignment_id>/delete")
def delete_assignment(assignment_id):
    row = course_of(Assignment, assignment_id)
    course_id = row.course_id
    audit.record("course.assignment_deleted", row.title)
    db.session.delete(row)
    db.session.commit()
    return back(course_id, "#assignments")


@bp.route("/submissions/<int:submission_id>", methods=["GET", "POST"])
def submission(submission_id):
    row = course_of(Submission, submission_id)
    if row.enrolment.user_id == current_user.id:
        abort(403)  # nobody grades their own work
    if request.method == "POST":
        value = request.form.get("score", type=int)
        if value is None or not 0 <= value <= 100:
            flash("Enter a score from 0 to 100.", "error")
        else:
            row.score, row.feedback = value, forms.block("feedback", 3000)
            row.graded_by_id, row.graded_at = current_user.id, utcnow()
            notify(row.enrolment.user, "Assignment graded", f"{row.assignment.title}: {value}%",
                   f"/app/learning/{row.enrolment_id}", "learning")
            audit.record("course.graded", row.enrolment.user.email, f"{row.assignment.title}: {value}")
            learning.evaluate(row.enrolment)
            db.session.commit()
            flash("Grade saved.", "success")
            return redirect(url_for(".home"))
    return render_template("app/academy/submission.html", row=row)


@bp.route("/submissions/<int:submission_id>/file")
def submission_file(submission_id):
    row = course_of(Submission, submission_id)
    return storage.send(row.file) if row.file else abort(404)


@bp.route("/attempts/<int:attempt_id>", methods=["GET", "POST"])
def attempt(attempt_id):
    row = course_of(QuizAttempt, attempt_id)
    if row.enrolment.user_id == current_user.id:
        abort(403)
    if not row.submitted_at:
        abort(404)
    pending = [q for q in row.quiz.questions if row.awarded.get(str(q.id)) is None]
    if request.method == "POST" and pending:
        awarded = dict(row.awarded)
        for question in pending:
            value = request.form.get(f"points_{question.id}", type=int)
            if value is None or not 0 <= value <= question.points:
                flash("Give points for every answer, within the maximum.", "error")
                break
            awarded[str(question.id)] = value
        else:
            row.awarded, row.feedback = awarded, forms.block("feedback", 3000)
            learning.score(row)
            notify(row.enrolment.user, "Quiz graded", f"{row.quiz.title}: {row.percent}%",
                   f"/app/learning/{row.enrolment_id}", "learning")
            learning.evaluate(row.enrolment)
            db.session.commit()
            flash("Quiz graded.", "success")
            return redirect(url_for(".home"))
    return render_template("app/academy/attempt.html", attempt=row, pending=pending)


@bp.post("/enrolments/<int:enrolment_id>")
def enrolment(enrolment_id):
    manager_only()
    row = forms.get_or_404(Enrolment, enrolment_id)
    status = forms.choice("status", ("active", "withdrawn"))
    if row.status == "completed":
        abort(400)
    if status == "active" and row.status != "active" and learning.seats_left(row.course) == 0:
        flash("The course is full.", "error")
    else:
        row.status = status
        audit.record("course.enrolment", row.user.email, f"{row.course.title}: {status}")
        notify(row.user, "Enrolment updated", f"{row.course.title}: {status}", "/app/learning", "learning")
        db.session.commit()
        learning.evaluate(row)
        db.session.commit()
    return back(row.course_id, "#learners")


@bp.post("/courses/<int:course_id>/enrol-group")
def enrol_group(course_id):
    """Corporate training: enrol every active account linked to an organisation."""
    manager_only()
    course = forms.get_or_404(Course, course_id)
    organisation = forms.get_or_404(Organisation, request.form.get("organisation_id", type=int))
    people = db.session.query(User).filter_by(organisation_id=organisation.id, active=True).all()
    existing = {e.user_id for e in course.enrolments}
    added = full = 0
    for person in people:
        if person.id in existing or person.can("corporate.view"):
            continue
        if course.capacity and learning.seats_left(course) == 0:
            full += 1
            continue
        course.enrolments.append(Enrolment(user=person, status="active"))
        notify(person, "You have been enrolled", course.title, "/app/learning", "learning")
        added += 1
    audit.record("course.group_enrolled", course.title, f"{organisation.name}: {added}")
    db.session.commit()
    flash(f"Enrolled {added} people from {organisation.name}."
          + (f" {full} could not be added: the course is full." if full else ""), "success")
    return back(course_id, "#learners")


@bp.post("/enrolments/<int:enrolment_id>/resit")
def grant_resit(enrolment_id):
    """The facilitator or an academy manager allows one more quiz attempt."""
    row = forms.get_or_404(Enrolment, enrolment_id)
    owned(row.course)
    row.extra_attempts += 1
    row.resit_requested = False
    audit.record("course.resit_granted", row.user.email, row.course.title)
    notify(row.user, "Extra attempt allowed", row.course.title, "/app/learning", "learning")
    db.session.commit()
    flash("One more attempt allowed on each quiz in this course.", "success")
    return back(row.course_id, "#learners")


@bp.post("/courses/<int:course_id>/enrol-list")
def enrol_list(course_id):
    """Bulk enrolment from a pasted list of emails, with a result for every row."""
    manager_only()
    course = forms.get_or_404(Course, course_id)
    cohort = forms.line("cohort", 80)
    existing = {e.user_id for e in course.enrolments}
    added, problems = 0, []
    lines = [v.strip().lower() for v in forms.block("emails", 20000).replace(",", "\n").split("\n") if v.strip()]
    for number, address in enumerate(lines[:500], 1):
        person = db.session.query(User).filter(func.lower(User.email) == address, User.active).first()
        if not person:
            problems.append((number, address, "No active account with this email"))
        elif person.id in existing:
            problems.append((number, address, "Already on this course"))
        elif course.capacity and learning.seats_left(course) == 0:
            problems.append((number, address, "Course is full"))
        else:
            course.enrolments.append(Enrolment(user=person, status="active", cohort=cohort))
            existing.add(person.id)
            notify(person, "You have been enrolled", course.title, "/app/learning", "learning")
            added += 1
    audit.record("course.bulk_enrolled", course.title, f"{added} added, {len(problems)} not added")
    db.session.commit()
    return render_template("app/academy/bulk_result.html", course=course, added=added, problems=problems)


@bp.post("/certificates/<int:enrolment_id>/revoke")
def revoke(enrolment_id):
    manager_only()
    row = forms.get_or_404(Enrolment, enrolment_id)
    if not row.certificate:
        abort(404)
    row.certificate.revoked_at = None if row.certificate.revoked_at else utcnow()
    audit.record("certificate.revoked" if row.certificate.revoked_at else "certificate.restored",
                 row.certificate.reference)
    db.session.commit()
    return back(row.course_id, "#learners")
