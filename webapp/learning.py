"""Public catalogue, certificate checks, and the learner's own pages."""
import io

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import forms
from .extensions import db, limiter
from .models import User, utcnow
from .models_modules import (Assignment, Category, Certificate, Course, Enrolment, Lesson, Quiz, Submission)
from .services import learning, settings, storage
from .services import audit
from .services.notify import notify, notify_permission

bp = Blueprint("learning", __name__)


@bp.get("/academy")
def catalogue():
    query = db.session.query(Course).filter(Course.status.in_(learning.LISTED))
    if not learning.is_internal(current_user):
        query = query.filter(Course.access != "internal")
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.filter(Course.title.icontains(term, autoescape=True))
    category = request.args.get("category", type=int)
    if category:
        query = query.filter_by(category_id=category)
    return render_template("site/catalogue.html", courses=query.order_by(Course.title).all(),
                           categories=db.session.query(Category).order_by(Category.name).all())


def my_enrolment(course_id):
    return db.session.query(Enrolment).filter_by(course_id=course_id, user_id=current_user.id).first()


@bp.get("/academy/<int:course_id>")
def detail(course_id):
    course = forms.get_or_404(Course, course_id)
    mine = my_enrolment(course_id) if current_user.is_authenticated else None
    if not learning.can_see(current_user, course) and not mine \
            and not (current_user.is_authenticated and learning.can_teach(current_user, course)):
        abort(404)
    return render_template("site/course.html", course=course, mine=mine, seats=learning.seats_left(course),
                           enrolling=course.status in learning.ENROLLING)


@bp.get("/academy/<int:course_id>/image")
def image(course_id):
    course = forms.get_or_404(Course, course_id)
    allowed = learning.can_see(current_user, course) or (
        current_user.is_authenticated and (learning.can_teach(current_user, course) or my_enrolment(course_id)))
    if not allowed or not course.thumbnail:
        abort(404)
    return storage.send(course.thumbnail, inline=True)


@bp.post("/academy/<int:course_id>/enrol")
@login_required
def enrol(course_id):
    course = forms.get_or_404(Course, course_id)
    if not learning.can_see(current_user, course) or course.status not in learning.ENROLLING:
        abort(403)
    row = my_enrolment(course_id)
    if row and row.status != "withdrawn":
        return redirect(url_for(".study", enrolment_id=row.id))
    if learning.seats_left(course) == 0:
        flash("Sorry, this course is full.", "error")
        return redirect(url_for(".detail", course_id=course_id))
    status = "pending" if course.access == "approval" else "active"
    if row:
        row.status = status
    else:
        row = Enrolment(course=course, user=current_user._get_current_object(), status=status)
        db.session.add(row)
    for teacher in course.instructors:
        notify(teacher, "New course enrolment", f"{current_user.full_name}: {course.title}",
               f"/app/academy/courses/{course.id}", "learning")
    notify_permission("courses.manage", "New course enrolment", f"{current_user.full_name}: {course.title}",
                      f"/app/academy/courses/{course.id}", "learning")
    db.session.commit()
    flash("Request sent. You will be notified when it is approved." if status == "pending"
          else "You are enrolled.", "success")
    return redirect(url_for(".dashboard"))


@bp.get("/app/learning")
@login_required
def dashboard():
    rows = (db.session.query(Enrolment).filter_by(user_id=current_user.id)
            .order_by(Enrolment.enrolled_at.desc()).all())
    taken = {r.course_id for r in rows}
    suggested = [c for c in db.session.query(Course).filter(Course.status.in_(learning.ENROLLING))
                 if c.id not in taken and learning.can_see(current_user, c)][:3]
    active = [r for r in rows if r.status == "active"]
    assignments = [(r, a) for r in active for a in r.course.assignments
                   if not any(s.assignment_id == a.id for s in r.submissions)]
    quizzes = [(r, q) for r in active for q in r.course.quizzes
               if q.questions and (learning.best_percent(r, q) or 0) < q.pass_mark]
    recent = sorted(((p.completed_at, r, p.lesson_id) for r in rows for p in r.progress),
                    key=lambda x: (x[0], x[2]), reverse=True)[:6]
    lessons = {lesson.id: lesson.title for r in rows for lesson in r.course.lessons}
    return render_template("app/learning/home.html", rows=rows, percent=learning.percent, suggested=suggested,
                           assignments=assignments, quizzes=quizzes,
                           recent=[(when, r, lessons.get(i, "Lesson")) for when, r, i in recent])


