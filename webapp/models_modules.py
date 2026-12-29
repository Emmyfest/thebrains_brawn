"""Tables for the Academy, bookings, projects, documents and CRM."""
from .extensions import db
from .models import Organisation, User, timestamp, utcnow

Model = db.Model


def pk():
    return db.Column(db.Integer, primary_key=True)


def fk(target, ondelete="CASCADE", **kw):
    kw.setdefault("nullable", ondelete == "SET NULL")
    kw.setdefault("index", True)
    return db.Column(db.ForeignKey(target, ondelete=ondelete), **kw)


def text(length=None, **kw):
    kw.setdefault("nullable", False)
    kw.setdefault("default", "")
    return db.Column(db.String(length) if length else db.Text, **kw)


def created():
    return timestamp(nullable=False, default=utcnow)


class Setting(Model):
    __tablename__ = "settings"
    key = db.Column(db.String(60), primary_key=True)
    value = text()


class StoredFile(Model):
    __tablename__ = "stored_files"
    id = pk()
    original_name = text(200)
    stored_name = db.Column(db.String(80), unique=True, nullable=False)
    size = db.Column(db.Integer, nullable=False)
    content_type = text(120)
    uploaded_by_id = fk("users.id", "SET NULL")
    created_at = created()


# ---------- Academy ----------
course_instructors = db.Table(
    "course_instructors",
    db.Column("course_id", db.ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True),
    db.Column("user_id", db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))


class Category(Model):
    __tablename__ = "course_categories"
    id = pk()
    name = db.Column(db.String(120), unique=True, nullable=False)


class Course(Model):
    __tablename__ = "courses"
    id = pk()
    title = db.Column(db.String(200), nullable=False)
    summary = text(300)
    description = text()
    objectives = text()
    category_id = fk("course_categories.id", "SET NULL")
    thumbnail_id = fk("stored_files.id", "SET NULL")
    duration_hours = db.Column(db.Integer, nullable=False, default=0)
    capacity = db.Column(db.Integer, nullable=False, default=0)  # 0 = no limit
    access = text(20, default="open")  # open, approval, internal
    status = text(20, default="draft", index=True)
    created_at = created()
    category = db.relationship(Category)
    thumbnail = db.relationship(StoredFile)
    instructors = db.relationship(User, secondary=course_instructors)
    modules = db.relationship("CourseModule", order_by="CourseModule.position, CourseModule.id",
                              cascade="all, delete-orphan", back_populates="course")
    quizzes = db.relationship("Quiz", order_by="Quiz.id", cascade="all, delete-orphan", back_populates="course")
    assignments = db.relationship("Assignment", order_by="Assignment.id", cascade="all, delete-orphan",
                                  back_populates="course")
    enrolments = db.relationship("Enrolment", cascade="all, delete-orphan", back_populates="course")

    @property
    def lessons(self):
        return [lesson for module in self.modules for lesson in module.lessons]


class CourseModule(Model):
    __tablename__ = "course_modules"
    id = pk()
    course_id = fk("courses.id")
    title = db.Column(db.String(200), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=1)
    course = db.relationship(Course, back_populates="modules")
    lessons = db.relationship("Lesson", order_by="Lesson.position, Lesson.id",
                              cascade="all, delete-orphan", back_populates="module")


class Lesson(Model):
    __tablename__ = "lessons"
    id = pk()
    module_id = fk("course_modules.id")
    title = db.Column(db.String(200), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=1)
    body = text()
    video_url = text(300)
    module = db.relationship(CourseModule, back_populates="lessons")
    materials = db.relationship("LessonMaterial", cascade="all, delete-orphan")


class LessonMaterial(Model):
    __tablename__ = "lesson_materials"
    id = pk()
    lesson_id = fk("lessons.id")
    file_id = fk("stored_files.id")
    file = db.relationship(StoredFile)


class Enrolment(Model):
    __tablename__ = "enrolments"
    id = pk()
    course_id = fk("courses.id")
    user_id = fk("users.id")
    status = text(20, default="active")  # pending, active, completed, withdrawn
    enrolled_at = created()
    completed_at = timestamp()
    cohort = db.Column(db.String(80), nullable=False, default="", server_default="")
    extra_attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    resit_requested = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    course = db.relationship(Course, back_populates="enrolments")
    user = db.relationship(User)
    progress = db.relationship("LessonProgress", cascade="all, delete-orphan")
    attempts = db.relationship("QuizAttempt", cascade="all, delete-orphan", back_populates="enrolment")
    submissions = db.relationship("Submission", cascade="all, delete-orphan", back_populates="enrolment")
    certificate = db.relationship("Certificate", uselist=False, cascade="all, delete-orphan",
                                  back_populates="enrolment")
    __table_args__ = (db.UniqueConstraint("course_id", "user_id", name="uq_enrolment"),)


