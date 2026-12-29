"""Academy rules: visibility, progress, grading and certificates."""
import secrets
from datetime import timedelta

from ..extensions import db
from ..models import aware, utcnow
from ..models_modules import Certificate, Course, LessonProgress, QuizAttempt
from . import audit, settings
from .notify import notify

COURSE_STATUSES = {"draft": "Draft", "review": "Under review", "published": "Published",
                   "enrolment": "Enrolment open", "active": "Active", "completed": "Completed",
                   "archived": "Archived"}
LISTED = ("published", "enrolment", "active")    # shown in the catalogue
ENROLLING = ("enrolment", "active")              # accept new learners
STUDYABLE = ("published", "enrolment", "active", "completed")


def is_internal(user):
    return user.is_authenticated and user.can("dashboard.view")


def can_see(user, course):
    return course.status in LISTED and (course.access != "internal" or is_internal(user))


def can_teach(user, course):
    return user.can("courses.manage") or (user.can("courses.teach") and user in course.instructors)


def seats_left(course):
    if not course.capacity:
        return None
    return max(course.capacity - sum(e.status in ("active", "completed") for e in course.enrolments), 0)


def done_lessons(enrolment):
    return {p.lesson_id for p in enrolment.progress}


def percent(enrolment):
    lessons = enrolment.course.lessons
    if not lessons:
        return 0
    done = done_lessons(enrolment)
    return round(100 * sum(lesson.id in done for lesson in lessons) / len(lessons))


def best_percent(enrolment, quiz):
    scores = [a.percent for a in enrolment.attempts if a.quiz_id == quiz.id and a.percent is not None]
    return max(scores, default=None)


def outstanding(enrolment):
    """What still stands between a learner and the certificate."""
    course, items = enrolment.course, []
    if not course.lessons:
        items.append("The course has no lessons yet.")
    elif percent(enrolment) < 100:
        items.append("Complete every lesson.")
    for quiz in course.quizzes:
        best = best_percent(enrolment, quiz)
        if quiz.questions and (best is None or best < quiz.pass_mark):
            items.append(f"Pass the quiz “{quiz.title}” ({quiz.pass_mark}%).")
    needed = settings.number("assignment_pass_mark")
    for assignment in course.assignments:
        if not any(s.assignment_id == assignment.id and s.score is not None and s.score >= needed
                   for s in enrolment.submissions):
            items.append(f"Pass the assignment “{assignment.title}”.")
    return items


def evaluate(enrolment):
    """Complete the course and issue the certificate once everything is done."""
    db.session.flush()
    db.session.refresh(enrolment)
    if enrolment.status != "active" or enrolment.certificate or outstanding(enrolment):
        return None
    enrolment.status, enrolment.completed_at = "completed", utcnow()
    certificate = Certificate(reference=f"BB-{utcnow():%Y}-{secrets.token_hex(4).upper()}",
                              learner_name=enrolment.user.full_name, course_title=enrolment.course.title)
    enrolment.certificate = certificate
    audit.record("certificate.issued", certificate.reference, enrolment.user.email)
    notify(enrolment.user, "Certificate earned", enrolment.course.title,
           "/app/learning", "learning")
    return certificate


def time_up(attempt):
    """Allow one minute of grace for slow connections."""
    minutes = attempt.quiz.minutes
    return bool(minutes) and utcnow() > aware(attempt.started_at) + timedelta(minutes=minutes, seconds=60)


def normal(value):
    return " ".join(str(value).split()).casefold()


def mark(attempt, answers):
    """Auto-grade. A short answer that does not match waits for the instructor."""
    awarded = {}
    for question in attempt.quiz.questions:
        given = answers.get(str(question.id), "")
        accepted = [normal(a) for a in question.answer.split("|")]
        if normal(given) in accepted:
            awarded[str(question.id)] = question.points
        elif question.kind == "short" and given.strip():
            awarded[str(question.id)] = None
        else:
            awarded[str(question.id)] = 0
    attempt.answers, attempt.awarded, attempt.submitted_at = answers, awarded, utcnow()
    score(attempt)


def score(attempt):
    points = {str(q.id): q.points for q in attempt.quiz.questions}
    total = sum(points.values())
    if any(v is None for v in attempt.awarded.values()):
        attempt.percent = None
    else:
        attempt.percent = round(100 * sum(attempt.awarded.values()) / total) if total else 0


def open_attempt(enrolment, quiz):
    for attempt in enrolment.attempts:
        if attempt.quiz_id == quiz.id and attempt.submitted_at is None:
            return attempt
    return None


def attempts_used(enrolment, quiz):
    return sum(a.quiz_id == quiz.id for a in enrolment.attempts)


def start_attempt(enrolment, quiz):
    attempt = QuizAttempt(quiz=quiz, enrolment=enrolment, number=attempts_used(enrolment, quiz) + 1,
                          answers={}, awarded={})
    db.session.add(attempt)
    return attempt


def complete_lesson(enrolment, lesson):
    if lesson.id not in done_lessons(enrolment):
        enrolment.progress.append(LessonProgress(lesson_id=lesson.id))
        evaluate(enrolment)


def embed_url(url):
    """Turn a YouTube or Vimeo link into a privacy-friendly embed address."""
    import re
    match = re.match(r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([\w-]{11})", url)
    if match:
        return f"https://www.youtube-nocookie.com/embed/{match[1]}"
    match = re.match(r"https?://(?:www\.|player\.)?vimeo\.com/(?:video/)?(\d+)", url)
    return f"https://player.vimeo.com/video/{match[1]}" if match else None


def new_course_query(user):
    query = db.session.query(Course)
    if not user.can("courses.manage"):
        query = query.filter(Course.instructors.any(id=user.id))
    return query