def own(enrolment_id):
    """A learner can only ever reach their own enrolment."""
    row = db.session.get(Enrolment, enrolment_id)
    if not row or row.user_id != current_user.id or row.status not in ("active", "completed"):
        abort(404)
    if row.course.status not in learning.STUDYABLE:
        abort(404)
    return row


def child(row, model, ident):
    item = forms.get_or_404(model, ident)
    course_id = item.module.course_id if model is Lesson else item.course_id
    if course_id != row.course_id:
        abort(404)
    return item


@bp.get("/app/learning/<int:enrolment_id>")
@login_required
def study(enrolment_id):
    row = own(enrolment_id)
    return render_template("app/learning/course.html", row=row, percent=learning.percent(row),
                           done=learning.done_lessons(row), outstanding=learning.outstanding(row),
                           best={q.id: learning.best_percent(row, q) for q in row.course.quizzes},
                           used={q.id: learning.attempts_used(row, q) for q in row.course.quizzes},
                           submitted={s.assignment_id: s for s in row.submissions})


@bp.post("/app/learning/<int:enrolment_id>/resit")
@login_required
def request_resit(enrolment_id):
    row = own(enrolment_id)
    if row.status == "active" and not row.resit_requested:
        row.resit_requested = True
        for person in row.course.instructors:
            notify(person, "Resit requested", f"{current_user.full_name}: {row.course.title}",
                   f"/app/academy/courses/{row.course_id}#learners", "learning")
        audit.record("course.resit_requested", row.course.title, current_user.email)
        db.session.commit()
    flash("Your resit request has been sent to the facilitator.", "success")
    return redirect(url_for(".study", enrolment_id=row.id))


@bp.route("/app/learning/<int:enrolment_id>/lessons/<int:lesson_id>", methods=["GET", "POST"])
@login_required
def lesson(enrolment_id, lesson_id):
    row = own(enrolment_id)
    item = child(row, Lesson, lesson_id)
    order = row.course.lessons
    index = next(i for i, x in enumerate(order) if x.id == item.id)
    following = order[index + 1] if index + 1 < len(order) else None
    if request.method == "POST":
        learning.complete_lesson(row, item)
        db.session.commit()
        if following:
            return redirect(url_for(".lesson", enrolment_id=row.id, lesson_id=following.id))
        return redirect(url_for(".study", enrolment_id=row.id))
    return render_template("app/learning/lesson.html", row=row, lesson=item, following=following,
                           previous=order[index - 1] if index else None,
                           done=item.id in learning.done_lessons(row),
                           video=learning.embed_url(item.video_url) if item.video_url else None)


@bp.get("/app/learning/<int:enrolment_id>/files/<int:material_id>")
@login_required
def material(enrolment_id, material_id):
    row = db.session.get(Enrolment, enrolment_id)
    teaching = row and learning.can_teach(current_user, row.course)
    if not teaching:
        row = own(enrolment_id)
    for item in row.course.lessons:
        for entry in item.materials:
            if entry.id == material_id:
                return storage.send(entry.file)
    abort(404)


@bp.get("/app/academy-files/<int:lesson_id>/<int:material_id>")
@login_required
def teacher_material(lesson_id, material_id):
    item = forms.get_or_404(Lesson, lesson_id)
    if not learning.can_teach(current_user, item.module.course):
        abort(403)
    entry = next((m for m in item.materials if m.id == material_id), None) or abort(404)
    return storage.send(entry.file)


