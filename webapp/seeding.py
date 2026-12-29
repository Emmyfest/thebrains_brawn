"""Starting records from the development directive. Safe to run again."""
from .extensions import db
from .models import Role
from .models_modules import Department, Record, Service, Setting

DEPARTMENTS = {  # name: roles that can open it (the Founder always can)
    "Management": [], "Operations": ["ops-innovation", "ops-admin", "staff"],
    "Human Resources": ["ops-admin"], "Innovation and Research": ["ops-innovation"],
    "Business Development": ["ops-innovation", "ops-admin"], "Finance": [],
    "Programmes and Learning": ["ops-innovation"], "Communications and Marketing": ["ops-admin"],
    "Technology and Digital Operations": ["ops-innovation"],
}
SERVICES = [("Discovery call", "A short first conversation about what you need.", 30),
            ("HR consultation", "People, performance and organisation questions.", 60),
            ("Project management consultation", "Planning and delivering your project.", 60)]


def obligation(title, feature, status="not_started"):
    return (title, status, {"feature": feature})


# Starting checklists for management to assign and confirm. Nothing here claims compliance.
STARTERS = {
    "obligation": [
        obligation("Confirm registration duty with the Nigeria Data Protection Commission", "Record the decision and number here."),
        obligation("Appoint a data protection officer or named lead", "Responsibility matrix."),
        obligation("Publish privacy and cookie notices", "/privacy and /cookies pages (draft wording).", "in_progress"),
        obligation("Obtain consent before optional analytics", "Cookie banner; views counted only after Accept.", "in_progress"),
        obligation("Keep a record of processing and lawful basis", "Processing register.", "in_progress"),
        obligation("Handle data subject requests within 30 days", "/data-request form and request register.", "in_progress"),
        obligation("Notify notifiable breaches within 72 hours", "Incident register sets the deadline.", "in_progress"),
        obligation("Set and apply retention periods", "Periods under Settings; flask apply-retention command."),
        obligation("Carry out the annual data protection compliance audit", "Evidence field and reminders."),
        obligation("File compliance audit returns (31 March where required)", "Set the next date and an owner."),
        obligation("Prepare the semi-annual data protection report", "Set the next date and an owner."),
        obligation("Maintain a security maintenance schedule", "Backups, updates and access reviews."),
    ],
    "processing": [
        ("Website enquiries and assessments", "current", {"subjects": "Visitors", "purpose": "Answer the request", "basis": "Consent"}),
        ("Bookings", "current", {"subjects": "Clients", "purpose": "Arrange appointments", "basis": "Contract"}),
        ("Accounts and learning records", "current", {"subjects": "Users and learners", "purpose": "Provide courses and certificates", "basis": "Contract"}),
        ("Personnel records", "current", {"subjects": "Staff and applicants", "purpose": "Employment administration", "basis": "Contract"}),
    ],
    "responsibility": [(name, "unassigned", {"duties": duties}) for name, duties in (
        ("Public website content", "Pages, insights and accuracy of claims."),
        ("Enquiry response", "Reply to enquiries and assessments."),
        ("Booking administration", "Availability, confirmations and no-shows."),
        ("Learning administration", "Courses, enrolments and certificates."),
        ("Internal system administration", "Users, roles and settings."),
        ("Backup verification", "Run and test restores."),
        ("Data protection", "Requests, incidents and notices."))],
    "risk": [(name, "open", {"likelihood": likelihood, "impact": impact, "mitigation": plan})
             for name, likelihood, impact, plan in (
        ("Key work depends on one person", "4", "4", "Name deputies in the responsibility matrix."),
        ("Scope grows beyond what the team can deliver", "4", "3", "Use the scope change gate."),
        ("Personal data breach", "2", "5", "Two-step sign-in, access reviews and backups."),
        ("Data is lost through hosting or storage failure", "3", "5", "Scheduled backups and restore tests."))],
}


# title, type, likelihood, impact, early-warning sign, mitigation. Scores are starting values to review.
REVIEW_RISKS = [
    ("Volunteer developer steps back before handover", "Internal", "3", "5", "Missed check-ins or slower replies.",
     "Written volunteer agreement with a notice period, a named deputy and a second person with repository access."),
    ("CapCI remains undefined", "Internal", "4", "3", "Definition table still incomplete.",
     "No CapCI development until the definition is signed off."),
    ("Data protection obligations are not met", "Legal", "3", "5", "No registration decision, officer or approved notices.",
     "Work through the compliance checklist with a named lead and an adviser."),
    ("No internal system owner after handover", "Internal", "3", "4", "Handover reached with no named administrator.",
     "Name an owner with protected time and train them before acceptance."),
    ("Low staff adoption of the internal system", "Internal", "3", "4", "Tasks and files stay in email or WhatsApp.",
     "Roll out office by office, with user guides."),
    ("Payment provider onboarding is delayed", "External", "3", "2", "Provider approval still incomplete.",
     "Keep online payment optional until booking is stable."),
    ("Hosting, connectivity or email delivery fails", "External", "3", "4", "Outages or bounced email.",
     "Monitoring and alerts, a tested restore and a fallback contact route."),
    ("Content approval becomes a bottleneck", "Internal", "3", "2", "Drafts pile up unpublished.",
     "Named content owners, an approval time limit and an editorial calendar."),
    ("Competition from international learning platforms", "External", "3", "3", "Fewer training enquiries.",
     "Compete on local facilitation, verifiable certificates and follow-on consulting."),
]


def seed_review_risks():
    """Added once, so a risk that management deletes does not come back."""
    if db.session.get(Setting, "seeded_review_risks"):
        return
    have = {title for (title,) in db.session.query(Record.title).filter_by(register="risk")}
    for title, kind, likelihood, impact, warning, mitigation in REVIEW_RISKS:
        if title not in have:
            db.session.add(Record(register="risk", title=title, status="open", data={
                "kind": kind, "likelihood": likelihood, "impact": impact, "warning": warning,
                "mitigation": mitigation}))
    db.session.add(Setting(key="seeded_review_risks", value="1"))
    db.session.commit()


def seed_modules():
    if not db.session.query(Department).first():
        for name, slugs in DEPARTMENTS.items():
            db.session.add(Department(name=name, roles=db.session.query(Role).filter(Role.slug.in_(slugs)).all()))
    if not db.session.query(Service).first():
        for name, description, minutes in SERVICES:
            db.session.add(Service(name=name, description=description, minutes=minutes))
    for key, rows in STARTERS.items():
        if not db.session.query(Record).filter_by(register=key).first():
            for title, status, data in rows:
                db.session.add(Record(register=key, title=title, status=status, data=data))
    db.session.commit()
    seed_review_risks()
