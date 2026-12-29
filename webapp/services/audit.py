from flask import has_request_context, request
from flask_login import current_user

from ..extensions import db
from ..models import AuditLog


def record(action, target="", details="", actor=None):
    """Add an audit entry to the current transaction (the caller commits)."""
    ip = ""
    if has_request_context():
        ip = request.remote_addr or ""
        if actor is None and current_user.is_authenticated:
            actor = current_user
    db.session.add(AuditLog(actor_id=actor.id if actor else None, action=action,
                            target=target[:254], details=details, ip=ip))
