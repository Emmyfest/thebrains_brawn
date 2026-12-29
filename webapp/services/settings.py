"""Editable system settings with safe defaults."""
from flask import current_app

from ..extensions import db
from ..models_modules import Setting

DEFAULTS = {
    "company_name": "The Brains & Brawn Consultancy Limited",
    "company_phone": "",
    "company_address": "",
    "whatsapp": "2349166475881",  # digits only; empty hides the button
    "require_mfa": "",
    # Months to keep each kind of record; 0 keeps it until management sets a period.
    "retention_enquiries": "24", "retention_candidates": "24", "retention_bookings": "0",
    "retention_prospects": "0", "retention_tickets": "0", "retention_requests": "0",
    "retention_feedback": "0", "retention_leavers": "0",  # empty = on in production, off locally
    "registration_open": "",  # empty = open locally, closed in production
    "booking_days": "0,1,2,3,4",  # Monday is 0
    "booking_start": "09:00",
    "booking_end": "17:00",
    "booking_break_start": "13:00",
    "booking_break_end": "14:00",
    "booking_buffer": "15",
    "booking_lead_hours": "24",
    "booking_cancel_hours": "24",
    "booking_max_daily": "4",
    "booking_window_days": "60",
    "booking_lock": "0",
    "assignment_pass_mark": "50",
}


def get(key):
    row = db.session.get(Setting, key)
    return row.value if row else DEFAULTS[key]


def number(key):
    try:
        return int(get(key))
    except ValueError:
        return int(DEFAULTS[key])


def put(key, value):
    row = db.session.get(Setting, key)
    if row:
        row.value = value
    else:
        db.session.add(Setting(key=key, value=value))


def registration_open():
    value = get("registration_open")
    return value == "1" if value else not current_app.config["PRODUCTION"]
