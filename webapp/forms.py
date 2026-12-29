"""Small helpers for reading posted forms."""
import re
from datetime import date

from flask import abort, flash, request

from .extensions import db

EMAIL = re.compile(r"[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+")


def line(name, limit=200):
    return " ".join(request.form.get(name, "").split())[:limit]


def block(name, limit=20000):
    return request.form.get(name, "").replace("\x00", "").replace("\r\n", "\n").strip()[:limit]


def integer(name, default=0, low=0, high=100000):
    value = request.form.get(name, type=int)
    return default if value is None else min(max(value, low), high)


def day(name):
    try:
        return date.fromisoformat(request.form.get(name, ""))
    except ValueError:
        return None


def choice(name, options, default=None):
    value = request.form.get(name, "")
    if value in options:
        return value
    if default is None:
        abort(400)
    return default


def get_or_404(model, ident):
    return (db.session.get(model, ident) if ident is not None else None) or abort(404)


def required(*values, message="Please complete the required fields."):
    if all(values):
        return True
    flash(message, "error")
    return False


def page_of(query, per_page=15):
    total = query.count()
    pages = max((total + per_page - 1) // per_page, 1)
    number = min(max(request.args.get("page", 1, type=int), 1), pages)
    return query.offset((number - 1) * per_page).limit(per_page).all(), number, pages, total
