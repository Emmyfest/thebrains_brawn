"""Availability rules and double-booking protection."""
import secrets
from datetime import date, datetime, time, timedelta, timezone

from flask import current_app
from itsdangerous import URLSafeSerializer
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..helpers import LOCAL
from ..models import aware, utcnow
from ..models_modules import BlockedDate, Booking, BookingEvent, BookingSlot, Setting
from . import email as mail
from . import settings

STATUSES = {"pending": "Pending", "confirmed": "Confirmed", "rejected": "Rejected",
            "cancelled": "Cancelled", "completed": "Completed", "no_show": "No-show"}
HOLDING = ("pending", "confirmed", "completed", "no_show")
MOVES = {"pending": ("confirmed", "rejected", "cancelled"), "confirmed": ("completed", "no_show", "cancelled")}
STEP = 5


class Unavailable(ValueError):
    pass


def clock(value, fallback):
    try:
        return time.fromisoformat(value)
    except ValueError:
        return time.fromisoformat(fallback)


def local(value):
    return aware(value).astimezone(LOCAL)


def cells(start, end):
    cursor = start.astimezone(timezone.utc)
    while cursor < end.astimezone(timezone.utc):
        yield cursor.strftime("%Y-%m-%dT%H:%M")
        cursor += timedelta(minutes=STEP)


def resources(service):
    return [c.id for c in service.consultants if c.active] or [0]


def taken(resource, start, end, ignore=None):
    query = db.session.query(BookingSlot).filter(BookingSlot.resource == resource,
                                                 BookingSlot.slot.in_(list(cells(start, end))))
    if ignore:
        query = query.filter(BookingSlot.booking_id != ignore)
    return query.first() is not None


def day_bounds(day):
    start = datetime.combine(day, time(), LOCAL).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def day_count(day, ignore=None):
    start, end = day_bounds(day)
    query = db.session.query(Booking).filter(Booking.starts_at >= start, Booking.starts_at < end,
                                             Booking.status.in_(HOLDING))
    if ignore:
        query = query.filter(Booking.id != ignore)
    return query.count()


def open_day(day):
    today = utcnow().astimezone(LOCAL).date()
    days = {int(d) for d in settings.get("booking_days").split(",") if d}
    return (today <= day <= today + timedelta(days=settings.number("booking_window_days"))
            and day.weekday() in days and not db.session.get(BlockedDate, day))


def slots(service, day, ignore=None, lead=True):
    """Free start times (Lagos) for a service on a date."""
    if not open_day(day) or day_count(day, ignore) >= settings.number("booking_max_daily"):
        return []
    at = lambda key, fallback: datetime.combine(day, clock(settings.get(key), fallback), LOCAL)
    start, end = at("booking_start", "09:00"), at("booking_end", "17:00")
    break_start, break_end = at("booking_break_start", "13:00"), at("booking_break_end", "14:00")
    length = timedelta(minutes=service.minutes)
    buffer = timedelta(minutes=settings.number("booking_buffer"))
    earliest = utcnow() + timedelta(hours=settings.number("booking_lead_hours") if lead else 0)
    free, cursor = [], start
    while cursor + length <= end:
        finish = cursor + length
        in_break = break_start < break_end and cursor < break_end and finish > break_start
        if cursor >= earliest and not in_break and any(
                not taken(r, cursor, finish + buffer, ignore) for r in resources(service)):
            free.append(cursor)
        cursor += timedelta(minutes=30)
    return free


def lock():
    """Serialise booking changes so the daily limit cannot be raced."""
    if not db.session.get(Setting, "booking_lock"):
        db.session.add(Setting(key="booking_lock", value="0"))
        db.session.commit()
    db.session.query(Setting).filter_by(key="booking_lock").update({"value": Setting.value})


def release(booking):
    db.session.query(BookingSlot).filter_by(booking_id=booking.id).delete()


def hold(booking, resource):
    end = aware(booking.ends_at) + timedelta(minutes=settings.number("booking_buffer"))
    for cell in cells(aware(booking.starts_at), end):
        db.session.add(BookingSlot(resource=resource, slot=cell, booking_id=booking.id))
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise Unavailable("That time has just been taken. Please choose another.")


def reserve(booking, service, start, consultant=None, lead=True):
    """Place a new or moved booking at `start`. Raises Unavailable. The caller commits."""
    lock()
    ignore = booking.id
    if start not in slots(service, start.date(), ignore, lead):
        db.session.rollback()
        raise Unavailable("That time is not available. Please choose another.")
    finish = start + timedelta(minutes=service.minutes)
    buffered = finish + timedelta(minutes=settings.number("booking_buffer"))
    options = [consultant] if consultant is not None else resources(service)
    resource = next((r for r in options if not taken(r, start, buffered, ignore)), None)
    if resource is None:
        db.session.rollback()
        raise Unavailable("That person already has an appointment at that time.")
    if booking.id:
        release(booking)
    booking.starts_at = start.astimezone(timezone.utc)
    booking.ends_at = finish.astimezone(timezone.utc)
    booking.consultant_id = resource or None
    if not booking.id:
        booking.reference = f"BK-{secrets.token_hex(4).upper()}"
        booking.service = service
        db.session.add(booking)
        db.session.flush()
    hold(booking, resource)


def log(booking, text, actor=None):
    booking.events.append(BookingEvent(text=text[:500], actor_id=actor.id if actor else None))


def token(booking):
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="booking").dumps(booking.reference)


def send_email(booking, kind):
    """Email the client. A failure never affects the booking itself."""
    headings = {"received": "We received your booking request", "confirmed": "Your appointment is confirmed",
                "rescheduled": "Your appointment has a new time", "cancelled": "Your appointment was cancelled",
                "rejected": "We could not accept your booking", "reminder": "Reminder: your appointment"}
    # Built from the route map so it also works from the daily reminder command, outside a web request.
    path = current_app.url_map.bind("localhost").build(
        "booking.manage", {"reference": booking.reference, "token": token(booking)})
    link = current_app.config["BASE_URL"] + path
    text = (f"Hello {booking.name},\n\n{headings[kind]}.\n\nReference: {booking.reference}\n"
            f"Service: {booking.service.name}\nWhen: {local(booking.starts_at):%A %d %B %Y, %H:%M} (Lagos time)\n\n"
            f"View or cancel: {link}\n\nThe Brains & Brawn Consultancy Limited")
    if not mail.configured():
        booking.email_status = "not_configured"
        if not current_app.config["PRODUCTION"]:
            current_app.logger.warning("Email not set up. '%s' message for %s:\n%s", kind, booking.email, text)
    else:
        booking.email_status = "sent" if mail.send(booking.email, headings[kind], text) else "failed"


def parse_day(value):
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None
