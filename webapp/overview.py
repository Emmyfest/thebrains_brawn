"""Data for the staff dashboard and the top-bar search.

Every figure comes from stored records, and each block is built only when the
signed-in person has permission to open the records behind it.
"""
import calendar
from datetime import datetime, timedelta

from flask import request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from .documents import departments
from .extensions import db
from .helpers import LOCAL, today
from .models import AuditLog, Enquiry, Notification, Organisation, User, aware, utcnow
from .models_modules import Booking, Client, Course, Document, Enrolment, Project, Task
from .models_modules import Record
from .projects import STATUSES as PROJECT_STATUSES
from .projects import visible as project_query
from .services import learning

LIVE_BOOKING = ("pending", "confirmed")
CLOSED_PROJECT = ("completed", "archived")


def month_starts(months=6):
    """The first day of each of the latest months, oldest first, in Lagos time."""
    now = utcnow().astimezone(LOCAL)
    year, month, starts = now.year, now.month, []
    for _ in range(months):
        starts.insert(0, now.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return starts


def per_month(column, starts):
    counts = {(s.year, s.month): 0 for s in starts}
    for (value,) in db.session.query(column).filter(column >= starts[0]):
        local = aware(value).astimezone(LOCAL)
        if (local.year, local.month) in counts:
            counts[(local.year, local.month)] += 1
    return list(counts.values())


def grouped(column):
    return db.session.query(column, func.count()).group_by(column).order_by(func.count().desc()).all()


def segments(title, pairs, link):
    """A proportional bar with a legend. Empty groups are left out."""
    items = [{"label": label, "value": value} for label, value in pairs if value]
    return {"title": title, "parts": items, "total": sum(i["value"] for i in items), "link": link} if items else None


def clock(value):
    return aware(value).astimezone(LOCAL).strftime("%H:%M")


def calendar_events(projects, first, last):
    """Dated items between two days, keyed by day."""
    events = {}

    def add(day, when, title, detail, link, tone):
        if first <= day <= last:
            events.setdefault(day, []).append(
                {"day": day, "time": when, "title": title, "detail": detail, "link": link, "tone": tone})

    if current_user.can("bookings.view"):
        start = datetime.combine(first, datetime.min.time(), LOCAL)
        end = datetime.combine(last + timedelta(days=1), datetime.min.time(), LOCAL)
        for b in db.session.query(Booking).filter(Booking.starts_at >= start.astimezone(utcnow().tzinfo),
                                                  Booking.starts_at < end.astimezone(utcnow().tzinfo),
                                                  Booking.status.in_(LIVE_BOOKING)):
            add(aware(b.starts_at).astimezone(LOCAL).date(), clock(b.starts_at), b.name, b.service.name,
                url_for("bookings.detail", booking_id=b.id), "teal")
    for p in projects:
        if p.status in CLOSED_PROJECT:
            continue
        for t in p.tasks:
            if t.due_date and t.status != "done":
                add(t.due_date, "Due", t.title, p.name, url_for("projects.task", task_id=t.id), "orange")
        for m in p.milestones:
            if m.due_date and not m.done:
                add(m.due_date, "Goal", m.title, p.name, url_for("projects.detail", project_id=p.id), "violet")
    if current_user.can("crm.view"):
        for c in db.session.query(Client).filter(Client.follow_up.between(first, last),
                                                 Client.stage.notin_(("won", "lost"))):
            add(c.follow_up, "Call", c.name, "Follow-up", url_for("crm.client", client_id=c.id), "blue")
    for rows in events.values():
        rows.sort(key=lambda e: e["time"])
    return events


def schedule(projects):
    day = today()
    try:
        chosen = datetime.strptime(request.args.get("day", ""), "%Y-%m-%d").date()
    except ValueError:
        chosen = day
    if not 2000 <= chosen.year <= 2100:
        chosen = day
    weeks = calendar.Calendar().monthdatescalendar(chosen.year, chosen.month)
    monday = chosen - timedelta(days=chosen.weekday())
    events = calendar_events(projects, min(weeks[0][0], day), max(weeks[-1][-1], day + timedelta(days=45)))
    coming = [e for d in sorted(events) if d > day for e in events[d]][:5]
    first = chosen.replace(day=1)
    return {"chosen": chosen, "today": day, "weeks": weeks, "events": events, "coming": coming,
            "week": [monday + timedelta(days=i) for i in range(7)],
            "previous": (first - timedelta(days=1)).replace(day=1),
            "following": (first + timedelta(days=32)).replace(day=1)}


def home_data():
    now, day = utcnow(), today()
    week_ago = now - timedelta(days=7)
    data = {"tiles": [], "glance": [], "charts": [], "areas": None, "pipeline": None, "summary": [],
            "recent_enquiries": [], "recent_activity": [], "projects": [], "team": [], "my_tasks": None}
    tiles, glance = data["tiles"], data["glance"]

    def tile(label, value, link, symbol, tone, note="", note_tone=""):
        tiles.append({"label": label, "value": value, "link": link, "icon": symbol, "tone": tone,
                      "note": note, "note_tone": note_tone})

    def pill(label, value, link, symbol, tone):
        glance.append({"label": label, "value": value, "link": link, "icon": symbol, "tone": tone})

    series, starts = [], month_starts()
    if current_user.can("enquiries.view"):
        by_status = dict(grouped(Enquiry.status))
        fresh = db.session.query(Enquiry).filter(Enquiry.created_at >= week_ago).count()
        waiting = by_status.get("new", 0)
        tile("Awaiting action", waiting, url_for("dashboard.enquiries", status="new"), "mail", "orange",
             f"{fresh} received this week" if fresh else "None received this week", "orange" if fresh else "")
        pill("Total enquiries", sum(by_status.values()), url_for("dashboard.enquiries"), "mail", "blue")
        pill("In progress", by_status.get("in_progress", 0),
             url_for("dashboard.enquiries", status="in_progress"), "pulse", "violet")
        if waiting:
            data["summary"].append(f"{waiting} enquir{'y' if waiting == 1 else 'ies'} awaiting action")
        if by_status:
            series.append({"label": "Enquiries", "values": per_month(Enquiry.created_at, starts)})
            data["areas"] = segments("Demand by service", grouped(Enquiry.area), url_for("dashboard.enquiries"))
        data["recent_enquiries"] = db.session.query(Enquiry).order_by(Enquiry.created_at.desc()).limit(5).all()

    if current_user.can("bookings.view"):
        live = db.session.query(Booking).filter(Booking.status.in_(LIVE_BOOKING))
        upcoming = live.filter(Booking.starts_at >= now).count()
        pending = db.session.query(Booking).filter_by(status="pending").count()
        tile("Upcoming appointments", upcoming, url_for("bookings.home"), "calendar", "teal",
             f"{pending} awaiting confirmation" if pending else "All confirmed", "orange" if pending else "teal")
        pill("Pending bookings", pending, url_for("bookings.home", status="pending"), "calendar", "orange")
        if upcoming:
            data["summary"].append(f"{upcoming} upcoming appointment{'' if upcoming == 1 else 's'}")
        if db.session.query(Booking.id).first():
            series.append({"label": "Booking requests", "values": per_month(Booking.created_at, starts)})

    if series:
        data["charts"] = [{"id": "monthly", "title": "Client demand", "type": "bar",
                           "labels": [s.strftime("%b") for s in starts], "datasets": series,
                           "total": sum(sum(s["values"]) for s in series)}]

    projects = project_query().order_by(Project.due_date, Project.id).all()
    if projects:
        live = [p for p in projects if p.status not in CLOSED_PROJECT]
        overdue = sum(bool(p.due_date and p.due_date < day) for p in live)
        tile("Open projects", len(live), url_for("projects.home"), "briefcase", "violet",
             f"{overdue} overdue" if overdue else "None overdue", "rose" if overdue else "teal")
        pill("Completed projects", sum(p.status == "completed" for p in projects),
             url_for("projects.home", status="completed"), "check", "teal")
        pill("Pending approvals", sum(p.closure_requested for p in projects), url_for("projects.home"),
             "shield", "rose")
        data["projects"] = live[:5]
        load = {}
        for p in live:
            for t in p.tasks:
                if t.assignee and t.status != "done":
                    row = load.setdefault(t.assignee_id, {"name": t.assignee.full_name, "open": 0, "late": 0})
                    row["open"] += 1
                    row["late"] += bool(t.due_date and t.due_date < day)
        data["team"] = sorted(load.values(), key=lambda r: (-r["open"], r["name"]))[:6]
        mine = [t for p in projects if p.status != "archived" for t in p.tasks
                if t.assignee_id == current_user.id]
        if mine:
            done = sum(t.status == "done" for t in mine)
            waiting = sorted(mine, key=lambda t: (t.status == "done", t.due_date is None, t.due_date or day, t.id))
            data["my_tasks"] = {"rows": waiting[:6], "done": done, "total": len(mine),
                                "percent": round(100 * done / len(mine))}

    if current_user.can("crm.view"):
        stages = dict(grouped(Client.stage))
        open_count = sum(v for k, v in stages.items() if k not in ("won", "lost"))
        due = db.session.query(Client).filter(Client.follow_up <= day, Client.stage.notin_(("won", "lost"))).count()
        tile("Open prospects", open_count, url_for("crm.home"), "target", "blue",
             f"{due} follow-up{'' if due == 1 else 's'} due" if due else "No follow-ups due",
             "orange" if due else "teal")
        from .crm import STAGES
        data["pipeline"] = segments("Client pipeline", [(label, stages.get(key, 0)) for key, label in STAGES.items()],
                                    url_for("crm.home"))
    elif projects:
        data["pipeline"] = segments("Projects by status",
                                    [(label, sum(p.status == key for p in projects))
                                     for key, label in PROJECT_STATUSES.items()], url_for("projects.home"))

    if data["my_tasks"]:
        open_mine = [t for p in projects if p.status != "archived" for t in p.tasks
                     if t.assignee_id == current_user.id and t.status != "done"]
        late = sum(bool(t.due_date and t.due_date < day) for t in open_mine)
        due_today = sum(t.due_date == day for t in open_mine)
        tile("My open tasks", len(open_mine), url_for("projects.home"), "check", "teal",
             f"{late} overdue" if late else f"{due_today} due today" if due_today else "Nothing overdue",
             "rose" if late else "orange" if due_today else "teal")
        if late or due_today:
            data["summary"].append(f"{late + due_today} task{'' if late + due_today == 1 else 's'} due")

    if current_user.can("courses.manage"):
        active = db.session.query(Enrolment).filter_by(status="active").count()
        tile("Active enrolments", active, url_for("academy.home"), "cap", "rose")
    if current_user.can("users.view"):
        pill("Active users", db.session.query(User).filter_by(active=True).count(), url_for("admin.users"),
             "team", "teal")

    # The four most useful figures become large cards; any others join the small pills.
    for extra in tiles[4:]:
        pill(extra["label"], extra["value"], extra["link"], extra["icon"], extra["tone"])
    del tiles[4:]

    data["schedule"] = schedule(projects)
    data["announcements"] = (db.session.query(Record).filter(
        Record.register == "announcement", Record.status == "current",
        or_(Record.due_date.is_(None), Record.due_date >= day)).order_by(Record.id.desc()).limit(3).all())
    if current_user.can("audit.view"):
        data["recent_activity"] = db.session.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(5).all()
    data["notifications"] = (db.session.query(Notification).filter_by(user_id=current_user.id)
                             .order_by(Notification.created_at.desc()).limit(4).all())
    if len(data["summary"]) > 2:
        data["summary"] = [", ".join(data["summary"][:-1]), data["summary"][-1]]
    hour = now.astimezone(LOCAL).hour
    data["greeting"] = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    data["date_label"] = day.strftime("%A, %d %B %Y")
    return data


def search(term, limit=8):
    """Matches among the records this person may open, grouped by type."""
    groups = []

    def like(*columns):
        return or_(*(c.icontains(term, autoescape=True) for c in columns))

    def add(title, symbol, rows):
        if rows:
            groups.append({"title": title, "icon": symbol, "rows": rows})

    if current_user.can("users.view"):
        add("People", "user", [(u.full_name, u.email, url_for("admin.edit_user", user_id=u.id))
                               for u in db.session.query(User).filter(like(User.full_name, User.email))
                               .order_by(User.full_name).limit(limit)])
    if current_user.can("crm.view"):
        rows = (db.session.query(Client).outerjoin(Organisation)
                .filter(like(Client.name, Client.email, Organisation.name)).order_by(Client.name).limit(limit))
        add("Clients and prospects", "target",
            [(c.name, c.organisation.name if c.organisation else c.email, url_for("crm.client", client_id=c.id))
             for c in rows])
    add("Projects", "briefcase", [(p.name, p.status.replace("_", " ").capitalize(),
                                   url_for("projects.detail", project_id=p.id))
                                  for p in project_query().filter(like(Project.name)).limit(limit)])
    visible_ids = project_query().with_entities(Project.id)
    add("Tasks", "check", [(t.title, t.project.name, url_for("projects.task", task_id=t.id))
                           for t in db.session.query(Task).filter(Task.project_id.in_(visible_ids), like(Task.title))
                           .limit(limit)])
    if current_user.can("bookings.view"):
        add("Bookings", "calendar",
            [(b.name, f"{b.reference} · {b.service.name}", url_for("bookings.detail", booking_id=b.id))
             for b in db.session.query(Booking).filter(like(Booking.name, Booking.email, Booking.reference))
             .order_by(Booking.starts_at.desc()).limit(limit)])
    if current_user.can("enquiries.view"):
        add("Enquiries", "mail", [(e.name, e.area, url_for("dashboard.enquiry", enquiry_id=e.id))
                                  for e in db.session.query(Enquiry)
                                  .filter(like(Enquiry.name, Enquiry.email, Enquiry.organisation))
                                  .order_by(Enquiry.created_at.desc()).limit(limit)])
    if current_user.can("courses.manage") or current_user.can("courses.teach"):
        add("Courses", "cap", [(c.title, c.status.capitalize(), url_for("academy.course", course_id=c.id))
                               for c in learning.new_course_query(current_user).filter(like(Course.title))
                               .limit(limit)])
    if current_user.can("documents.view") or current_user.can("documents.manage"):
        allowed = [d.id for d in departments()]
        add("Documents", "folder", [(d.title, d.department.name, url_for("documents.detail", document_id=d.id))
                                    for d in db.session.query(Document)
                                    .filter(Document.department_id.in_(allowed), like(Document.title))
                                    .limit(limit)])
    return groups
