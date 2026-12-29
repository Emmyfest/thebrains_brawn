"""Email through Brevo's HTTPS API."""
import json
import os
import urllib.error
import urllib.request

from flask import current_app

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def configured():
    return bool(os.getenv("BREVO_API_KEY"))


def send(to, subject, text, reply_to=None):
    """Return True if Brevo accepted the message. Failures are logged, never raised."""
    if not configured():
        return False
    contact = current_app.config["CONTACT_EMAIL"]
    payload = {"sender": {"name": "Brains & Brawn", "email": os.getenv("SENDER_EMAIL", contact)},
               "to": [{"email": to}], "subject": subject, "textContent": text}
    if reply_to:
        payload["replyTo"] = {"email": reply_to}
    req = urllib.request.Request(
        BREVO_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": os.environ["BREVO_API_KEY"].strip(), "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "brains-and-brawn-website"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            return True
    except urllib.error.HTTPError as err:
        current_app.logger.error("Brevo replied %s: %s", err.code, err.read().decode(errors="replace"))
    except OSError:
        current_app.logger.exception("Could not reach Brevo")
    return False
