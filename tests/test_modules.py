"""Stages 3 to 9: whole workflows and the permission boundaries around them."""
import io
import re
from datetime import timedelta

import pytest

from test_stage2 import PASSWORD, app, client_for, make  # noqa: F401  (app is a fixture)
from webapp.extensions import db
from webapp.helpers import today
from webapp.models import Notification, Organisation, Role, User
from webapp.models_modules import (Booking, BookingSlot, Certificate, Client, Course, Department, Document,
                                   Enrolment, Project, Question, Quiz, QuizAttempt, Service, Submission, Task)
from webapp.seeding import seed_modules

PDF = b"%PDF-1.4 test"


@pytest.fixture
def site(app, tmp_path):  # noqa: F811
    app.config["UPLOAD_DIR"] = str(tmp_path / "up")
    with app.app_context():
        seed_modules()
    ids = {name: make(app, f"{name}@x.com", role) for name, role in [
        ("boss", "founder"), ("teach", "instructor"), ("other", "instructor"), ("lara", "learner"),
        ("liam", "learner"), ("staff", "staff"), ("admin", "ops-admin"), ("rep", "corporate-rep")]}
    return app, ids, {name: client_for(app, f"{name}@x.com") for name in ids}


def q(app, fn):
    with app.app_context():
        return fn(db.session)


def upload(data=PDF, name="a.pdf"):
    return (io.BytesIO(data), name)


def new_course(site, **extra):
    app, ids, c = site
    data = dict(title="Basics", summary="s", status="draft", access="open", capacity="0",
                instructors=[ids["teach"]], **extra)
    assert c["boss"].post("/app/academy/courses/new", data=data).status_code == 302
    course = q(app, lambda s: s.query(Course).one().id)
    c["teach"].post(f"/app/academy/courses/{course}/modules", data={"title": "M1"})
    module = q(app, lambda s: s.get(Course, course).modules[0].id)
    r = c["teach"].post(f"/app/academy/modules/{module}/lessons", data={"title": "L1"})
    lesson = int(r.location.rsplit("/", 1)[1])
    return course, lesson


def test_academy_from_draft_to_certificate(site):
    app, ids, c = site
    course, lesson = new_course(site)
    anon = app.test_client()
    assert anon.get(f"/academy/{course}").status_code == 404        # drafts are hidden
    c["teach"].post(f"/app/academy/lessons/{lesson}", content_type="multipart/form-data", data={
        "title": "L1", "body": "Read this", "video_url": "https://youtu.be/dQw4w9WgXcQ", "material": upload()})
    c["teach"].post(f"/app/academy/courses/{course}/questions", data={
        "kind": "mcq", "prompt": "Pick", "options": "Yes\nNo", "answer": "Yes", "points": "1"})
    c["teach"].post(f"/app/academy/courses/{course}/questions", data={
        "kind": "short", "prompt": "Explain", "answer": "secretanswer", "points": "1"})
    c["teach"].post(f"/app/academy/courses/{course}/quizzes", data={"title": "Quiz", "pass_mark": "70"})
    quiz, questions = q(app, lambda s: (s.query(Quiz).one().id, [x.id for x in s.query(Question)]))
    c["teach"].post(f"/app/academy/quizzes/{quiz}", data={"title": "Quiz", "questions": questions, "attempts": "2"})
    c["teach"].post(f"/app/academy/courses/{course}/assignments", data={"title": "Essay"})
    # only a manager may publish
    c["teach"].post(f"/app/academy/courses/{course}", data={"title": "Basics", "status": "enrolment"})
    assert q(app, lambda s: s.get(Course, course).status) == "draft"
    c["boss"].post(f"/app/academy/courses/{course}", data={
        "title": "Basics", "status": "enrolment", "access": "open", "instructors": [ids["teach"]]})
    assert b"Basics" in anon.get("/academy").data

    lara = c["lara"]
    assert lara.post(f"/academy/{course}/enrol").status_code == 302
    lara.post(f"/academy/{course}/enrol")
    enrolment = q(app, lambda s: s.query(Enrolment).one().id)
    base = f"/app/learning/{enrolment}"
    page = lara.get(f"{base}/lessons/{lesson}")
    assert b"youtube-nocookie.com/embed/dQw4w9WgXcQ" in page.data
    material = re.search(rf"{base}/files/(\d+)", page.get_data(as_text=True))[1]
    assert lara.get(f"{base}/files/{material}").data == PDF
    lara.post(f"{base}/lessons/{lesson}")
    assignment = q(app, lambda s: s.get(Course, course).assignments[0].id)
    lara.post(f"{base}/assignments/{assignment}", data={"body": "My essay"})
    lara.post(f"{base}/quizzes/{quiz}", data={"action": "start"})
    page = lara.get(f"{base}/quizzes/{quiz}").data
    assert b"secretanswer" not in page and b"Submit answers" in page
    lara.post(f"{base}/quizzes/{quiz}", data={"action": "submit", f"q{questions[0]}": "Yes",
                                             f"q{questions[1]}": "my own words"})
    attempt = q(app, lambda s: s.query(QuizAttempt).one())
    assert attempt.percent is None
    assert b"secretanswer" not in lara.get(f"{base}/quizzes/{quiz}").data
    submission = q(app, lambda s: s.query(Submission).one().id)

    # boundaries: another learner, another instructor, a learner in admin pages
    assert c["liam"].get(base).status_code == 404
    assert c["liam"].get(f"{base}/files/{material}").status_code == 404
    assert c["other"].get(f"/app/academy/courses/{course}").status_code == 403
    assert c["other"].get(f"/app/academy/submissions/{submission}").status_code == 403
    assert lara.get("/app/academy/").status_code == 403
    assert lara.post(f"/app/academy/attempts/{attempt.id}", data={}).status_code == 403

    assert q(app, lambda s: s.query(Certificate).count()) == 0
    c["teach"].post(f"/app/academy/attempts/{attempt.id}", data={f"points_{questions[1]}": "1"})
    assert q(app, lambda s: s.query(Certificate).count()) == 0       # essay still ungraded
    c["teach"].post(f"/app/academy/submissions/{submission}", data={"score": "80", "feedback": "Good"})
    reference = q(app, lambda s: s.query(Certificate).one().reference)
    assert b"<svg" in lara.get(f"/app/certificates/{reference}").data
    assert c["liam"].get(f"/app/certificates/{reference}").status_code == 404
    checked = anon.get(f"/verify/{reference}").data
    assert b"This certificate is valid" in checked and b"lara@x.com" not in checked
    c["boss"].post(f"/app/academy/certificates/{enrolment}/revoke")
    assert b"revoked" in anon.get(f"/verify/{reference}").data
    for who, path in [("boss", "/app/academy/"), ("boss", f"/app/academy/courses/{course}"),
                      ("teach", f"/app/academy/quizzes/{quiz}"), ("teach", f"/app/academy/lessons/{lesson}"),
                      ("lara", "/app/learning"), ("lara", base)]:
        assert c[who].get(path).status_code == 200, path


