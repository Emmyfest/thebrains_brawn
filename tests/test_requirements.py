"""Features added from the two review documents."""
import io
import json
import zipfile
from datetime import date, timedelta

import pytest

from test_modules import q, site  # noqa: F401  (site is a fixture)
from test_stage2 import PASSWORD, app, client_for  # noqa: F401
from webapp.extensions import db
from webapp.helpers import today
from webapp.models import AuditLog, Enquiry, User
from webapp.models_modules import Booking, Course, Enrolment, PageView, Project, Record, Service
from webapp.registers import BY_KEY, REGISTERS
from webapp.services import backup, schedule, totp


def sample(reg, ids):
    """A value for every required field."""
    out = {"title": f"Sample {reg.key}"}
    for f in reg.fields:
        if f.required:
            out[f.name] = {"number": "3", "money": "100", "date": str(today()), "email": "p@x.com",
                           "select": (f.options or [""])[0], "user": str(ids["boss"])}.get(f.type, "text")
    if reg.key in ("invoice", "estimate"):
        out["items"] = "Work | 2 | 100"
    return out


def test_every_register_saves_and_is_protected(site):
    app, ids, c = site
    for reg in REGISTERS:
        data = sample(reg, ids)
        ref = next((f for f in reg.fields if f.required and f.type == "ref"), None)
        if ref:
            data[ref.name] = str(q(app, lambda s: s.query(Record).filter_by(register=ref.ref).first().id))
        r = c["boss"].post(f"/app/m/{reg.key}/new", data=data)
        assert r.status_code == 302, (reg.key, r.data.decode()[:3000])
        row = q(app, lambda s: s.query(Record).filter_by(register=reg.key).order_by(Record.id.desc()).first())
        assert c["boss"].get(f"/app/m/{reg.key}/{row.id}").status_code == 200, reg.key
        assert c["boss"].get(f"/app/m/{reg.key}/{row.id}/print").status_code == 200, reg.key
        assert c["boss"].get(f"/app/m/{reg.key}").status_code == 200, reg.key
    # A learner reaches none of the staff registers.
    for key in ("employee", "incident", "invoice", "processing", "risk", "capci", "article"):
        assert c["lara"].get(f"/app/m/{key}").status_code == 403, key
    assert c["lara"].post("/app/m/employee/new", data={"title": "x"}).status_code == 403
    assert c["staff"].get("/app/m/employee.csv").status_code == 403
    assert c["lara"].post("/app/m/feedback/new", data={"title": "Nice", "comment": "Good"}).status_code == 302


def test_payroll_and_publishing_gates(site):
    app, ids, c = site
    c["boss"].post("/app/m/employee/new", data={"title": "Ann", "basic": "100000", "housing": "50000",
                                                "transport": "50000"})
    page = c["boss"].get("/app/m/employee.csv").data.decode()
    assert "16,000" in page and "20,000" in page  # 8% and 10% of pensionable pay
    article = {"title": "Story", "kind": "Case study", "summary": "s", "body": "b", "status": "published"}
    c["boss"].post("/app/m/article/new", data=article)
    assert q(app, lambda s: s.query(Record).filter_by(register="article").count()) == 0
    c["boss"].post("/app/m/article/new", data={**article, "consent": "1", "verifier": str(ids["boss"])})
    ident = q(app, lambda s: s.query(Record).filter_by(register="article").one().id)
    public = app.test_client()
    assert b"Story" in public.get("/insights").data and public.get(f"/insights/{ident}").status_code == 200


def item(code, days, after=(), **kw):
    return dict(code=code, duration=days, after=list(after), earliest=None, progress=0, budget=0, actual=0,
                baseline_start=None, baseline_finish=None) | kw


def test_critical_path():
    rows, totals = schedule.calculate([item("1", 3), item("2", 2, ["1"]), item("3", 1, ["1"]),
                                       item("4", 1, ["2", "3"])], date(2030, 1, 1), date(2029, 1, 1))
    assert totals["days"] == 6 and [r["code"] for r in rows if r["critical"]] == ["1", "2", "4"]
    assert next(r for r in rows if r["code"] == "3")["float"] == 1
    with pytest.raises(schedule.ScheduleError):
        schedule.calculate([item("1", 1, ["2"]), item("2", 1, ["1"])], date(2030, 1, 1), date(2030, 1, 1))


