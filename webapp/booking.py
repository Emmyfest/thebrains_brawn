"""Public booking pages and the booking administration screens."""
import calendar
import hmac
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from . import forms
from .extensions import db, limiter
from .helpers import LOCAL
from .models import User, utcnow
from .models_modules import BlockedDate, Booking, Client, Service
from .permissions import require
from .services import audit, settings
from .services import booking as rules
from .services.notify import notify, notify_permission

bp = Blueprint("booking", __name__)
admin = Blueprint("bookings", __name__, url_prefix="/app/bookings")


def picked_time():
    try:
        return datetime.fromisoformat(request.form.get("start", "")).replace(tzinfo=LOCAL)
    except ValueError:
        return None


@bp.get("/book")
def book():
    services = db.session.query(Service).filter_by(active=True).order_by(Service.id).all()
    return render_template("site/book.html", services=services)


@bp.route("/book/<int:service_id>", methods=["GET", "POST"])
@limiter.limit("8 per minute; 40 per hour", methods=["POST"])
def book_service(service_id):
    service = forms.get_or_404(Service, service_id)
    if not service.active:
        abort(404)
    day = rules.parse_day(request.values.get("date"))
    if request.method == "POST":
        start = picked_time()
        entry = dict(name=forms.line("name"), email=forms.line("email", 254).lower(),
                     phone=forms.line("phone", 50), message=forms.block("message", 2000))
        if request.form.get("website"):  # honeypot field people never see
            abort(400)
        if not (start and entry["name"] and entry["message"] and forms.EMAIL.fullmatch(entry["email"])):
            flash("Choose a time and complete your name, email and reason.", "error")
        else:
            row = Booking(**entry)
            try:
                rules.reserve(row, service, start)
            except rules.Unavailable as error:
                flash(str(error), "error")
            else:
                rules.log(row, "Booking requested")
                notify_permission("bookings.view", "New booking",
                                  f"{row.name}: {service.name}, {start:%d %b %H:%M}",
                                  f"/app/bookings/{row.id}", "bookings")
                db.session.commit()
                rules.send_email(row, "received")
                db.session.commit()
                return redirect(url_for(".manage", reference=row.reference, token=rules.token(row), new=1))
    service = forms.get_or_404(Service, service_id)
    today = utcnow().astimezone(LOCAL).date()
    return render_template("site/book_service.html", service=service, day=day, today=today,
                           latest=today + timedelta(days=settings.number("booking_window_days")),
                           slots=rules.slots(service, day) if day else [])


@bp.route("/booking/<reference>/<token>", methods=["GET", "POST"])
@limiter.limit("30 per minute")
def manage(reference, token):
    row = db.session.query(Booking).filter_by(reference=reference).first_or_404()
    if not hmac.compare_digest(token, rules.token(row)):
        abort(404)
    hours = settings.number("booking_cancel_hours")
    can_cancel = row.status in ("pending", "confirmed") and \
        rules.local(row.starts_at) - utcnow() >= timedelta(hours=hours)
    if request.method == "POST":
        if not can_cancel:
            abort(403)
        row.status = "cancelled"
        rules.release(row)
        rules.log(row, "Cancelled by the client")
        notify_permission("bookings.view", "Booking cancelled", f"{row.name}: {row.reference}",
                          f"/app/bookings/{row.id}", "bookings")
        rules.send_email(row, "cancelled")
        db.session.commit()
        flash("Your booking was cancelled.", "success")
        return redirect(request.path)
    return render_template("site/booking.html", row=row, can_cancel=can_cancel, hours=hours,
                           statuses=rules.STATUSES)


# ---------- Administration ----------
def filtered():
    query = db.session.query(Booking)
    term = request.args.get("q", "").strip()[:100]
    if term:
        query = query.filter(or_(*(c.icontains(term, autoescape=True)
                                   for c in (Booking.reference, Booking.name, Booking.email))))
    status = request.args.get("status")
    if status in rules.STATUSES:
        query = query.filter_by(status=status)
    service = request.args.get("service", type=int)
    if service:
        query = query.filter_by(service_id=service)
    start, end = rules.parse_day(request.args.get("from")), rules.parse_day(request.args.get("to"))
    if start:
        query = query.filter(Booking.starts_at >= rules.day_bounds(start)[0])
    if end:
        query = query.filter(Booking.starts_at < rules.day_bounds(end)[1])
    return query