class LessonProgress(Model):
    __tablename__ = "lesson_progress"
    id = pk()
    enrolment_id = fk("enrolments.id")
    lesson_id = fk("lessons.id")
    completed_at = created()
    __table_args__ = (db.UniqueConstraint("enrolment_id", "lesson_id", name="uq_progress"),)


quiz_questions = db.Table(
    "quiz_questions",
    db.Column("quiz_id", db.ForeignKey("quizzes.id", ondelete="CASCADE"), primary_key=True),
    db.Column("question_id", db.ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True))


class Question(Model):
    """The course question bank. A quiz picks questions from it."""
    __tablename__ = "questions"
    id = pk()
    course_id = fk("courses.id")
    kind = text(10)  # mcq, tf, short
    prompt = text()
    options = text()  # one per line (mcq)
    answer = text(500)
    points = db.Column(db.Integer, nullable=False, default=1)

    @property
    def choices(self):
        if self.kind == "tf":
            return ["True", "False"]
        return [o for o in self.options.split("\n") if o]


class Quiz(Model):
    __tablename__ = "quizzes"
    id = pk()
    course_id = fk("courses.id")
    title = db.Column(db.String(200), nullable=False)
    pass_mark = db.Column(db.Integer, nullable=False, default=70)
    attempts_allowed = db.Column(db.Integer, nullable=False, default=3)
    minutes = db.Column(db.Integer, nullable=False, default=0)  # 0 = untimed
    show_answers = db.Column(db.Boolean, nullable=False, default=False)
    course = db.relationship(Course, back_populates="quizzes")
    questions = db.relationship(Question, secondary=quiz_questions, order_by=Question.id)
    attempts = db.relationship("QuizAttempt", cascade="all, delete-orphan", back_populates="quiz")


class QuizAttempt(Model):
    __tablename__ = "quiz_attempts"
    id = pk()
    quiz_id = fk("quizzes.id")
    enrolment_id = fk("enrolments.id")
    number = db.Column(db.Integer, nullable=False)
    started_at = created()
    submitted_at = timestamp()
    answers = db.Column(db.JSON, nullable=False, default=dict)
    awarded = db.Column(db.JSON, nullable=False, default=dict)  # question id -> points, None = to grade
    percent = db.Column(db.Integer)  # None until fully graded
    feedback = text()
    quiz = db.relationship(Quiz, back_populates="attempts")
    enrolment = db.relationship(Enrolment, back_populates="attempts")
    __table_args__ = (db.UniqueConstraint("quiz_id", "enrolment_id", "number", name="uq_attempt"),)


class Assignment(Model):
    __tablename__ = "assignments"
    id = pk()
    course_id = fk("courses.id")
    title = db.Column(db.String(200), nullable=False)
    instructions = text()
    due_date = db.Column(db.Date)
    course = db.relationship(Course, back_populates="assignments")
    submissions = db.relationship("Submission", cascade="all, delete-orphan", back_populates="assignment")


class Submission(Model):
    __tablename__ = "submissions"
    id = pk()
    assignment_id = fk("assignments.id")
    enrolment_id = fk("enrolments.id")
    body = text()
    file_id = fk("stored_files.id", "SET NULL")
    submitted_at = created()
    score = db.Column(db.Integer)  # percent
    feedback = text()
    graded_by_id = fk("users.id", "SET NULL")
    graded_at = timestamp()
    assignment = db.relationship(Assignment, back_populates="submissions")
    enrolment = db.relationship(Enrolment, back_populates="submissions")
    file = db.relationship(StoredFile)
    __table_args__ = (db.UniqueConstraint("assignment_id", "enrolment_id", name="uq_submission"),)


class Certificate(Model):
    __tablename__ = "certificates"
    id = pk()
    enrolment_id = fk("enrolments.id", unique=True)
    reference = db.Column(db.String(30), unique=True, nullable=False)
    learner_name = text(160)
    course_title = text(200)
    issued_at = created()
    revoked_at = timestamp()
    enrolment = db.relationship(Enrolment, back_populates="certificate")


