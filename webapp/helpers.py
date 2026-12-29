"""Template helpers used by the signed-in pages."""
from zoneinfo import ZoneInfo

from flask_login import current_user

from .extensions import db
from .models import Notification, aware, utcnow

LOCAL = ZoneInfo("Africa/Lagos")


def today():
    return utcnow().astimezone(LOCAL).date()


def register(app):
    @app.template_filter("when")
    def when(value, fmt="%d %b %Y, %H:%M"):
        return aware(value).astimezone(LOCAL).strftime(fmt) if value else "Never"

    @app.template_global()
    def unread_count():
        return db.session.query(Notification).filter_by(user_id=current_user.id, read_at=None).count()

    @app.context_processor
    def site_settings():
        from .services import settings
        return {"whatsapp": settings.get("whatsapp")}