@bp.route("/app/learning/<int:enrolment_id>/quizzes/<int:quiz_id>", methods=["GET", "POST"])
@login_required
def quiz(enrolment_id, quiz_id):
    row = own(enrolment_id)
    item = child(row, Quiz, quiz_id)
    if not item.questions:
        abort(404)
    attempt = learning.open_attempt(row, item)
    if attempt and learning.time_up(attempt) and request.method == "GET":
        learning.mark(attempt, {})
        db.session.commit()
        flash("Time ran out on your last attempt.", "warn")
        attempt = None
    if request.method == "POST":
        action = request.form.get("action")
        if action == "start" and not attempt and row.status == "active":
            if learning.attempts_used(row, item) >= item.attempts_allowed + row.extra_attempts:
                abort(403)
            learning.start_attempt(row, item)
            db.session.commit()
        elif action == "submit" and attempt:
            late = learning.time_up(attempt)
            answers = {} if late else {str(q.id): request.form.get(f"q{q.id}", "")[:500] for q in item.questions}
            learning.mark(attempt, answers)
            if attempt.percent is None:
                for teacher in row.course.instructors:
                    notify(teacher, "Quiz needs grading", f"{current_user.full_name}: {item.title}",
                           f"/app/academy/attempts/{attempt.id}", "learning")
            learning.evaluate(row)
            db.session.commit()
            flash("Time ran out, so the answers were not accepted." if late else
                  "Submitted. Waiting for the instructor to mark the written answers."
                  if attempt.percent is None else f"Submitted. You scored {attempt.percent}%.",
                  "error" if late else "success")
        return redirect(url_for(".quiz", enrolment_id=row.id, quiz_id=item.id))
    past = [a for a in row.attempts if a.quiz_id == item.id and a.submitted_at]
    # Correct answers are released only when allowed and no further attempt is possible or needed.
    finished = (learning.attempts_used(row, item) >= item.attempts_allowed + row.extra_attempts
                or (learning.best_percent(row, item) or 0) >= item.pass_mark) and not attempt
    return render_template("app/learning/quiz.html", row=row, quiz=item, attempt=attempt, past=past,
                           left=item.attempts_allowed + row.extra_attempts - learning.attempts_used(row, item),
                           reveal=item.show_answers and finished and past)


@bp.route("/app/learning/<int:enrolment_id>/assignments/<int:assignment_id>", methods=["GET", "POST"])
@login_required
def assignment(enrolment_id, assignment_id):
    row = own(enrolment_id)
    item = child(row, Assignment, assignment_id)
    mine = next((s for s in row.submissions if s.assignment_id == item.id), None)
    if request.method == "POST":
        passed = mine and mine.score is not None and mine.score >= settings.number("assignment_pass_mark")
        if row.status != "active" or passed:
            abort(403)
        body = forms.block("body")
        try:
            upload = storage.save(request.files.get("file"))
        except storage.UploadError as error:
            flash(str(error), "error")
            return redirect(request.url)
        if not (body or upload):
            flash("Write an answer or attach a file.", "error")
            return redirect(request.url)
        if not mine:
            mine = Submission(assignment=item, enrolment=row)
            db.session.add(mine)
        mine.body, mine.submitted_at = body, utcnow()
        mine.file_id = upload.id if upload else mine.file_id
        mine.score, mine.graded_at, mine.feedback = None, None, ""
        db.session.flush()
        for teacher in row.course.instructors:
            notify(teacher, "Assignment submitted", f"{current_user.full_name}: {item.title}",
                   f"/app/academy/submissions/{mine.id}", "learning")
        db.session.commit()
        flash("Assignment submitted.", "success")
        return redirect(request.url)
    return render_template("app/learning/assignment.html", row=row, assignment=item, mine=mine)


def qr_svg(url):
    import segno
    out = io.BytesIO()
    segno.make(url, error="m").save(out, kind="svg", scale=4, xmldecl=False, svgns=True, omitsize=False)
    return out.getvalue().decode()


@bp.get("/app/certificates/<reference>")
@login_required
def certificate(reference):
    row = db.session.query(Certificate).filter_by(reference=reference).first_or_404()
    enrolment = row.enrolment
    allowed = (enrolment.user_id == current_user.id or learning.can_teach(current_user, enrolment.course)
               or (current_user.can("corporate.view") and current_user.organisation_id
                   and current_user.organisation_id == enrolment.user.organisation_id))
    if not allowed or row.revoked_at:
        abort(404)
    url = current_app.config["BASE_URL"] + url_for(".verify", reference=row.reference)
    return render_template("app/learning/certificate.html", certificate=row, url=url, qr=qr_svg(url))


@bp.get("/verify")
@bp.get("/verify/<reference>")
@limiter.limit("30 per minute")
def verify(reference=None):
    reference = (reference or request.args.get("reference", "")).strip().upper()[:30]
    row = db.session.query(Certificate).filter_by(reference=reference).first() if reference else None
    return render_template("site/verify.html", reference=reference, certificate=row)


@bp.get("/app/team-training")
@login_required
def corporate():
    """A corporate representative sees only their own organisation."""
    if not current_user.can("corporate.view"):
        abort(403)
    rows = []
    if current_user.organisation_id:
        rows = (db.session.query(Enrolment).join(User, Enrolment.user_id == User.id)
                .filter(User.organisation_id == current_user.organisation_id)
                .order_by(User.full_name).all())
    return render_template("app/learning/corporate.html", rows=rows, percent=learning.percent,
                           organisation=current_user.organisation,
                           best=lambda e: [learning.best_percent(e, q) for q in e.course.quizzes])
