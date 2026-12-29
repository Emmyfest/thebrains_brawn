from ..extensions import db
from ..models import Notification, User

CATEGORIES = {"bookings": "Bookings", "learning": "Academy", "projects": "Projects and tasks",
              "documents": "Documents", "crm": "Clients and follow-ups"}


def notify(user, title, body="", link="", category=""):
    if user is None or (category and category in user.muted.split(",")):
        return
    db.session.add(Notification(user_id=user.id, title=title[:200], body=body[:500], link=link))


def notify_permission(code, title, body="", link="", category=""):
    for user in db.session.query(User).filter_by(active=True):
        if user.can(code):
            notify(user, title, body, link, category)
