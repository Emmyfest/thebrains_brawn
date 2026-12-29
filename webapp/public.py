import os
import re
from datetime import datetime

from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .content import SERVICES
from .extensions import csrf, db, limiter
from .models import Enquiry
from .services import acknowledge
from .services import email as mail
from .services.notify import notify_permission

bp = Blueprint("public", __name__)


@bp.get("/")
def index():
    return render_template("index.html", services=SERVICES, email=current_app.config["CONTACT_EMAIL"],
                           mail_ready=mail.configured(), year=datetime.now().year)


@bp.post("/api/enquiry")
@csrf.exempt  # anonymous JSON-only form: a cross-site page cannot send JSON without CORS approval
@limiter.limit("5 per minute; 30 per hour")
def enquiry():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, message="Invalid request."), 400
    if data.get("website"):  # hidden field: only scripts fill it in, so nothing is saved
        return jsonify(ok=True, message="Thank you. Your enquiry has been received.")
    limits = {"name": 200, "organisation": 200, "email": 254, "phone": 50, "area": 200, "message": 3000}
    entry = {f: str(data.get(f, "")).replace("\x00", "").strip()[:n] for f, n in limits.items()}
    for f in list(limits)[:-1]:
        entry[f] = " ".join(entry[f].split())
    if not all(entry[f] for f in ("name", "email", "area", "message")):
        return jsonify(ok=False, message="Please complete your name, email, area of interest and description."), 400
    if not re.fullmatch(r"[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+", entry["email"]):
        return jsonify(ok=False, message="Please enter a valid email address."), 400

    try:
        record = Enquiry(**entry)
        db.session.add(record)
        notify_permission("enquiries.view", "New website enquiry",
                          f"{entry['name']}: {entry['area']}", "/app/enquiries")
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not save enquiry")
        return jsonify(ok=False, message="We could not receive your enquiry. Please email or call us."), 503

    if not mail.configured():
        record.email_status = "not_configured"
        db.session.commit()
        return jsonify(ok=True, message=f"Saved. Your reference is {acknowledge.reference(record)}. "
                       "Email is not set up yet, so please also contact us by email or phone.")
    sent = mail.send(os.getenv("ENQUIRY_TO", current_app.config["CONTACT_EMAIL"]),
                     f"Website enquiry: {entry['area']}",
                     "\n".join(f"{k}: {v}" for k, v in entry.items()), reply_to=entry["email"])
    record.email_status = "sent" if sent else "failed"
    db.session.commit()
    # The enquiry is saved, so an email failure must not ask the visitor to resend.
    acknowledge.send(record)
    return jsonify(ok=True, message=f"Thank you. Your enquiry has been received. "
                                    f"Your reference is {acknowledge.reference(record)}.")


@bp.get("/healthz")
@limiter.exempt
def healthz():
    try:
        db.session.execute(text("SELECT 1 FROM users LIMIT 1"))
    except SQLAlchemyError:
        current_app.logger.exception("Health check failed")
        return jsonify(status="unavailable"), 503
    return jsonify(status="ok")