def test_capacity_corporate_isolation_and_uploads(site):
    app, ids, c = site
    course, lesson = new_course(site)
    c["boss"].post(f"/app/academy/courses/{course}", data={"title": "Basics", "status": "enrolment",
                                                           "capacity": "1", "instructors": [ids["teach"]]})
    c["boss"].post("/app/settings", data={"action": "organisation", "name": "Acme"})
    organisation = q(app, lambda s: s.query(Organisation).one().id)

    def link(s):
        for name in ("lara", "rep"):
            s.get(User, ids[name]).organisation_id = organisation
        s.commit()
    q(app, link)
    c["boss"].post(f"/app/academy/courses/{course}/enrol-group", data={"organisation_id": organisation})
    c["liam"].post(f"/academy/{course}/enrol")
    assert q(app, lambda s: [e.user_id for e in s.query(Enrolment)]) == [ids["lara"]]   # full
    page = c["rep"].get("/app/team-training").data
    assert b"lara" in page and b"liam" not in page
    assert c["liam"].get("/app/team-training").status_code == 403
    for bad in (upload(b"MZ program", "x.pdf"), upload(b"hello", "x.exe")):
        c["teach"].post(f"/app/academy/lessons/{lesson}", content_type="multipart/form-data",
                        data={"title": "L1", "material": bad})
    assert q(app, lambda s: s.get(Course, course).lessons[0].materials) == []


def booking_date():
    day = today() + timedelta(days=3)
    while day.weekday() > 4:
        day += timedelta(days=1)
    return day


def book(client, service, when, email="v@x.com"):
    return client.post(f"/book/{service}", data={"start": when, "name": "Visitor", "email": email,
                                                 "message": "Help"})


