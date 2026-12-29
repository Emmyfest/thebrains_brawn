import json
import os
import re

import pytest

from webapp import create_app
from webapp.auth import password_link, set_password
from webapp.extensions import db, limiter
from webapp.models import AuditLog, Enquiry, Notification, Role, User
from webapp.permissions import seed

PASSWORD = "correct-horse-battery"
ENQUIRY = dict(name="Ada", email="ada@example.com", area="Project Management", message="Hello")


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    # TEST_DATABASE_URL must point to a throwaway database: its tables are dropped.
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 't.db'}"
    from webapp.config import database_url
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": database_url(url),
                      "WTF_CSRF_ENABLED": False, "RATELIMIT_ENABLED": False})
    with app.app_context():
        db.drop_all()
        db.create_all()
        seed()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def make(app, email, role):
    with app.app_context():
        user = User(email=email, full_name=email.split("@")[0], session_version=1,
                    roles=[db.session.query(Role).filter_by(slug=role).one()])
        set_password(user, PASSWORD)
        db.session.add(user)
        db.session.commit()
        return user.id


def client_for(app, email):
    client = app.test_client()
    response = client.post("/login", data={"email": email, "password": PASSWORD})
    assert response.status_code == 302
    return client


ADMIN_PAGES = ["/app/enquiries", "/app/enquiries.csv", "/app/admin/users", "/app/admin/users/new",
               "/app/admin/roles", "/app/admin/audit", "/app/admin/system"]


def test_public_site_and_health(app):
    client = app.test_client()
    assert b"Send an enquiry" in client.get("/").data
    assert client.get("/healthz").json == {"status": "ok"}
    assert "Content-Security-Policy" in client.get("/").headers


def test_anonymous_is_redirected(app):
    client = app.test_client()
    for url in ADMIN_PAGES + ["/app/", "/app/profile", "/app/notifications"]:
        response = client.get(url)
        assert response.status_code == 302 and "/login" in response.location, url


@pytest.mark.parametrize("role,allowed", [
    ("founder", set(ADMIN_PAGES)),
    ("ops-innovation", {"/app/enquiries", "/app/enquiries.csv", "/app/admin/users",
                        "/app/admin/audit", "/app/admin/system"}),
    ("ops-admin", {"/app/enquiries", "/app/enquiries.csv"}),
    ("staff", set()), ("learner", set()), ("client", set())])
def test_role_access(app, role, allowed):
    make(app, "u@example.com", role)
    client = client_for(app, "u@example.com")
    assert client.get("/app/").status_code == 200
    for url in ADMIN_PAGES:
        assert client.get(url).status_code == (200 if url in allowed else 403), (role, url)


def test_learner_sees_no_internal_data(app):
    app.test_client().post("/api/enquiry", json=ENQUIRY)
    make(app, "l@example.com", "learner")
    page = client_for(app, "l@example.com").get("/app/").data
    assert b"ada@example.com" not in page and b"Total enquiries" not in page


def test_enquiry_is_saved_and_notifies(app):
    make(app, "f@example.com", "founder")
    response = app.test_client().post("/api/enquiry", json=ENQUIRY)
    assert response.status_code == 200 and response.json["ok"]
    with app.app_context():
        assert db.session.query(Enquiry).one().email_status == "not_configured"
        assert db.session.query(Notification).count() == 1
    client = client_for(app, "f@example.com")
    assert b"Demand by service" in client.get("/app/").data
    assert b"Ada" in client.get("/app/enquiries?q=ada&status=new").data
    client.post("/app/enquiries/1", data={"status": "closed"})
    with app.app_context():
        assert db.session.get(Enquiry, 1).status == "closed"


def test_bad_enquiry_and_csv_formula(app):
    client = app.test_client()
    assert client.post("/api/enquiry", data="x").status_code == 400
    assert client.post("/api/enquiry", json={**ENQUIRY, "email": "no"}).status_code == 400
    client.post("/api/enquiry", json={**ENQUIRY, "name": "=HYPERLINK(1)"})
    make(app, "f@example.com", "founder")
    assert b"'=HYPERLINK(1)" in client_for(app, "f@example.com").get("/app/enquiries.csv").data


