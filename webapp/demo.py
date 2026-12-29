"""Clearly labelled demo records for trying the system locally. Never for production."""
import secrets
from datetime import timedelta, timezone
from decimal import Decimal

from .auth import find_user, set_password
from .extensions import db
from .helpers import today
from .models import Enquiry, Organisation, Role, User, utcnow
from .models_modules import (Assignment, Booking, Category, Client, Course, CourseModule, Lesson, Milestone,
                             Project, Proposal, Question, Quiz, Service, Task)
from .permissions import seed
from .seeding import seed_modules
from .services import booking as rules

PEOPLE = [("founder", "founder@demo.local", "Demo Founder"), ("ops-admin", "admin@demo.local", "Ada Demo"),
          ("staff", "staff@demo.local", "Tunde Demo"), ("instructor", "teacher@demo.local", "Ife Demo"),
          ("learner", "learner@demo.local", "Lara Demo"), ("corporate-rep", "rep@demo.local", "Remi Demo")]


def load():
    seed()
    seed_modules()
    password = "demo-" + secrets.token_urlsafe(9)
    organisation = db.session.query(Organisation).filter_by(name="Demo Company Ltd").first() \
        or Organisation(name="Demo Company Ltd")
    db.session.add(organisation)
    people, created = {}, []
    for slug, email, name in PEOPLE:
        user = find_user(email)
        if not user:
            user = User(email=email, full_name=name, session_version=1, email_verified_at=utcnow(),
                        roles=[db.session.query(Role).filter_by(slug=slug).one()],
                        organisation=organisation if slug in ("learner", "corporate-rep") else None)
            set_password(user, password)
            db.session.add(user)
            created.append(email)
        people[slug] = user
    db.session.flush()
    if not db.session.query(Course).filter_by(title="Demo: Project Management Basics").first():
        course = Course(title="Demo: Project Management Basics", status="enrolment", duration_hours=4,
                        summary="Plan, run and close a small project.",
                        description="A demonstration course. Replace it with real content.",
                        objectives="Write a project goal\nBuild a simple plan\nTrack risks",
                        category=db.session.query(Category).filter_by(name="Project Management").first()
                        or Category(name="Project Management"), instructors=[people["instructor"]])
        module = CourseModule(title="Getting started", position=1)
        module.lessons = [Lesson(title="What is a project?", position=1, body="A project has a start, an end and a goal."),
                          Lesson(title="Making a plan", position=2, body="List the work, owners and dates.")]
        course.modules.append(module)
        db.session.add(course)
        db.session.flush()
        question = Question(course_id=course.id, kind="mcq", prompt="What does every project have?",
                            options="An end date\nNo goal", answer="An end date", points=1)
        course.quizzes.append(Quiz(title="Check your understanding", pass_mark=70, questions=[question]))
        course.assignments.append(Assignment(title="Your one-page plan", instructions="Describe a project you know."))
    if not db.session.query(Project).filter_by(name="Demo: Staff handbook refresh").first():
        project = Project(name="Demo: Staff handbook refresh", status="active", manager=people["ops-admin"],
                          organisation=organisation, members=[people["ops-admin"], people["staff"]],
                          objectives="Update the handbook.", due_date=today() + timedelta(days=30))
        project.milestones.append(Milestone(title="First draft", due_date=today() + timedelta(days=14)))
        project.tasks = [Task(title="Collect current policies", assignee=people["staff"], status="doing",
                              due_date=today() + timedelta(days=2), priority="high"),
                         Task(title="Draft new sections", assignee=people["ops-admin"],
                              due_date=today() + timedelta(days=12))]
        db.session.add(project)
    if not db.session.query(Client).filter_by(email="contact@demo.local").first():
        client = Client(name="Demo Contact", email="contact@demo.local", organisation=organisation,
                        source="Referral", service_interest="HR consultation", stage="proposal",
                        manager=people["ops-admin"], follow_up=today())
        client.proposals.append(Proposal(title="Demo proposal", amount=Decimal("500000"), status="sent"))
        db.session.add(client)
    db.session.commit()
    sample_activity(people, organisation)
    lines = ["Demo records are ready."]
    if created:
        lines += [f"New demo accounts (password for all of them: {password})"] + [f"  {e}" for e in created]
    else:
        lines.append("Demo accounts already existed; their passwords were not changed.")
    return lines