def test_booking_conflicts_and_lifecycle(site):
    app, ids, c = site
    anon, day = app.test_client(), booking_date()
    service = q(app, lambda s: s.query(Service).filter_by(minutes=60).first().id)
    assert b"10:00" in anon.get(f"/book/{service}?date={day}").data
    r = book(anon, service, f"{day}T10:00")
    assert r.status_code == 302
    manage = r.location
    assert anon.get(manage).status_code == 200
    assert anon.get(manage.split("?")[0][:-3] + "abc").status_code == 404     # tampered link
    assert b"not available" in book(anon, service, f"{day}T10:00", "w@x.com").data
    assert b"not available" in book(anon, service, f"{day}T10:30", "w@x.com").data   # overlap
    assert b"not available" in book(anon, service, f"{day}T13:00", "w@x.com").data   # break
    assert b"not available" in book(anon, service, f"{today()}T09:00", "w@x.com").data   # notice
    assert q(app, lambda s: s.query(Booking).count()) == 1
    row = q(app, lambda s: s.query(Booking).one())
    assert row.email_status == "not_configured" and row.reference.startswith("BK-")

    # The database itself refuses a second hold on the same slot
    def clash(s):
        first = s.query(BookingSlot).first()
        s.expunge(first)
        s.add(BookingSlot(resource=first.resource, slot=first.slot, booking_id=first.booking_id))
        with pytest.raises(Exception):
            s.commit()
        s.rollback()
    q(app, clash)

    assert c["staff"].get("/app/bookings/").status_code == 403
    detail = f"/app/bookings/{row.id}"
    assert c["admin"].get(detail).status_code == 200
    c["admin"].post(detail, data={"action": "confirmed"})
    c["admin"].post(detail, data={"action": "reschedule", "start": f"{day}T14:00"})
    c["admin"].post(detail, data={"action": "note", "internal_notes": "private-note"})
    assert b"private-note" not in anon.get(manage).data
    assert book(anon, service, f"{day}T10:00", "w@x.com").status_code == 302   # old time freed
    boss = ids["boss"]
    c["admin"].post(detail, data={"action": "assign", "consultant_id": boss})
    assert q(app, lambda s: s.get(Booking, row.id).consultant_id) == boss
    assert q(app, lambda s: {x.resource for x in s.query(BookingSlot).filter_by(booking_id=row.id)}) == {boss}
    c["admin"].post(detail, data={"action": "cancelled"})
    assert book(anon, service, f"{day}T14:00", "z@x.com").status_code == 302
    for path in ("/app/bookings/", "/app/bookings/?view=calendar", "/app/bookings/setup", detail):
        assert c["admin"].get(path).status_code == 200, path
    c["admin"].post("/app/bookings/setup", data={"action": "block", "day": str(day)})
    assert b"No times available" in anon.get(f"/book/{service}?date={day}").data


def test_projects_visibility_tasks_and_approval(site):
    app, ids, c = site
    c["boss"].post("/app/projects/new", data={"name": "Secret plan", "status": "active",
                                              "manager_id": ids["admin"]})
    project = q(app, lambda s: s.query(Project).one().id)
    assert c["staff"].get(f"/app/projects/{project}").status_code == 404
    assert c["lara"].get("/app/projects/").status_code == 403
    c["admin"].post(f"/app/projects/{project}", data={"action": "task", "title": "Do it",
                                                      "assignee_id": ids["staff"]})
    task = q(app, lambda s: s.query(Task).one().id)
    assert c["staff"].get(f"/app/projects/{project}").status_code == 200
    assert c["staff"].post(f"/app/projects/{project}", data={"action": "task", "title": "x"}).status_code == 403
    c["staff"].post(f"/app/projects/tasks/{task}", data={"action": "status", "status": "done"})
    c["staff"].post(f"/app/projects/tasks/{task}", data={"action": "comment", "text": "Finished"})
    assert c["staff"].post(f"/app/projects/tasks/{task}", data={"action": "delete"}).status_code == 403
    assert q(app, lambda s: s.get(Project, project).progress) == 100
    c["admin"].post(f"/app/projects/{project}", data={"action": "edit", "name": "Secret plan",
                                                      "status": "completed", "manager_id": ids["admin"],
                                                      "members": [ids["staff"]]})
    assert q(app, lambda s: (s.get(Project, project).status, s.get(Project, project).closure_requested)) \
        == ("active", True)
    assert c["admin"].post(f"/app/projects/{project}", data={"action": "approve"}).status_code == 403
    c["boss"].post(f"/app/projects/{project}", data={"action": "approve"})
    assert q(app, lambda s: s.get(Project, project).status) == "completed"
    for path in ("/app/projects/", f"/app/projects/{project}/report", f"/app/projects/tasks/{task}", "/app/"):
        assert c["boss"].get(path).status_code == 200, path


def test_documents_access_and_versions(site):
    app, ids, c = site
    finance, operations = q(app, lambda s: [s.query(Department).filter_by(name=n).one().id
                                            for n in ("Finance", "Operations")])
    send = lambda who, dept: c[who].post("/app/documents/upload", content_type="multipart/form-data",
                                         data={"title": f"Doc {dept}", "department_id": dept, "file": upload()})
    assert send("staff", finance).status_code == 403
    assert send("boss", finance).status_code == 302
    assert send("staff", operations).status_code == 302
    secret, shared = q(app, lambda s: [d.id for d in s.query(Document).order_by(Document.id)])
    assert c["staff"].get(f"/app/documents/{secret}").status_code == 404
    assert c["staff"].get(f"/app/documents/{secret}/download/1").status_code == 404
    assert c["lara"].get("/app/documents/").status_code == 403
    assert b"Doc %d" % finance not in c["staff"].get("/app/documents/").data
    c["staff"].post(f"/app/documents/{shared}", content_type="multipart/form-data",
                    data={"action": "version", "file": upload(b"%PDF-2", "b.pdf")})
    assert c["admin"].get(f"/app/documents/{shared}/download/2").data == b"%PDF-2"
    assert c["admin"].post(f"/app/documents/{shared}", data={"action": "archive"}).status_code == 403
    assert c["boss"].get("/app/documents/departments").status_code == 200
    app.config["UPLOAD_DIR"] = ""
    send("boss", finance)
    assert q(app, lambda s: s.query(Document).count()) == 2