# ---------- Bookings ----------
service_consultants = db.Table(
    "service_consultants",
    db.Column("service_id", db.ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
    db.Column("user_id", db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))


class Service(Model):
    __tablename__ = "services"
    id = pk()
    name = db.Column(db.String(160), unique=True, nullable=False)
    description = text(500)
    minutes = db.Column(db.Integer, nullable=False, default=60)
    active = db.Column(db.Boolean, nullable=False, default=True)
    consultants = db.relationship(User, secondary=service_consultants)


class BlockedDate(Model):
    __tablename__ = "blocked_dates"
    day = db.Column(db.Date, primary_key=True)
    reason = text(160)


class Booking(Model):
    __tablename__ = "bookings"
    id = pk()
    reference = db.Column(db.String(20), unique=True, nullable=False)
    service_id = fk("services.id", "RESTRICT")
    name = text(200)
    email = text(254, index=True)
    phone = text(50)
    message = text()
    starts_at = timestamp(nullable=False, index=True)
    ends_at = timestamp(nullable=False)
    status = text(20, default="pending", index=True)
    consultant_id = fk("users.id", "SET NULL")
    internal_notes = text()
    rescheduled = db.Column(db.Boolean, nullable=False, default=False)
    email_status = text(20, default="pending")
    reminded_at = timestamp()
    created_at = created()
    service = db.relationship(Service)
    consultant = db.relationship(User)
    events = db.relationship("BookingEvent", cascade="all, delete-orphan", order_by="BookingEvent.id")


class BookingSlot(Model):
    """One row per 5 minutes held. The primary key makes double booking impossible."""
    __tablename__ = "booking_slots"
    resource = db.Column(db.Integer, primary_key=True)  # consultant id, or 0 for the shared diary
    slot = db.Column(db.String(16), primary_key=True)   # UTC yyyy-mm-ddThh:mm
    booking_id = fk("bookings.id")


class BookingEvent(Model):
    __tablename__ = "booking_events"
    id = pk()
    booking_id = fk("bookings.id")
    actor_id = fk("users.id", "SET NULL")
    text = db.Column(db.String(500), nullable=False)
    created_at = created()
    actor = db.relationship(User)


# ---------- Projects ----------
project_members = db.Table(
    "project_members",
    db.Column("project_id", db.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    db.Column("user_id", db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))


class Project(Model):
    __tablename__ = "projects"
    id = pk()
    name = db.Column(db.String(200), nullable=False)
    organisation_id = fk("organisations.id", "SET NULL")
    manager_id = fk("users.id", "SET NULL")
    objectives = text()
    scope = text()
    status = text(20, default="planning", index=True)
    start_date = db.Column(db.Date)
    due_date = db.Column(db.Date)
    closure_requested = db.Column(db.Boolean, nullable=False, default=False)
    created_at = created()
    organisation = db.relationship(Organisation)
    manager = db.relationship(User)
    members = db.relationship(User, secondary=project_members)
    milestones = db.relationship("Milestone", cascade="all, delete-orphan", order_by="Milestone.due_date")
    tasks = db.relationship("Task", cascade="all, delete-orphan", order_by="Task.id", back_populates="project")
    entries = db.relationship("ProjectEntry", cascade="all, delete-orphan", order_by="ProjectEntry.id.desc()")
    files = db.relationship("Attachment", cascade="all, delete-orphan")

    @property
    def progress(self):
        return round(100 * sum(t.status == "done" for t in self.tasks) / len(self.tasks)) if self.tasks else 0


class Milestone(Model):
    __tablename__ = "milestones"
    id = pk()
    project_id = fk("projects.id")
    title = db.Column(db.String(200), nullable=False)
    due_date = db.Column(db.Date)
    done = db.Column(db.Boolean, nullable=False, default=False)


class Task(Model):
    __tablename__ = "tasks"
    id = pk()
    project_id = fk("projects.id")
    parent_id = fk("tasks.id", nullable=True)
    title = db.Column(db.String(200), nullable=False)
    description = text()
    assignee_id = fk("users.id", "SET NULL")
    priority = text(10, default="medium")
    status = text(10, default="todo", index=True)
    due_date = db.Column(db.Date, index=True)
    reminded = db.Column(db.Boolean, nullable=False, default=False)
    created_at = created()
    project = db.relationship(Project, back_populates="tasks")
    assignee = db.relationship(User)
    parent = db.relationship("Task", remote_side=[id], back_populates="subtasks")
    subtasks = db.relationship("Task", back_populates="parent", cascade="all, delete-orphan")
    events = db.relationship("TaskEvent", cascade="all, delete-orphan", order_by="TaskEvent.id")
    files = db.relationship("Attachment", cascade="all, delete-orphan", overlaps="files")


class TaskEvent(Model):
    __tablename__ = "task_events"
    id = pk()
    task_id = fk("tasks.id")
    actor_id = fk("users.id", "SET NULL")
    kind = text(10)  # comment, history
    text = db.Column(db.Text, nullable=False)
    created_at = created()
    actor = db.relationship(User)


class ProjectEntry(Model):
    __tablename__ = "project_entries"
    id = pk()
    project_id = fk("projects.id")
    author_id = fk("users.id", "SET NULL")
    kind = text(10)  # comment, risk, issue, decision, activity
    text = db.Column(db.Text, nullable=False)
    resolved = db.Column(db.Boolean, nullable=False, default=False)
    created_at = created()
    author = db.relationship(User)


class Attachment(Model):
    __tablename__ = "attachments"
    id = pk()
    project_id = fk("projects.id")
    task_id = fk("tasks.id", nullable=True)
    file_id = fk("stored_files.id")
    file = db.relationship(StoredFile)


# ---------- Documents ----------
department_roles = db.Table(
    "department_roles",
    db.Column("department_id", db.ForeignKey("departments.id", ondelete="CASCADE"), primary_key=True),
    db.Column("role_id", db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True))


class Department(Model):
    __tablename__ = "departments"
    id = pk()
    name = db.Column(db.String(160), unique=True, nullable=False)
    roles = db.relationship("Role", secondary=department_roles)


class Folder(Model):
    __tablename__ = "folders"
    id = pk()
    department_id = fk("departments.id")
    name = db.Column(db.String(160), nullable=False)
    __table_args__ = (db.UniqueConstraint("department_id", "name", name="uq_folder"),)


class Document(Model):
    __tablename__ = "documents"
    id = pk()
    department_id = fk("departments.id", "RESTRICT")
    folder_id = fk("folders.id", "SET NULL")
    title = db.Column(db.String(200), nullable=False)
    category = text(120)
    owner_id = fk("users.id", "SET NULL")
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = created()
    department = db.relationship(Department)
    folder = db.relationship(Folder)
    owner = db.relationship(User)
    versions = db.relationship("DocumentVersion", cascade="all, delete-orphan",
                               order_by="DocumentVersion.number.desc()")
    events = db.relationship("DocumentEvent", cascade="all, delete-orphan", order_by="DocumentEvent.id.desc()")


class DocumentVersion(Model):
    __tablename__ = "document_versions"
    id = pk()
    document_id = fk("documents.id")
    file_id = fk("stored_files.id", "RESTRICT")
    number = db.Column(db.Integer, nullable=False)
    note = text(300)
    created_at = created()
    file = db.relationship(StoredFile)
    __table_args__ = (db.UniqueConstraint("document_id", "number", name="uq_version"),)


class DocumentEvent(Model):
    __tablename__ = "document_events"
    id = pk()
    document_id = fk("documents.id")
    actor_id = fk("users.id", "SET NULL")
    action = text(120)
    created_at = created()
    actor = db.relationship(User)


# ---------- CRM ----------
class Client(Model):
    __tablename__ = "clients"
    id = pk()
    name = db.Column(db.String(200), nullable=False)  # contact person
    organisation_id = fk("organisations.id", "SET NULL")
    email = text(254, index=True)
    phone = text(50)
    source = text(60)
    service_interest = text(200)
    manager_id = fk("users.id", "SET NULL")
    stage = text(20, default="new", index=True)
    follow_up = db.Column(db.Date, index=True)
    notes = text()
    converted_at = timestamp()
    created_at = created()
    organisation = db.relationship(Organisation)
    manager = db.relationship(User)
    interactions = db.relationship("Interaction", cascade="all, delete-orphan", order_by="Interaction.id.desc()")
    proposals = db.relationship("Proposal", cascade="all, delete-orphan", order_by="Proposal.id.desc()")


class Interaction(Model):
    __tablename__ = "interactions"
    id = pk()
    client_id = fk("clients.id")
    author_id = fk("users.id", "SET NULL")
    kind = text(20)
    text = db.Column(db.Text, nullable=False)
    created_at = created()
    author = db.relationship(User)


class Proposal(Model):
    __tablename__ = "proposals"
    id = pk()
    client_id = fk("clients.id")
    title = db.Column(db.String(200), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    status = text(20, default="draft")
    file_id = fk("stored_files.id", "SET NULL")
    created_at = created()
    file = db.relationship(StoredFile)


# ---------- Registers (planning, HR, compliance, client service, governance) ----------
class Record(Model):
    """One entry in any register. webapp/registers.py defines the fields of each register."""
    __tablename__ = "records"
    id = pk()
    register = db.Column(db.String(40), nullable=False, index=True)
    project_id = fk("projects.id", nullable=True)
    title = db.Column(db.String(200), nullable=False)
    status = text(30, index=True)
    data = db.Column(db.JSON, nullable=False, default=dict)
    owner_id = fk("users.id", "SET NULL")
    due_date = db.Column(db.Date, index=True)
    reference = db.Column(db.String(24), unique=True)
    created_by_id = fk("users.id", "SET NULL")
    created_at = created()
    updated_at = timestamp(nullable=False, default=utcnow, onupdate=utcnow)
    project = db.relationship("Project")
    owner = db.relationship(User, foreign_keys=[owner_id])


class PageView(Model):
    """Anonymous daily page counts, recorded only after a visitor accepts analytics."""
    __tablename__ = "page_views"
    day = db.Column(db.Date, primary_key=True)
    path = db.Column(db.String(120), primary_key=True)
    views = db.Column(db.Integer, nullable=False, default=0)
