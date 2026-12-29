"""How long each kind of record is kept. Management sets the periods; 0 keeps records."""
from datetime import date, timedelta

from ..extensions import db
from ..models import Enquiry, aware, utcnow
from ..models_modules import Booking, Client, Record
from . import audit, settings

# key: (label, lowest period in months that may be set, what happens)
RULES = {
    "enquiries": ("Closed enquiries", 6, "Deleted"),
    "bookings": ("Past bookings", 6, "Name and contact details removed"),
    "prospects": ("Lost prospects", 6, "Deleted"),
    "candidates": ("Rejected job applications", 6, "Deleted"),
    "tickets": ("Resolved complaints and support", 12, "Deleted"),
    "requests": ("Finished data requests", 12, "Deleted"),
    "feedback": ("Feedback", 6, "Deleted"),
    "leavers": ("Records of people who have left", 36, "Deleted, counted from the leaving date"),
}
REGISTER_RULES = {"candidates": ("candidate", ("rejected",)), "tickets": ("ticket", ("resolved", "closed")),
                  "requests": ("dsr", ("completed", "refused")), "feedback": ("feedback", None)}


def months(key):
    return settings.number(f"retention_{key}")


def expired(key, period):
    limit = utcnow() - timedelta(days=round(period * 30.44))
    if key == "enquiries":
        return db.session.query(Enquiry).filter(Enquiry.status == "closed", Enquiry.created_at < limit).all()
    if key == "bookings":
        return db.session.query(Booking).filter(Booking.ends_at < limit, Booking.name != "Erased").all()
    if key == "prospects":
        return [c for c in db.session.query(Client).filter(Client.stage == "lost", Client.created_at < limit)
                if not c.interactions or max(aware(i.created_at) for i in c.interactions) < limit]
    if key == "leavers":
        rows = db.session.query(Record).filter_by(register="employee", status="left")
        # Without a leaving date the age is unknown, so the record is kept.
        return [r for r in rows if r.data.get("end_date") and date.fromisoformat(r.data["end_date"]) < limit.date()]
    register, statuses = REGISTER_RULES[key]
    query = db.session.query(Record).filter(Record.register == register, Record.updated_at < limit)
    return (query.filter(Record.status.in_(statuses)) if statuses else query).all()


def run(really=False):
    """Returns (label, months, count) for each rule. Changes data only when `really` is true."""
    report = []
    for key, (label, lowest, _) in RULES.items():
        period = months(key)
        rows = expired(key, max(period, lowest)) if period else []
        report.append((label, period, len(rows)))
        if really:
            for row in rows:
                if key == "bookings":
                    row.name, row.email, row.phone, row.message, row.internal_notes = "Erased", "", "", "", ""
                else:
                    db.session.delete(row)
    if really:
        audit.record("privacy.retention", "apply",
                     ", ".join(f"{label}: {count}" for label, _, count in report if count) or "Nothing expired")
        db.session.commit()
    return report