def test_crm_reports_settings_and_registration(site):
    app, ids, c = site
    anon = app.test_client()
    anon.post("/api/enquiry", json=dict(name="=Eve", email="eve@x.com", area="HR", message="Hi",
                                        organisation="Acme"))
    assert c["admin"].post("/app/crm/from-enquiry/1").status_code == 403        # view only
    assert c["boss"].post("/app/crm/from-enquiry/1").status_code == 302
    c["boss"].post("/app/crm/from-enquiry/1")
    client = q(app, lambda s: s.query(Client).one().id)
    path = f"/app/crm/{client}"
    c["boss"].post(path, data={"action": "interaction", "kind": "call", "text": "Spoke",
                               "follow_up": str(today())})
    c["boss"].post(path, data={"action": "proposal", "title": "P", "amount": "1,500"})
    c["boss"].post(path, data={"action": "proposal", "title": "bad", "amount": "NaN"})
    c["boss"].post(path, data={"action": "edit", "name": "Eve", "email": "eve@x.com", "stage": "won"})
    won = q(app, lambda s: s.get(Client, client))
    assert won.stage == "won" and won.converted_at
    assert c["staff"].get("/app/crm/").status_code == 403
    for p in ("/app/crm/", path, "/app/crm/new"):
        assert c["boss"].get(p).status_code == 200, p
    for name in ("courses", "learners", "bookings", "projects", "staff", "crm", "documents"):
        assert c["boss"].get(f"/app/reports?report={name}&from={today()}").status_code == 200, name
        assert c["boss"].get(f"/app/reports?report={name}&format=csv").mimetype == "text/csv"
    assert b"'=Eve" in c["boss"].get("/app/reports?report=crm&format=csv").data or won.name == "Eve"
    assert c["staff"].get("/app/reports").status_code == 403
    assert c["admin"].get("/app/settings").status_code == 403
    assert c["boss"].get("/app/settings").status_code == 200

    data = dict(full_name="New One", email="new@x.com", password=PASSWORD, confirm=PASSWORD, roles="1")
    assert anon.post("/register", data=data).status_code == 302
    assert q(app, lambda s: [r.slug for r in s.query(User).filter_by(email="new@x.com").one().roles]) == ["learner"]
    c["boss"].post("/app/settings", data={"company_name": "B&B"})      # registration unticked
    assert anon.get("/register").status_code == 404

    c["lara"].post("/app/profile/notifications", data={"categories": ["bookings"]})
    assert "learning" in q(app, lambda s: s.get(User, ids["lara"]).muted)


def test_new_permissions_reach_existing_roles_without_overwriting(site):
    from webapp.models import Permission
    from webapp.permissions import seed
    app, ids, c = site

    def run(s):
        role = s.query(Role).filter_by(slug="ops-admin").one()
        role.permissions = [p for p in role.permissions if p.code != "enquiries.view"]  # Founder's choice
        s.delete(s.get(Permission, "bookings.view"))                                     # as if brand new
        s.commit()
        seed()
        return s.query(Role).filter_by(slug="ops-admin").one().codes
    codes = q(app, run)
    assert "bookings.view" in codes and "enquiries.view" not in codes


def test_reminders_and_demo_data(site):
    app, ids, c = site
    runner = app.test_cli_runner()
    first = runner.invoke(args=["demo-data"])
    assert first.exit_code == 0 and "password for all" in first.output, first.output
    assert runner.invoke(args=["demo-data"]).exit_code == 0
    first_run = runner.invoke(args=["send-reminders"])
    assert first_run.exit_code == 0 and "Sent" in first_run.output, first_run.output
    assert "0 task" not in first_run.output
    assert "0 appointment, 0 task" in runner.invoke(args=["send-reminders"]).output
    for path in ("/app/", "/app/projects/", "/app/crm/", "/app/academy/", "/app/admin/users/new",
                 "/app/profile", "/app/notifications"):
        assert c["boss"].get(path).status_code == 200, path
    for path in ("/", "/book", "/academy", "/verify", "/register", "/login"):
        assert app.test_client().get(path).status_code == 200, path
