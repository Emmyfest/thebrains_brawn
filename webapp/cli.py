import json
from datetime import datetime
from pathlib import Path

import click

from .auth import find_user, password_problem, set_password
from .extensions import db
from .models import Enquiry, Role, User, utcnow
from .permissions import seed
from .seeding import seed_modules
from .services import audit, backup, retention
from .services.reminders import send_reminders


def register(app):
    @app.cli.command("init-data")
    def init_data():
        """Add the standard roles and permissions (safe to run again)."""
        seed()
        seed_modules()
        click.echo("Roles, permissions, departments and booking services are ready.")

    @app.cli.command("create-founder")
    @click.option("--email", prompt="Founder email")
    @click.option("--name", prompt="Full name")
    @click.password_option(help="At least 10 characters.")
    def create_founder(email, name, password):
        """Create the first Founder account."""
        seed()
        seed_modules()
        problem = password_problem(password, password, email)
        if problem:
            raise click.ClickException(problem)
        if find_user(email):
            raise click.ClickException("That email already has an account.")
        role = db.session.query(Role).filter_by(slug="founder").one()
        user = User(email=email.strip().lower(), full_name=name.strip(), roles=[role],
                    email_verified_at=utcnow(), session_version=1)
        set_password(user, password)
        db.session.add(user)
        audit.record("user.founder_created", user.email)
        db.session.commit()
        click.echo("Founder account created.")

    @app.cli.command("send-reminders")
    def send_reminders_command():
        """Tomorrow's appointments, tasks due soon and follow-ups. Run once a day."""
        click.echo("Sent {} appointment, {} task, {} follow-up and {} register reminders.".format(*send_reminders()))

    @app.cli.command("reset-mfa")
    @click.option("--email", prompt="Account email")
    def reset_mfa(email):
        """Turn off two-step sign-in for someone who lost their phone and recovery codes."""
        user = find_user(email)
        if not user:
            raise click.ClickException("No account with that email.")
        user.totp_enabled, user.totp_secret, user.recovery_codes = False, None, ""
        user.session_version += 1
        audit.record("auth.mfa_reset", user.email, "From the server command line")
        db.session.commit()
        click.echo("Two-step sign-in turned off. They will be signed out everywhere.")

    @app.cli.command("backup")
    @click.option("--folder", default="backups", show_default=True)
    def backup_command(folder):
        """Copy every database table and uploaded file into one zip."""
        click.echo(f"Backup written to {backup.create(folder)}. Keep it private and off this computer.")

    @app.cli.command("restore")
    @click.argument("path", type=click.Path(exists=True))
    @click.confirmation_option(prompt="This replaces everything in the database. Continue?")
    def restore_command(path):
        """Load a backup into an empty or existing database."""
        click.echo("Restored {} rows and {} files.".format(*backup.restore(path)))

    @app.cli.command("apply-retention")
    @click.option("--apply", "really", is_flag=True, help="Delete or anonymise. Without this it only counts.")
    def retention_command(really):
        """Apply the retention periods set under Settings."""
        for label, period, count in retention.run(really):
            if not period:
                click.echo(f"{label}: kept (no period set)")
            else:
                verb = "removed" if really else "would be removed"
                click.echo(f"{label}: {count} {verb} (older than {period} months)")

    @app.cli.command("remove-demo")
    @click.confirmation_option(prompt="Delete the demo accounts and demo records?")
    def remove_demo():
        """Delete what demo-data created, before real use."""
        from .demo import remove
        click.echo(f"Removed {remove()} demo records.")

    @app.cli.command("demo-data")
    def demo_data():
        """Fill a LOCAL database with clearly labelled demo records."""
        if app.config["PRODUCTION"]:
            raise click.ClickException("Demo data is not allowed in production.")
        from .demo import load
        for line in load():
            click.echo(line)

    @app.cli.command("import-enquiries")
    @click.argument("path", type=click.Path(exists=True), default="instance/enquiries.jsonl")
    def import_enquiries(path):
        """Copy enquiries from the old text file into the database (skips duplicates)."""
        added = 0
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            old = json.loads(line)
            created = datetime.fromisoformat(old["received"])
            if db.session.query(Enquiry).filter_by(email=old["email"], created_at=created).first():
                continue
            fields = ("name", "organisation", "email", "phone", "area", "message")
            db.session.add(Enquiry(**{f: old.get(f, "") for f in fields}, created_at=created,
                                   email_status="imported"))
            db.session.flush()
            added += 1
        db.session.commit()
        click.echo(f"Imported {added} enquiries. The text file was left untouched.")
