from datetime import timedelta

from ..extensions import db
from ..helpers import today
from ..models import utcnow
from ..models_modules import Booking, Client, Record, Task
from . import booking as rules
from .notify import notify


def send_reminders():
    """Each item is reminded once. Run daily (Task Scheduler or a Render cron job)."""
    day = today()
    start, end = rules.day_bounds(day + timedelta(days=1))
    bookings = db.session.query(Booking).filter(Booking.status == "confirmed", Booking.reminded_at.is_(None),
                                                Booking.starts_at >= start, Booking.starts_at < end).all()
    for row in bookings:
        rules.send_email(row, "reminder")
        notify(row.consultant, "Appointment tomorrow", f"{row.name}, {rules.local(row.starts_at):%H:%M}",
               f"/app/bookings/{row.id}", "bookings")
        row.reminded_at = utcnow()
    tasks = db.session.query(Task).filter(Task.status != "done", Task.reminded.is_(False),
                                          Task.due_date.isnot(None), Task.due_date <= day + timedelta(days=2)).all()
    for task in tasks:
        notify(task.assignee, "Deadline approaching", f"{task.title}: {task.due_date:%d %b}",
               f"/app/projects/tasks/{task.id}", "projects")
        task.reminded = True
    clients = db.session.query(Client).filter(Client.follow_up == day, Client.stage.notin_(("won", "lost"))).all()
    for row in clients:
        notify(row.manager, "Follow-up due today", row.name, f"/app/crm/{row.id}", "crm")
    due = 0
    records = db.session.query(Record).filter(
        Record.due_date.isnot(None), Record.due_date <= day + timedelta(days=2), Record.owner_id.isnot(None),
        Record.status.notin_(("closed", "resolved", "completed", "met", "paid", "done", "void", "filled",
                              "approved", "rejected", "archived", "not_applicable", "refused", "published")))
    for row in records:
        # "Reminded" is stored with the due date, so moving the date reminds again.
        if row.data.get("reminded") != row.due_date.isoformat():
            notify(row.owner, "Deadline approaching", f"{row.title}: {row.due_date:%d %b}",
                   f"/app/m/{row.register}/{row.id}", "projects")
            row.data = {**row.data, "reminded": row.due_date.isoformat()}
            due += 1
    db.session.commit()
    return len(bookings), len(tasks), len(clients), due