def month_grid():
    now = utcnow().astimezone(LOCAL)
    try:
        first = datetime.strptime(request.args.get("month", ""), "%Y-%m").date()
    except ValueError:
        first = now.date().replace(day=1)
    weeks = calendar.Calendar().monthdatescalendar(first.year, first.month)
    rows = (db.session.query(Booking)
            .filter(Booking.starts_at >= rules.day_bounds(weeks[0][0])[0],
                    Booking.starts_at < rules.day_bounds(weeks[-1][-1])[1],
                    Booking.status.in_(rules.HOLDING)).order_by(Booking.starts_at).all())
    events = {}
    for row in rows:
        events.setdefault(rules.local(row.starts_at).date(), []).append(row)
    previous = (first - timedelta(days=1)).strftime("%Y-%m")
    following = (first + timedelta(days=32)).strftime("%Y-%m")
    return dict(first=first, weeks=weeks, events=events, previous=previous, following=following)


@admin.get("/")
@require("bookings.view")
def home():
    everything = db.session.query(Booking)
    by_status = dict(db.session.query(Booking.status, func.count()).group_by(Booking.status).all())
    today = utcnow().astimezone(LOCAL).date()
    start, end = rules.day_bounds(today)
    live = Booking.status.in_(("pending", "confirmed"))
    kpis = [("Total bookings", everything.count(), url_for(".home")),
            ("Today", everything.filter(Booking.starts_at >= start, Booking.starts_at < end, live).count(),
             url_for(".home", **{"from": today, "to": today})),
            ("Upcoming", everything.filter(Booking.starts_at >= utcnow(), live).count(),
             url_for(".home", **{"from": today}))]
    kpis += [(label, by_status.get(key, 0), url_for(".home", status=key))
             for key, label in rules.STATUSES.items()]
    kpis.append(("Rescheduled", everything.filter_by(rescheduled=True).count(), url_for(".home")))
    charts = []
    if by_status:
        months = {}
        for (when,) in db.session.query(Booking.created_at).order_by(Booking.created_at):
            months.setdefault(rules.local(when).strftime("%b %Y"), []).append(1)
        labels = list(months)[-6:]
        charts = [{"id": "trend", "title": "Booking requests per month", "type": "bar", "label": "Bookings",
                   "labels": labels, "values": [len(months[m]) for m in labels]},
                  {"id": "status", "title": "Status", "type": "doughnut", "label": "Bookings",
                   "labels": [rules.STATUSES[s] for s in by_status], "values": list(by_status.values())}]
    view = request.args.get("view")
    data = dict(kpis=kpis, charts=charts, statuses=rules.STATUSES, view=view,
                services=db.session.query(Service).order_by(Service.name).all())
    if view == "calendar":
        data.update(month_grid())
    else:
        rows, page, pages, total = forms.page_of(filtered().order_by(Booking.starts_at.desc()))
        data.update(rows=rows, page=page, pages=pages, total=total)
    return render_template("app/bookings/home.html", **data)


def manager():
    if not current_user.can("bookings.manage"):
        abort(403)


@admin.route("/<int:booking_id>", methods=["GET", "POST"])
@require("bookings.view")
def detail(booking_id):
    row = forms.get_or_404(Booking, booking_id)
    staff = [u for u in db.session.query(User).filter_by(active=True).order_by(User.full_name)
             if u.can("dashboard.view")]
    if request.method == "POST":
        manager()
        action = request.form.get("action")
        me = current_user._get_current_object()
        if action in rules.MOVES.get(row.status, ()):
            row.status = action
            if action in ("rejected", "cancelled"):
                rules.release(row)
            rules.log(row, f"Marked {action}", me)
            audit.record(f"booking.{action}", row.reference)
            if action not in ("completed", "no_show"):
                rules.send_email(row, action)
        elif action == "note":
            row.internal_notes = forms.block("internal_notes", 3000)
        elif action == "assign" and row.status in ("pending", "confirmed"):
            person = next((u for u in staff if u.id == request.form.get("consultant_id", type=int)), None)
            resource = person.id if person else 0
            if rules.taken(resource, rules.aware(row.starts_at), rules.aware(row.ends_at), row.id):
                flash("That person already has an appointment at that time.", "error")
                return redirect(url_for(".detail", booking_id=row.id))
            rules.release(row)
            row.consultant_id = person.id if person else None
            try:
                rules.hold(row, resource)
            except rules.Unavailable as error:
                flash(str(error), "error")
                return redirect(url_for(".detail", booking_id=booking_id))
            rules.log(row, f"Assigned to {person.full_name if person else 'nobody'}", me)
            if person:
                notify(person, "Appointment assigned to you", f"{row.name}, {rules.local(row.starts_at):%d %b %H:%M}",
                       f"/app/bookings/{row.id}", "bookings")
        elif action == "reschedule" and row.status in ("pending", "confirmed"):
            start = picked_time()
            old = rules.local(row.starts_at)
            try:
                if not start:
                    raise rules.Unavailable("Choose a new time.")
                rules.reserve(row, row.service, start, row.consultant_id, lead=False)
            except rules.Unavailable as error:
                flash(str(error), "error")
                return redirect(url_for(".detail", booking_id=booking_id))
            row.rescheduled = True
            rules.log(row, f"Moved from {old:%d %b %H:%M} to {start:%d %b %H:%M}", me)
            audit.record("booking.rescheduled", row.reference)
            rules.send_email(row, "rescheduled")
        else:
            abort(400)
        db.session.commit()
        flash("Booking updated.", "success")
        return redirect(url_for(".detail", booking_id=row.id))
    day = rules.parse_day(request.args.get("date"))
    return render_template("app/bookings/detail.html", row=row, staff=staff, moves=rules.MOVES.get(row.status, ()),
                           statuses=rules.STATUSES, day=day,
                           slots=rules.slots(row.service, day, row.id, lead=False) if day else [],
                           client=db.session.query(Client).filter(func.lower(Client.email) == row.email).first())


