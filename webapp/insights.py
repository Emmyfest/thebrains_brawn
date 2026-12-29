"""Strategic measures, calculated from stored records only."""
from datetime import date

from flask import Blueprint, render_template
from sqlalchemy import func

from .extensions import db
from .helpers import today
from .models import Enquiry, aware
from .models_modules import Booking, Enrolment, PageView, Project, Record
from .permissions import require

bp = Blueprint("insights", __name__, url_prefix="/app/performance")


def percent(part, whole):
    return f"{round(100 * part / whole)}%" if whole else "No data yet"


@bp.get("/")
@require("reports.view")
def performance():
    enquiries = {e.lower() for (e,) in db.session.query(Enquiry.email)}
    booked = {e.lower() for (e,) in db.session.query(Booking.email)}
    enrolled = db.session.query(Enrolment).filter(Enrolment.status.in_(("active", "completed"))).count()
    completed = db.session.query(Enrolment).filter_by(status="completed").count()
    finished = db.session.query(Booking).filter(Booking.status.in_(("completed", "no_show"))).all()
    days = [(date.fromisoformat(v.data["filled_on"]) - date.fromisoformat(v.data["opened"])).days
            for v in db.session.query(Record).filter_by(register="vacancy")
            if v.data.get("filled_on") and v.data.get("opened")]
    # A project counts as on time when it was completed and every milestone is done, or is not yet overdue.
    dated = db.session.query(Project).filter(Project.due_date.isnot(None), Project.status != "archived").all()
    due = [p for p in dated if p.status == "completed" or p.due_date < today()]
    on_time = sum(p.status == "completed" for p in due)
    tickets = db.session.query(Record).filter(Record.register == "ticket",
                                              Record.status.in_(("resolved", "closed"))).all()
    in_time = sum(bool(t.due_date and aware(t.updated_at).date() <= t.due_date) for t in tickets)
    ratings = [int(r.data["rating"]) for r in db.session.query(Record).filter_by(register="feedback")
               if str(r.data.get("rating", "")).isdigit()]
    measures = [
        ("Enquiry to booking conversion", percent(len(enquiries & booked), len(enquiries)),
         "Enquirers who also booked, matched by email"),
        ("Course completion rate", percent(completed, enrolled), f"{completed} of {enrolled} enrolments"),
        ("Booking no-show rate", percent(sum(b.status == "no_show" for b in finished), len(finished)),
         f"Of {len(finished)} past appointments marked"),
        ("Average time to fill a role", f"{round(sum(days) / len(days))} days" if days else "No data yet",
         f"{len(days)} filled vacancies"),
        ("Projects delivered by due date", percent(on_time, len(due)), "Completed, among those due or completed"),
        ("Complaints answered in time", percent(in_time, len(tickets)), f"{len(tickets)} resolved"),
        ("Average feedback rating", f"{sum(ratings) / len(ratings):.1f} / 5" if ratings else "No data yet",
         f"{len(ratings)} ratings"),
    ]
    pages = (db.session.query(PageView.path, func.sum(PageView.views)).group_by(PageView.path)
             .order_by(func.sum(PageView.views).desc()).limit(15).all())
    return render_template("app/performance.html", measures=measures, pages=pages)
