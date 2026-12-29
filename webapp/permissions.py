from functools import wraps

from flask import abort
from flask_login import current_user, login_required

from .extensions import db
from .models import Permission, Role

PERMISSIONS = {
    "dashboard.view": "Open the internal dashboard",
    "enquiries.view": "View and export website enquiries",
    "enquiries.manage": "Change the status of enquiries",
    "users.view": "View user accounts",
    "users.manage": "Invite, edit and deactivate users",
    "roles.manage": "Change what each role can do",
    "audit.view": "View the audit log",
    "system.view": "View system health",
    "courses.manage": "Create, edit and publish every course",
    "courses.teach": "Manage and grade courses they are assigned to",
    "corporate.view": "See the training progress of their own organisation",
    "bookings.view": "View bookings and the calendar",
    "bookings.manage": "Confirm, reschedule, cancel and configure bookings",
    "projects.view_all": "View every project",
    "projects.manage": "Create and manage projects",
    "documents.view": "Use the document centre (for departments shared with their role)",
    "documents.manage": "Manage all departments and documents",
    "crm.view": "View prospects and clients",
    "crm.manage": "Add and update prospects and clients",
    "reports.view": "View and export reports",
    "settings.manage": "Change system settings",
    "hr.view": "View personnel records, recruitment and appraisals",
    "hr.manage": "Add and change personnel records, recruitment and appraisals",
    "compliance.view": "View data-protection registers, requests and incidents",
    "compliance.manage": "Manage data-protection registers, requests and incidents",
    "service.manage": "Handle complaints, support requests and client feedback",
    "finance.manage": "Raise invoices and record payments",
    "governance.manage": "Manage decisions, targets, approvals, announcements and ownership",
    "content.manage": "Write insights and case studies",
    "content.approve": "Publish insights and case studies",
}

# Starting profiles. The Founder can change them on the Roles page.
ROLES = [
    ("founder", "Founder", True, []),
    ("ops-innovation", "Operations Manager (Innovation and Research)", False,
     ["dashboard.view", "enquiries.view", "enquiries.manage", "users.view", "audit.view", "system.view",
      "courses.manage", "bookings.view", "bookings.manage", "projects.view_all", "projects.manage",
      "documents.view", "crm.view", "crm.manage", "reports.view", "hr.view", "compliance.view",
      "service.manage", "governance.manage", "content.manage"]),
    ("ops-admin", "Operations Manager (Administration, Brand and Social Media)", False,
     ["dashboard.view", "enquiries.view", "enquiries.manage", "bookings.view", "bookings.manage",
      "documents.view", "crm.view", "hr.view", "hr.manage", "service.manage", "finance.manage",
      "content.manage"]),
    ("staff", "Staff", False, ["dashboard.view", "documents.view"]),
    ("instructor", "Instructor", False, ["courses.teach"]),
    ("learner", "Learner", False, []),
    ("client", "Client", False, []),
    ("prospective-client", "Prospective client", False, []),
    ("corporate-rep", "Corporate training representative", False, ["corporate.view"]),
]


def seed():
    """Add missing permissions and roles. Keeps what the Founder has configured:
    existing roles only receive the defaults for permissions that are brand new."""
    new = set()
    for code, label in PERMISSIONS.items():
        if not db.session.get(Permission, code):
            db.session.add(Permission(code=code, label=label))
            new.add(code)
    db.session.flush()
    for slug, name, superuser, codes in ROLES:
        role = db.session.query(Role).filter_by(slug=slug).first()
        if not role:
            role = Role(slug=slug, name=name, is_superuser=superuser)
            role.permissions = [db.session.get(Permission, c) for c in codes]
            db.session.add(role)
        else:
            role.permissions += [db.session.get(Permission, c) for c in codes
                                 if c in new and c not in role.codes]
    db.session.commit()


def require(code):
    def wrap(view):
        @wraps(view)
        @login_required
        def inner(*args, **kwargs):
            if not current_user.can(code):
                abort(403)
            return view(*args, **kwargs)
        return inner
    return wrap


def can_grant(actor, role):
    """Nobody may hand out more access than they have."""
    if actor.is_founder:
        return True
    return not role.is_superuser and role.codes <= actor.permission_codes


def can_edit_user(actor, user):
    if actor.is_founder:
        return True
    return not user.is_founder and user.permission_codes <= actor.permission_codes