def test_lockout_and_no_open_redirect(app):
    make(app, "u@example.com", "staff")
    client = app.test_client()
    for _ in range(5):
        client.post("/login", data={"email": "u@example.com", "password": "wrong"})
    assert client.post("/login", data={"email": "u@example.com", "password": PASSWORD}).status_code == 200
    make(app, "v@example.com", "staff")
    response = app.test_client().post("/login?next=//evil.example", data={"email": "v@example.com", "password": PASSWORD})
    assert response.location == "/app/"


def test_reset_link_works_once_and_ends_sessions(app):
    user_id = make(app, "u@example.com", "staff")
    signed_in = client_for(app, "u@example.com")
    with app.test_request_context():
        link = password_link(db.session.get(User, user_id), "reset")
    path = link.split(":5000")[1]
    client = app.test_client()
    new = "another-long-password"
    assert client.post(path, data={"password": new, "confirm": new}).location.endswith("/login")
    assert "/forgot-password" in client.get(path).location
    assert signed_in.get("/app/").status_code == 302


def test_no_privilege_escalation(app):
    founder = make(app, "f@example.com", "founder")
    make(app, "m@example.com", "ops-admin")
    with app.app_context():
        role = db.session.query(Role).filter_by(slug="ops-admin").one()
        from webapp.models import Permission
        role.permissions.append(db.session.get(Permission, "users.manage"))
        db.session.commit()
        founder_role = db.session.query(Role).filter_by(slug="founder").one().id
    client = client_for(app, "m@example.com")
    assert client.get(f"/app/admin/users/{founder}").status_code == 403
    response = client.post("/app/admin/users/new", data={"full_name": "X", "email": "x@example.com", "roles": founder_role})
    assert response.status_code == 403


def test_founder_safeguards_and_deactivation(app):
    founder = make(app, "f@example.com", "founder")
    staff = make(app, "s@example.com", "staff")
    staff_client = client_for(app, "s@example.com")
    client = client_for(app, "f@example.com")
    with app.app_context():
        ids = {r.slug: r.id for r in db.session.query(Role)}
    client.post(f"/app/admin/users/{founder}", data={"full_name": "f", "roles": ids["staff"], "active": "1"})
    with app.app_context():
        assert db.session.get(User, founder).is_founder
    client.post(f"/app/admin/users/{staff}", data={"full_name": "s", "roles": ids["staff"]})
    assert staff_client.get("/app/").status_code == 302
    with app.app_context():
        assert db.session.query(AuditLog).filter_by(action="user.updated").count() == 1


def test_invite_shows_link_when_email_fails(app):
    make(app, "f@example.com", "founder")
    client = client_for(app, "f@example.com")
    with app.app_context():
        staff = db.session.query(Role).filter_by(slug="staff").one().id
    response = client.post("/app/admin/users/new", data={"full_name": "New Person", "email": "n@example.com", "roles": staff})
    assert re.search(rb"/set-password/[\w.\-]+", response.data)


def test_csrf_is_enforced(app):
    app.config["WTF_CSRF_ENABLED"] = True
    response = app.test_client().post("/login", data={"email": "a@b.co", "password": "x"})
    assert response.status_code == 400


def test_import_is_repeatable(app, tmp_path):
    file = tmp_path / "e.jsonl"
    file.write_text(json.dumps({**ENQUIRY, "received": "2026-12-25T21:00:00+00:00"}) + "\n")
    for expected in ("Imported 1", "Imported 0"):
        assert expected in app.test_cli_runner().invoke(args=["import-enquiries", str(file)]).output


def test_production_requires_secrets(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        create_app()


def test_search_shows_only_what_the_person_may_open(app):
    app.test_client().post("/api/enquiry", json=ENQUIRY)
    for email, role in (("f@example.com", "founder"), ("s@example.com", "staff"), ("l@example.com", "learner")):
        make(app, email, role)
    assert client_for(app, "l@example.com").get("/app/search?q=ada").status_code == 403
    staff = client_for(app, "s@example.com").get("/app/search?q=ada")
    assert staff.status_code == 200 and b"ada@example.com" not in staff.data and b"/app/enquiries/1" not in staff.data
    assert b"/app/enquiries/1" in client_for(app, "f@example.com").get("/app/search?q=ada").data


def test_dashboard_calendar_accepts_bad_dates(app):
    make(app, "f@example.com", "founder")
    client = client_for(app, "f@example.com")
    for value in ("2027-02-14", "nonsense", "9999-12-31", "0001-01-01"):
        assert client.get(f"/app/?day={value}").status_code == 200, value