SETTING_FIELDS = ("booking_start", "booking_end", "booking_break_start", "booking_break_end",
                  "booking_buffer", "booking_lead_hours", "booking_cancel_hours", "booking_max_daily",
                  "booking_window_days")


@admin.post("/<int:booking_id>/delete")
@require("bookings.manage")
def delete(booking_id):
    row = forms.get_or_404(Booking, booking_id)
    audit.record("booking.deleted", row.reference)
    rules.release(row)
    db.session.delete(row)
    db.session.commit()
    flash("Booking deleted.", "success")
    return redirect(url_for(".home"))


@admin.route("/setup", methods=["GET", "POST"])
@require("bookings.manage")
def setup():
    staff = [u for u in db.session.query(User).filter_by(active=True).order_by(User.full_name)
             if u.can("dashboard.view")]
    if request.method == "POST":
        action = request.form.get("action")
        if action == "hours":
            values = {k: forms.line(k, 10) for k in SETTING_FIELDS}
            times_ok = all(rules.clock(values[k], "00:00").strftime("%H:%M") == values[k]
                           for k in SETTING_FIELDS[:4])
            if not times_ok or not all(values[k].isdigit() for k in SETTING_FIELDS[4:]) \
                    or values["booking_start"] >= values["booking_end"] or int(values["booking_buffer"]) % 5:
                flash("Check the values: opening must be before closing and the gap a multiple of 5.", "error")
                return redirect(url_for(".setup"))
            for key, value in values.items():
                settings.put(key, value)
            settings.put("booking_days", ",".join(d for d in request.form.getlist("days") if d in "0123456"))
        elif action == "service":
            ident = request.form.get("id", type=int)
            row = forms.get_or_404(Service, ident) if ident else Service()
            name = forms.line("name", 160)
            clash = db.session.query(Service).filter(func.lower(Service.name) == name.lower(),
                                                     Service.id != (ident or 0)).first()
            if not name or clash:
                flash("Give the service a unique name.", "error")
                return redirect(url_for(".setup"))
            row.name, row.description = name, forms.line("description", 500)
            row.minutes = max(forms.integer("minutes", 60, 15, 480) // 5 * 5, 15)
            row.active = request.form.get("active") == "1"
            ids = set(request.form.getlist("consultants"))
            row.consultants = [u for u in staff if str(u.id) in ids]
            db.session.add(row)
        elif action == "block":
            day = forms.day("day")
            if day and not db.session.get(BlockedDate, day):
                db.session.add(BlockedDate(day=day, reason=forms.line("reason", 160)))
                if rules.day_count(day):
                    flash(f"{rules.day_count(day)} booking(s) already exist on {day:%d %b}. "
                          "Blocking does not cancel them: reschedule or contact those clients.", "warn")
        elif action == "unblock":
            row = db.session.get(BlockedDate, forms.day("day"))
            if row:
                db.session.delete(row)
        audit.record("booking.settings", action or "")
        db.session.commit()
        flash("Saved.", "success")
        return redirect(url_for(".setup"))
    return render_template("app/bookings/setup.html", staff=staff, get=settings.get,
                           days=set(settings.get("booking_days").split(",")),
                           services=db.session.query(Service).order_by(Service.id).all(),
                           blocked=db.session.query(BlockedDate).order_by(BlockedDate.day).all())
