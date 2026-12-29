from datetime import datetime, timezone

from flask_login import UserMixin

from .extensions import db, login_manager


def utcnow():
    return datetime.now(timezone.utc)


def aware(value):
    """SQLite drops time zones; all stored times are UTC."""
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def timestamp(**kwargs):
    return db.Column(db.DateTime(timezone=True), **kwargs)


user_roles = db.Table(
    "user_roles",
    db.Column("user_id", db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    db.Column("role_id", db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True))

role_permissions = db.Table(
    "role_permissions",
    db.Column("role_id", db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    db.Column("permission_code", db.ForeignKey("permissions.code", ondelete="CASCADE"), primary_key=True))


class Permission(db.Model):
    __tablename__ = "permissions"
    code = db.Column(db.String(60), primary_key=True)
    label = db.Column(db.String(160), nullable=False)


class Role(db.Model):
    __tablename__ = "roles"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(60), unique=True, nullable=False)
    name = db.Column(db.String(160), nullable=False)
    is_superuser = db.Column(db.Boolean, nullable=False, default=False)
    permissions = db.relationship(Permission, secondary=role_permissions, lazy="selectin")

    @property
    def codes(self):
        return {p.code for p in self.permissions}


class Organisation(db.Model):
    __tablename__ = "organisations"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), unique=True, nullable=False)
    industry = db.Column(db.String(120), nullable=False, default="")
    website = db.Column(db.String(200), nullable=False, default="")
    address = db.Column(db.String(300), nullable=False, default="")
    created_at = timestamp(nullable=False, default=utcnow)


class UserPhoto(db.Model):
    """Profile picture. Kept in the database because the host's disk is not permanent."""
    __tablename__ = "user_photos"
    user_id = db.Column(db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # Loaded only when the picture itself is asked for.
    data = db.deferred(db.Column(db.LargeBinary, nullable=False))
    updated_at = timestamp(nullable=False, default=utcnow)


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(254), unique=True, nullable=False)
    full_name = db.Column(db.String(160), nullable=False)
    phone = db.Column(db.String(50), nullable=False, default="")
    password_hash = db.Column(db.String(255))
    active = db.Column(db.Boolean, nullable=False, default=True)
    session_version = db.Column(db.Integer, nullable=False, default=1)
    failed_logins = db.Column(db.Integer, nullable=False, default=0)
    locked_until = timestamp()
    email_verified_at = timestamp()
    last_login_at = timestamp()
    created_at = timestamp(nullable=False, default=utcnow)
    organisation_id = db.Column(db.ForeignKey("organisations.id", ondelete="SET NULL"), index=True)
    # Notification categories the person switched off, comma separated.
    muted = db.Column(db.String(200), nullable=False, default="", server_default="")
    # Two-step sign-in. Recovery codes are stored hashed, comma separated.
    totp_secret = db.Column(db.String(64))
    totp_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    totp_last_step = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    recovery_codes = db.Column(db.Text, nullable=False, default="", server_default="")
    roles = db.relationship(Role, secondary=user_roles, lazy="selectin")
    organisation = db.relationship("Organisation")
    photo = db.relationship("UserPhoto", uselist=False, cascade="all, delete-orphan")

    @property
    def is_active(self):
        return self.active

    def get_id(self):
        # Changing session_version signs the user out everywhere.
        return f"{self.id}:{self.session_version}"

    @property
    def is_founder(self):
        return any(r.is_superuser for r in self.roles)

    @property
    def permission_codes(self):
        return set().union(*(r.codes for r in self.roles)) if self.roles else set()

    def can(self, code):
        return self.active and (self.is_founder or code in self.permission_codes)


@login_manager.user_loader
def load_user(value):
    user_id, _, version = value.partition(":")
    if not (user_id.isdigit() and version.isdigit()):
        return None
    user = db.session.get(User, int(user_id))
    if user and user.active and user.session_version == int(version):
        return user
    return None


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action = db.Column(db.String(80), nullable=False, index=True)
    target = db.Column(db.String(254), nullable=False, default="")
    details = db.Column(db.Text, nullable=False, default="")
    ip = db.Column(db.String(64), nullable=False, default="")
    created_at = timestamp(nullable=False, default=utcnow, index=True)
    actor = db.relationship(User)


class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.String(500), nullable=False, default="")
    link = db.Column(db.String(200), nullable=False, default="")
    created_at = timestamp(nullable=False, default=utcnow)
    read_at = timestamp()
    __table_args__ = (db.Index("ix_notifications_user_read", "user_id", "read_at"),)


ENQUIRY_STATUSES = {"new": "New", "in_progress": "In progress", "closed": "Closed"}


class Enquiry(db.Model):
    __tablename__ = "enquiries"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    organisation = db.Column(db.String(200), nullable=False, default="")
    email = db.Column(db.String(254), nullable=False)
    phone = db.Column(db.String(50), nullable=False, default="")
    area = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="new", index=True)
    email_status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = timestamp(nullable=False, default=utcnow, index=True)
    __table_args__ = (db.CheckConstraint("status in ('new','in_progress','closed')", name="status"),)