def sample_activity(people, organisation):
    """Extra clearly labelled records so charts and the calendar have something to show."""
    now, day = utcnow(), today()
    if not db.session.query(Enquiry).filter(Enquiry.email.like("%@demo.local")).first():
        areas = ["Human Resource Management", "Project Management", "Training and Capacity Development"]
        # (days ago, status)
        history = [(1, "new"), (3, "new"), (6, "in_progress"), (12, "new"), (20, "in_progress"), (34, "closed"),
                   (41, "closed"), (47, "closed"), (66, "closed"), (72, "in_progress"), (80, "closed"),
                   (97, "closed"), (104, "closed"), (131, "closed"), (160, "closed")]
        for number, (ago, status) in enumerate(history, 1):
            db.session.add(Enquiry(name=f"Demo Visitor {number}", organisation="Demo Company Ltd",
                                   email=f"visitor{number}@demo.local", area=areas[number % 3 if number % 4 else 1],
                                   message="A demonstration enquiry.", status=status,
                                   email_status="not_configured", created_at=now - timedelta(days=ago)))
    extra = [("Demo: Performance review rollout", "active", 45, "founder",
              [("Agree review criteria", "founder", "done", -4), ("Brief line managers", "founder", "doing", 1),
               ("Run pilot reviews", "staff", "todo", 9), ("Collect feedback", "ops-admin", "todo", 16)]),
             ("Demo: Recruitment process audit", "at_risk", 8, "ops-admin",
              [("Interview hiring managers", "staff", "done", -10), ("Map current process", "staff", "done", -6),
               ("Write findings", "founder", "doing", 0), ("Present recommendations", "ops-admin", "todo", 6)]),
             ("Demo: Team training plan", "planning", 75, "staff",
              [("Skills gap survey", "founder", "todo", 3), ("Draft training calendar", "staff", "todo", 20)])]
    for name, status, due, lead, tasks in extra:
        if db.session.query(Project).filter_by(name=name).first():
            continue
        project = Project(name=name, status=status, manager=people[lead], organisation=organisation,
                          members=[people["founder"], people["ops-admin"], people["staff"]],
                          objectives="A demonstration project.", due_date=day + timedelta(days=due))
        project.tasks = [Task(title=title, assignee=people[who], status=state,
                              due_date=day + timedelta(days=offset)) for title, who, state, offset in tasks]
        db.session.add(project)
    prospects = [("Demo Prospect A", "new", 2, "Website"), ("Demo Prospect B", "contacted", 0, "Referral"),
                 ("Demo Prospect C", "qualified", 5, "Event"), ("Demo Client D", "won", None, "Referral"),
                 ("Demo Client E", "won", None, "Website"), ("Demo Prospect F", "lost", None, "Event")]
    for number, (name, stage, follow, source) in enumerate(prospects, 1):
        email = f"client{number}@demo.local"
        if not db.session.query(Client).filter_by(email=email).first():
            db.session.add(Client(name=name, email=email, stage=stage, source=source,
                                  manager=people["ops-admin"], service_interest="Project management",
                                  follow_up=None if follow is None else day + timedelta(days=follow)))
    db.session.commit()
    sample_bookings(people)


def sample_bookings(people):
    if db.session.query(Booking).filter(Booking.email.like("%@demo.local")).first():
        return
    services = db.session.query(Service).filter_by(active=True).order_by(Service.id).all()
    if not services:
        return
    today_local = utcnow().astimezone(rules.LOCAL)
    # Past meetings, for the history chart.
    for number, ago in enumerate((15, 38, 52, 70, 101, 128), 1):
        start = (today_local - timedelta(days=ago)).replace(hour=10, minute=0, second=0, microsecond=0)
        service = services[number % len(services)]
        db.session.add(Booking(reference=f"DEMO-P{number}", service=service, name=f"Demo Attendee {number}",
                               email=f"attendee{number}@demo.local", status="completed",
                               starts_at=start.astimezone(timezone.utc),
                               ends_at=(start + timedelta(minutes=service.minutes)).astimezone(timezone.utc),
                               email_status="not_configured", created_at=start - timedelta(days=4)))
    db.session.commit()
    # Upcoming meetings go through the normal booking rules, so no time is held twice.
    wanted, names = 5, iter(("Demo Booker Ngozi", "Demo Booker Kunle", "Demo Booker Zainab",
                             "Demo Booker Emeka", "Demo Booker Bola"))
    offset = 0
    while wanted and offset < 30:
        offset += 1
        date_ = today_local.date() + timedelta(days=offset)
        service = services[wanted % len(services)]
        free = rules.slots(service, date_)
        if not free:
            continue
        booking = Booking(name=next(names), email=f"booker{wanted}@demo.local",
                          status="confirmed" if wanted % 2 else "pending", email_status="not_configured")
        try:
            rules.reserve(booking, service, free[(wanted * 2) % len(free)])
        except rules.Unavailable:
            continue
        db.session.commit()
        wanted -= 1


def remove():
    """Delete everything demo-data created. Records you added yourself are left alone."""
    groups = [
        db.session.query(Booking).filter(Booking.email.like("%@demo.local")).all(),
        db.session.query(Enquiry).filter(Enquiry.email.like("%@demo.local")).all(),
        db.session.query(Client).filter(Client.email.like("%@demo.local")).all(),
        db.session.query(Project).filter(Project.name.like("Demo: %")).all(),
        db.session.query(Course).filter(Course.title.like("Demo: %")).all(),
        db.session.query(User).filter(User.email.like("%@demo.local")).all(),
    ]
    count = 0
    for rows in groups:
        for row in rows:
            if isinstance(row, Booking):
                rules.release(row)
            db.session.delete(row)
            count += 1
        db.session.flush()
    organisation = db.session.query(Organisation).filter_by(name="Demo Company Ltd").first()
    if organisation and not db.session.query(User).filter_by(organisation_id=organisation.id).first():
        db.session.delete(organisation)
        count += 1
    db.session.commit()
    return count