def test_wbs_page(site):
    app, ids, c = site
    c["boss"].post("/app/projects/new", data={"name": "Build", "status": "active"})
    project = q(app, lambda s: s.query(Project).one().id)
    url = f"/app/projects/{project}/wbs"
    c["boss"].post(url, data={"action": "save", "code": "1", "title": "Design", "duration": "4", "budget": "100"})
    c["boss"].post(url, data={"action": "save", "code": "2", "title": "Make", "duration": "2", "after": "1"})
    c["boss"].post(url, data={"action": "save", "code": "3", "title": "Bad", "after": "9"})
    assert q(app, lambda s: s.query(Record).filter_by(register="wbs").count()) == 2
    c["boss"].post(url, data={"action": "baseline"})
    page = c["boss"].get(url)
    assert page.status_code == 200 and b"Design" in page.data
    assert c["lara"].get(url).status_code in (403, 404)


def test_two_step_sign_in(site):
    app, ids, c = site
    boss = c["boss"]
    boss.get("/app/security")
    with boss.session_transaction() as s:
        secret = s["totp_setup"]
    step = int(__import__("time").time() // 30)
    r = boss.post("/app/security", data={"action": "enable", "code": totp.code_at(secret, step - 1)})
    assert b"recovery codes" in r.data
    recovery = r.data.decode().split("<code>")[1].split("</code>")[0]
    fresh = app.test_client()
    r = fresh.post("/login", data={"email": "boss@x.com", "password": PASSWORD})
    assert r.location.endswith("/login/verify") and fresh.get("/app/").status_code == 302
    fresh.post("/login/verify", data={"code": "000000"})
    assert fresh.get("/app/").status_code == 302
    fresh.post("/login/verify", data={"code": totp.code_at(secret, step)})
    assert fresh.get("/app/").status_code == 200
    again = app.test_client()
    again.post("/login", data={"email": "boss@x.com", "password": PASSWORD})
    assert again.post("/login/verify", data={"code": recovery}).status_code == 302
    once = app.test_client()
    once.post("/login", data={"email": "boss@x.com", "password": PASSWORD})
    once.post("/login/verify", data={"code": recovery})  # a recovery code works once
    assert once.get("/app/").status_code == 302


def test_required_two_step_blocks_admin_until_set_up(site):
    app, ids, c = site
    c["boss"].post("/app/settings", data={"company_name": "B&B", "require_mfa": "1"})
    assert c["boss"].get("/app/").location.endswith("/app/security")
    assert c["lara"].get("/app/").status_code == 200


def test_public_forms(site):
    app, ids, c = site
    v = app.test_client()
    who = {"name": "Vi", "email": "vi@x.com"}
    for url, extra in [("/complaints", {"kind": "Complaint", "details": "Late"}),
                       ("/data-request", {"request": "Access"}),
                       ("/diagnosis", {"problem": "Unclear roles", "urgency": "Within a month", "budget": "Approved"})]:
        assert v.post(url, data=who | extra).status_code == 302, url
        assert v.post(url, data={"name": "", "email": "bad"}).status_code == 200
    assert q(app, lambda s: s.query(Record).filter_by(register="ticket").one().reference).startswith("TK-")
    assert q(app, lambda s: s.query(Record).filter_by(register="dsr").one().due_date) == today() + timedelta(days=30)
    assert "Priority: High" in q(app, lambda s: s.query(Enquiry).one().message)
    for url in ("/services", "/services/project-management", "/policies", "/privacy", "/cookies", "/insights"):
        assert v.get(url).status_code == 200, url
    assert v.get("/services/training-and-capacity-development").status_code == 404
    for path in ("/privacy", "/privacy", "/booking/BK-1/secret"):
        v.post("/api/pageview", json={"path": path})
    assert q(app, lambda s: [(p.path, p.views) for p in s.query(PageView)]) == [("/privacy", 2)]


def test_privacy_tools_offboarding_and_deletes(site):
    app, ids, c = site
    v = app.test_client()
    v.post("/api/enquiry", json={"name": "Vi", "email": "vi@x.com", "area": "HR", "message": "Hello"})
    found = c["boss"].post("/app/privacy-tools", data={"email": "vi@x.com", "action": "export"})
    assert json.loads(found.data)["enquiries"][0]["name"] == "Vi"
    c["boss"].post("/app/privacy-tools", data={"email": "vi@x.com", "action": "erase", "confirm": "wrong"})
    assert q(app, lambda s: s.query(Enquiry).count()) == 1
    c["boss"].post("/app/privacy-tools", data={"email": "vi@x.com", "action": "erase", "confirm": "vi@x.com"})
    assert q(app, lambda s: s.query(Enquiry).count()) == 0
    assert c["lara"].get("/app/privacy-tools").status_code == 403

    v.post("/api/enquiry", json={"name": "Wa", "email": "wa@x.com", "area": "HR", "message": "Hi"})
    ident = q(app, lambda s: s.query(Enquiry).one().id)
    assert c["lara"].post(f"/app/enquiries/{ident}/delete").status_code == 403
    c["boss"].post(f"/app/enquiries/{ident}/delete")
    assert q(app, lambda s: s.query(Enquiry).count()) == 0

    assert c["admin"].post(f"/app/admin/users/{ids['staff']}/offboard").status_code == 403
    c["boss"].post(f"/app/admin/users/{ids['staff']}/offboard")
    assert q(app, lambda s: (s.get(User, ids["staff"]).active, s.get(User, ids["staff"]).roles)) == (False, [])
    assert c["staff"].get("/app/").status_code == 302
    assert c["boss"].get("/app/permission-matrix?format=csv").status_code == 200
    assert c["boss"].get("/app/performance/").status_code == 200


def test_no_show_and_booking_delete(site):
    app, ids, c = site
    service = q(app, lambda s: s.query(Service).first().id)
    day = today() + timedelta(days=3)
    while day.weekday() > 4:
        day += timedelta(days=1)
    r = app.test_client().post(f"/book/{service}", data={"name": "Vi", "email": "vi@x.com", "message": "m",
                                                         "start": f"{day}T10:00"})
    assert r.status_code == 302
    ident = q(app, lambda s: s.query(Booking).one().id)
    c["boss"].post(f"/app/bookings/{ident}", data={"action": "confirmed"})
    c["boss"].post(f"/app/bookings/{ident}", data={"action": "no_show"})
    assert q(app, lambda s: s.query(Booking).one().status) == "no_show"
    assert c["boss"].get(f"/app/bookings/{ident}").status_code == 200
    c["boss"].post(f"/app/bookings/{ident}/delete")
    assert q(app, lambda s: s.query(Booking).count()) == 0


def test_bulk_enrolment_and_resit(site):
    from test_modules import new_course
    app, ids, c = site
    course, _ = new_course(site)
    q(app, lambda s: (setattr(s.get(Course, course), "status", "active"), s.commit()))
    r = c["boss"].post(f"/app/academy/courses/{course}/enrol-list",
                       data={"cohort": "Jan", "emails": "lara@x.com\nnobody@x.com\nlara@x.com"})
    assert b"1 added, 2 not added" in r.data
    enrolment = q(app, lambda s: s.query(Enrolment).one().id)
    c["lara"].post(f"/app/learning/{enrolment}/resit")
    assert q(app, lambda s: s.query(Enrolment).one().resit_requested)
    assert c["other"].post(f"/app/academy/enrolments/{enrolment}/resit").status_code == 403
    c["teach"].post(f"/app/academy/enrolments/{enrolment}/resit")
    assert q(app, lambda s: s.query(Enrolment).one().extra_attempts) == 1


def test_commands(site, tmp_path):
    app, ids, c = site
    app.config["UPLOAD_DIR"] = str(tmp_path / "up")
    (tmp_path / "up").mkdir(exist_ok=True)
    (tmp_path / "up" / "a.txt").write_text("hi")
    c["boss"].post("/app/m/ticket/new", data={"title": "Old", "kind": "Support", "details": "d",
                                              "owner": str(ids["boss"]), "due": str(today())})
    run = app.test_cli_runner()
    out = run.invoke(args=["send-reminders"])
    assert "1 register" in out.output, out.output
    assert "0 register" in run.invoke(args=["send-reminders"]).output
    with app.app_context():
        path = backup.create(tmp_path / "backups")
    assert "uploads/a.txt" in zipfile.ZipFile(path).namelist()
    c["boss"].post("/app/m/decision/new", data={"title": "After backup", "decision": "x"})
    out = run.invoke(args=["restore", str(path), "--yes"])
    assert out.exit_code == 0, out.output
    assert q(app, lambda s: s.query(Record).filter_by(register="decision").count()) == 0
    assert q(app, lambda s: s.query(User).count()) == len(ids)
    assert "Closed enquiries: 0 would be removed" in run.invoke(args=["apply-retention"]).output
    assert run.invoke(args=["reset-mfa", "--email", "boss@x.com"]).exit_code == 0


def test_spam_trap_and_enquiry_reference(site, monkeypatch):
    from webapp.services import email as mail
    app, ids, c = site
    v = app.test_client()
    good = {"name": "Buy http://spam", "email": "vi@x.com", "area": "HR", "message": "Hello"}
    assert v.post("/api/enquiry", json=good | {"website": "bot"}).json["ok"]
    for url, extra in [("/complaints", {"details": "d"}), ("/data-request", {}), ("/diagnosis", {"problem": "p"})]:
        v.post(url, data={"name": "B", "email": "b@x.com", "website": "bot"} | extra)
    assert q(app, lambda s: s.query(Enquiry).count() + s.query(Record).filter(
        Record.register.in_(("ticket", "dsr"))).count()) == 0
    sent = []
    monkeypatch.setattr(mail, "configured", lambda: True)
    monkeypatch.setattr(mail, "send", lambda to, subject, body, **kw: sent.append((to, subject, body)) or True)
    reply = v.post("/api/enquiry", json=good).json
    assert "ENQ-" in reply["message"]
    to, subject, body = sent[-1]
    assert to == "vi@x.com" and "ENQ-" in subject and "spam" not in body and "Hello," in body


def test_retention_periods(site):
    from datetime import datetime, timezone
    app, ids, c = site
    old = datetime(2015, 1, 1, tzinfo=timezone.utc)

    def add(s):
        s.add(Enquiry(name="a", email="a@x.com", area="HR", message="m", status="closed", created_at=old))
        for title, end in [("Gone", "2015-01-01"), ("NoDate", "")]:
            s.add(Record(register="employee", title=title, status="left", data={"end_date": end}))
        s.commit()
    q(app, add)
    run = app.test_cli_runner()
    assert "Records of people who have left: kept" in run.invoke(args=["apply-retention"]).output
    c["boss"].post("/app/settings", data={"action": "retention", "retention_leavers": "12"})  # below 36: refused
    assert "left: kept" in run.invoke(args=["apply-retention"]).output
    c["boss"].post("/app/settings", data={"action": "retention", "retention_leavers": "72", "retention_enquiries": "24"})
    assert "left: 1 would be removed" in run.invoke(args=["apply-retention"]).output
    assert q(app, lambda s: s.query(Enquiry).count()) == 1  # counting changes nothing
    assert run.invoke(args=["apply-retention", "--apply"]).exit_code == 0
    assert q(app, lambda s: (s.query(Enquiry).count(),
                             [r.title for r in s.query(Record).filter_by(register="employee")])) == (0, ["NoDate"])


def test_review_risks_seeded_once(site):
    from webapp.seeding import seed_modules
    app, ids, c = site
    with app.app_context():
        risks = db.session.query(Record).filter_by(register="risk")
        assert risks.count() == 13
        db.session.delete(risks.first())
        db.session.commit()
        seed_modules()
        assert risks.count() == 12
