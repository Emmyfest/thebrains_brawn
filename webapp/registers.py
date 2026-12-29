"""Definitions of every register: its fields, who may see it and its rules.

Adding a field or a whole register only needs a change here; the screens, CSV
export and permission checks in records.py follow from the definition.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta


@dataclass
class F:
    name: str
    label: str
    type: str = "text"   # text area number money date select user ref check email
    required: bool = False
    options: tuple = ()
    ref: str = ""        # register key for type "ref"


@dataclass
class Register:
    key: str
    title: str
    group: str
    fields: list
    statuses: tuple = ("open", "in_progress", "done")
    title_label: str = "Title"
    view: str = ""
    manage: str = ""
    about: str = ""
    columns: tuple = ()
    project: bool = False    # may be attached to a project
    self_view: bool = False  # people always see the records that name them
    compute: object = None   # fn(data) -> {label: value}
    validate: object = None  # fn(record, data, status, user) -> error message or None
    open_form: bool = False  # any signed-in user may add one


def money(value):
    return f"{value:,.0f}"


def num(data, name):
    try:
        return float(data.get(name) or 0)
    except (TypeError, ValueError):
        return 0.0


LEVELS = ("Low", "Medium", "High")
SCALE = ("1", "2", "3", "4", "5")
LEVEL_OF = ("Company", "Department", "Individual")


def risk_score(data):
    score = int(num(data, "likelihood") * num(data, "impact"))
    band = "High" if score >= 15 else "Medium" if score >= 8 else "Low"
    return {"Score": f"{score} ({band})" if score else "–"}


def variance(data):
    planned, actual = num(data, "planned"), num(data, "actual")
    return {"Variance": money(planned - actual)}


def feasibility(data):
    keys = ("technical", "financial", "operational", "legal", "schedule")
    scored = [num(data, k) for k in keys if num(data, k)]
    if not scored:
        return {"Score": "–"}
    average = sum(scored) / len(scored)
    return {"Score": f"{average:.1f}/5 " + ("Proceed" if average >= 3.5 else "Review" if average >= 2.5 else "Stop")}


def quality(data):
    checked, failed = num(data, "checked"), num(data, "defects")
    return {"Pass rate": f"{100 * (checked - failed) / checked:.0f}%" if checked else "–"}


def line_total(data):
    return {"Total": money(num(data, "quantity") * num(data, "unit_cost"))}


def target_progress(data):
    target, actual, start = num(data, "target"), num(data, "current"), num(data, "baseline")
    if target == start:
        return {"Progress": "100%" if actual >= target and target else "–"}
    return {"Progress": f"{max(0, min(100, round(100 * (actual - start) / (target - start))))}%"}


def lines_of(value):
    """'description | quantity | unit price' per line -> [(description, qty, price, total)]."""
    rows = []
    for raw in str(value or "").splitlines():
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) != 3:
            continue
        try:
            quantity, price = float(parts[1].replace(",", "")), float(parts[2].replace(",", ""))
        except ValueError:
            continue
        rows.append((parts[0], quantity, price, quantity * price))
    return rows


def check_lines(record, data, status, user):
    wanted = [x for x in str(data.get("items") or "").splitlines() if x.strip()]
    if len(lines_of(data.get("items"))) != len(wanted):
        return "Write each item as: description | quantity | unit price"


def estimate_total(data):
    subtotal = sum(r[3] for r in lines_of(data.get("items")))
    overhead = subtotal * num(data, "overhead") / 100
    contingency = (subtotal + overhead) * num(data, "contingency") / 100
    before_tax = subtotal + overhead + contingency
    tax = before_tax * num(data, "vat") / 100
    return {"Subtotal": money(subtotal), "Overhead": money(overhead), "Contingency": money(contingency),
            "VAT": money(tax), "Total": money(before_tax + tax)}


def invoice_total(data):
    subtotal = sum(r[3] for r in lines_of(data.get("items")))
    tax = subtotal * num(data, "vat") / 100
    return {"VAT": money(tax), "Total": money(subtotal + tax)}


def payroll(data):
    pensionable = num(data, "basic") + num(data, "housing") + num(data, "transport")
    out = {"Gross monthly": money(pensionable + num(data, "other_pay")),
           "Employee pension 8%": money(pensionable * 0.08), "Employer pension 10%": money(pensionable * 0.10)}
    if data.get("end_date"):
        ended = date.fromisoformat(data["end_date"])
        out["Keep record until"] = (ended + timedelta(days=3 * 365 + 1)).isoformat()
    return out


def appraisal_score(data):
    parts = [num(data, k) for k in ("goals_score", "competency_score") if num(data, k)]
    final = num(data, "calibrated_score") or (sum(parts) / len(parts) if parts else 0)
    return {"Final score": f"{final:.1f}/5" if final else "–"}


def publish_gate(record, data, status, user):
    if status != "published":
        return None
    if not user.can("content.approve"):
        return "Only someone with publishing permission can publish."
    if data.get("kind") != "Insight" and not data.get("consent"):
        return "A case study or testimonial needs written client consent before publishing."
    if not data.get("verifier"):
        return "Name the person who verified the claims before publishing."


def approval_gate(record, data, status, user):
    changed = status != (record.status or "pending")
    if changed and status in ("approved", "rejected"):
        if str(data.get("approver")) != str(user.id) and not user.is_founder:
            return "Only the named approver can approve or reject this."


def capci_gate(record, data, status, user):
    if status == "signed_off":
        missing = [n for n in ("meaning", "users", "functions", "data_held", "tests", "phase") if not data.get(n)]
        if missing:
            return "Complete every item before sign-off."
        if not user.is_founder:
            return "Only the Founder can sign off the definition."


def change_gate(record, data, status, user):
    if status == "approved" and not all(data.get(k) for k in ("case", "budget", "tests")):
        return "An approved change needs a business case, a budget line and acceptance tests."


def plan(key, title, fields, about, **extra):
    """A project planning register: owner and dates are common to all of them."""
    extra.setdefault("statuses", ("planned", "in_progress", "done"))
    return Register(key, title, "planning", fields + [F("owner", "Action owner", "user"), F("due", "Due date", "date")],
                    project=True, about=about, **extra)


OUTCOME = [F("outcome", "Expected outcome", "area"), F("impact_success", "Measurable impact if it succeeds", "area"),
           F("impact_failure", "Measurable impact if it fails", "area")]

REGISTERS = [
    # ----- Project planning (APEX_HP) -----
    plan("team", "Team planning", [F("role", "Role on the project", required=True), F("person", "Person", "user"),
         F("days", "Planned days", "number"), F("raci", "RACI", "select", options=("Responsible", "Accountable", "Consulted", "Informed"))],
         "Who does what, and for how long.", title_label="Assignment", columns=("role", "person", "raci", "days")),
    plan("production", "Production planning", [F("deliverable", "Deliverable", required=True), F("quantity", "Quantity", "number"),
         F("unit", "Unit"), F("resources", "Resources needed", "area")] + OUTCOME,
         "What will be produced, with what resources and to what effect.", title_label="Work package",
         columns=("deliverable", "quantity", "unit")),
    plan("quality", "Quality control", [F("standard", "Standard or acceptance criterion", "area", True),
         F("method", "How it is checked"), F("checked", "Items checked", "number"), F("defects", "Defects found", "number")],
         "Criteria, checks and defects.", title_label="Check", columns=("method", "checked", "defects"), compute=quality),
    plan("financial", "Financial planning", [F("category", "Category", "select", options=("Labour", "Materials", "Travel", "Technology", "Subcontract", "Other")),
         F("planned", "Budget (₦)", "money", True), F("actual", "Actual spend (₦)", "money")],
         "Budget lines against actual spend.", title_label="Budget line", columns=("category", "planned", "actual"), compute=variance),
    plan("stakeholder", "Stakeholder analysis", [F("organisation", "Organisation or group"), F("interest", "Interest", "select", True, LEVELS),
         F("power", "Power", "select", True, LEVELS), F("approach", "Engagement approach", "area")],
         "Who is affected, how much say they have and how to engage them.", title_label="Stakeholder",
         columns=("organisation", "power", "interest")),
    plan("marketing", "Marketing planning", [F("segment", "Target segment", required=True), F("channel", "Channel"),
         F("message", "Key message", "area"), F("budget", "Budget (₦)", "money"), F("measure", "Success measure")],
         "Segments, targeting, positioning and channels.", title_label="Activity", columns=("segment", "channel", "budget")),
    plan("risk", "Risk register", [F("kind", "Type", "select", options=("Internal", "External", "Legal")),
         F("likelihood", "Likelihood (1-5)", "select", True, SCALE), F("impact", "Impact (1-5)", "select", True, SCALE),
         F("warning", "Early-warning indicator", "area"), F("mitigation", "Mitigation", "area", True)],
         "Risks with their owner, warning sign and response.", title_label="Risk", statuses=("open", "monitoring", "closed"),
         columns=("kind", "likelihood", "impact", "warning"), compute=risk_score),
    plan("procurement", "Procurement and supply chain", [F("supplier", "Supplier"), F("quantity", "Quantity", "number", True),
         F("unit_cost", "Unit cost (₦)", "money", True), F("lead_days", "Lead time (days)", "number")],
         "What must be bought, from whom and when.", title_label="Item", statuses=("planned", "ordered", "received"),
         columns=("supplier", "quantity", "unit_cost"), compute=line_total),
    plan("communication", "Communication planning", [F("audience", "Audience", required=True),
         F("channel", "Channel"), F("frequency", "Frequency", "select", options=("Daily", "Weekly", "Fortnightly", "Monthly", "Quarterly", "As needed")),
         F("purpose", "Purpose", "area")], "Who hears what, how and how often.", title_label="Communication",
         columns=("audience", "channel", "frequency")),
    plan("validation", "Validation planning", [F("requirement", "Requirement", "area", True), F("test", "Validation test", "area"),
         F("result", "Result", "select", options=("Not run", "Pass", "Fail")), F("signed_by", "Signed off by", "user")],
         "How each requirement is proven.", title_label="Validation item", columns=("test", "result")),
    plan("sustainability", "Sustainability planning", [F("dimension", "Dimension", "select", options=("Economic", "Social", "Environmental", "Institutional")),
         F("action", "Action", "area", True), F("measure", "Measure of success")],
         "How results last after delivery.", title_label="Objective", columns=("dimension", "measure")),
    plan("feasibility", "Feasibility planning", [F(k, f"{k.title()} feasibility (1-5)", "select", options=SCALE)
         for k in ("technical", "financial", "operational", "legal", "schedule")] + [F("notes", "Assessment notes", "area")],
         "Scored go / review / stop assessment.", title_label="Assessment", compute=feasibility),
    Register("estimate", "Cost calculator (CapCI cost planning)", "planning", project=True,
             fields=[F("client", "Client"), F("items", "Items, one per line: description | quantity | unit cost", "area", True),
                     F("overhead", "Overhead %", "number"), F("contingency", "Contingency %", "number"),
                     F("vat", "VAT %", "number"), F("notes", "Assumptions", "area")],
             statuses=("draft", "shared", "accepted"), title_label="Estimate", columns=("client",),
             compute=estimate_total, validate=check_lines, about="Build a priced estimate from line items."),

    # ----- Human resource management (PRISM_HP) -----
    Register("jobdesc", "Job descriptions", "people", view="hr.view", manage="hr.manage", title_label="Job title",
             statuses=("draft", "current", "retired"), columns=("department", "grade"),
             fields=[F("department", "Department"), F("grade", "Grade"), F("purpose", "Purpose of the role", "area", True),
                     F("duties", "Key duties", "area"), F("kpas", "Key performance areas", "area"),
                     F("competencies", "Required competencies", "area"), F("qualifications", "Qualifications", "area")],
             about="Role profiles with duties, performance areas and competencies."),
    Register("employee", "Employee records", "people", view="hr.view", manage="hr.manage", title_label="Employee name",
             statuses=("active", "on_leave", "left"), columns=("staff_no", "job", "department", "start_date"),
             compute=payroll, about="The employee master record, including payroll export fields.",
             fields=[F("account", "Platform account", "user"), F("staff_no", "Staff number"), F("job", "Job description", "ref", ref="jobdesc"),
                     F("department", "Department"), F("manager", "Line manager", "user"),
                     F("employment", "Employment type", "select", options=("Permanent", "Contract", "Intern", "Volunteer")),
                     F("start_date", "Start date", "date"), F("end_date", "End date", "date"),
                     F("phone", "Phone"), F("emergency", "Emergency contact"),
                     F("basic", "Basic pay, monthly (₦)", "money"), F("housing", "Housing allowance (₦)", "money"),
                     F("transport", "Transport allowance (₦)", "money"), F("other_pay", "Other pay (₦)", "money"),
                     F("tin", "Tax identification number"), F("pension_pin", "Pension PIN"), F("pfa", "Pension administrator")]),
    Register("headcount", "HR planning", "people", view="hr.view", manage="hr.manage", title_label="Role needed",
             statuses=("proposed", "approved", "filled"), columns=("department", "current", "needed", "due"),
             compute=lambda d: {"Gap": money(num(d, "needed") - num(d, "current"))},
             fields=[F("department", "Department"), F("current", "Current headcount", "number"),
                     F("needed", "Headcount needed", "number", True), F("reason", "Reason", "area"), F("due", "Needed by", "date")],
             about="Workforce gaps and when they must be filled."),
    Register("vacancy", "Vacancies", "people", view="hr.view", manage="hr.manage", title_label="Vacancy",
             statuses=("open", "on_hold", "filled", "closed"), columns=("job", "opened", "filled_on"),
             fields=[F("job", "Job description", "ref", ref="jobdesc"), F("opened", "Opened on", "date", True),
                     F("filled_on", "Filled on", "date"), F("notes", "Notes", "area")],
             about="Open roles; time to fill is measured from these dates."),
    Register("candidate", "Recruitment pipeline", "people", view="hr.view", manage="hr.manage", title_label="Candidate name",
             statuses=("applied", "screening", "interview", "offer", "hired", "rejected"), columns=("vacancy", "email", "rating"),
             fields=[F("vacancy", "Vacancy", "ref", True, ref="vacancy"), F("email", "Email", "email"), F("phone", "Phone"),
                     F("rating", "Rating (1-5)", "select", options=SCALE), F("notes", "Interview notes", "area")],
             about="Applicants and the stage each has reached."),
    Register("cycle", "Appraisal cycles", "people", view="hr.view", manage="hr.manage", title_label="Cycle name",
             statuses=("planned", "open", "calibration", "closed"), columns=("starts", "due"),
             fields=[F("starts", "Starts", "date"), F("due", "Ends", "date"), F("cadence", "Check-in cadence", "select", options=("Fortnightly", "Monthly", "Quarterly"))],
             about="Appraisal periods."),
    Register("objective", "Objectives (OKRs)", "people", view="hr.view", manage="hr.manage", self_view=True,
             title_label="Objective", statuses=("draft", "active", "achieved", "missed"), columns=("level", "cycle", "owner", "due"),
             fields=[F("level", "Level", "select", True, LEVEL_OF), F("parent", "Supports objective", "ref", ref="objective"),
                     F("cycle", "Cycle", "ref", ref="cycle"), F("kpa", "Key performance area"),
                     F("owner", "Action owner", "user", True), F("due", "Due date", "date")] + OUTCOME,
             about="Objectives cascaded from company to department to individual."),
    Register("keyresult", "Key results and check-ins", "people", view="hr.view", manage="hr.manage", self_view=True,
             title_label="Key result", statuses=("on_track", "at_risk", "off_track", "done"), columns=("objective", "current", "target", "owner"),
             compute=target_progress,
             fields=[F("objective", "Objective", "ref", True, ref="objective"), F("baseline", "Starting value", "number"),
                     F("target", "Target value", "number", True), F("current", "Current value", "number"),
                     F("unit", "Unit"), F("checkin", "Latest check-in note", "area"), F("owner", "Action owner", "user", True)],
             about="Measurable results with progress."),
    Register("appraisal", "Appraisals", "people", view="hr.view", manage="hr.manage", self_view=True,
             title_label="Appraisal title", statuses=("self_review", "manager_review", "calibration", "closed"),
             columns=("owner", "cycle"), compute=appraisal_score,
             fields=[F("owner", "Employee", "user", True), F("cycle", "Cycle", "ref", ref="cycle"), F("reviewer", "Reviewer", "user"),
                     F("self_comment", "Employee's own review", "area"), F("manager_comment", "Manager's review", "area"),
                     F("goals_score", "Goals score (1-5)", "select", options=SCALE),
                     F("competency_score", "Competency score (1-5)", "select", options=SCALE),
                     F("calibrated_score", "Calibrated score (1-5)", "select", options=SCALE)],
             about="Self review, manager review and calibration."),
    Register("competency", "Competency framework", "people", view="hr.view", manage="hr.manage", title_label="Competency",
             statuses=("current", "retired"), columns=("family",),
             fields=[F("family", "Family", "select", options=("Core", "Leadership", "Technical")),
                     F("definition", "Definition", "area", True), F("levels", "What each level looks like", "area")],
             about="The competencies used in roles and appraisals."),
    Register("talent", "Talent review (nine-box)", "people", view="hr.view", manage="hr.manage", title_label="Employee name",
             statuses=("current", "archived"), columns=("performance", "potential", "plan"),
             fields=[F("performance", "Performance", "select", True, LEVELS), F("potential", "Potential", "select", True, LEVELS),
                     F("plan", "Development plan", "area")], about="Performance against potential."),
    Register("succession", "Succession plan", "people", view="hr.view", manage="hr.manage", title_label="Critical role",
             statuses=("open", "covered"), columns=("holder", "successor", "readiness"),
             fields=[F("holder", "Current holder", "user"), F("successor", "Successor", "user"),
                     F("readiness", "Readiness", "select", options=("Ready now", "Within 1 year", "1-3 years")),
                     F("actions", "Development actions", "area")], about="Cover for critical roles."),
    Register("pip", "Improvement plans", "people", view="hr.view", manage="hr.manage", self_view=True, title_label="Plan title",
             statuses=("active", "completed", "not_met"), columns=("owner", "due"),
             fields=[F("owner", "Employee", "user", True), F("concern", "Performance concern", "area", True),
                     F("actions", "Agreed actions and support", "area"), F("measure", "How improvement is measured", "area"),
                     F("due", "Review date", "date", True)], about="Time-bound improvement plans."),
    Register("training", "Training and development", "people", view="hr.view", manage="hr.manage", self_view=True,
             title_label="Training need", statuses=("identified", "planned", "completed"), columns=("owner", "priority", "due"),
             fields=[F("owner", "Employee", "user", True), F("priority", "Priority", "select", options=LEVELS),
                     F("method", "How it will be met", "select", options=("Academy course", "On the job", "Coaching", "External")),
                     F("due", "Target date", "date"), F("notes", "Notes", "area")], about="Training needs and how they are met."),
    Register("hraudit", "HR audit", "people", view="hr.view", manage="hr.manage", title_label="Audit question",
             statuses=("not_assessed", "compliant", "partial", "non_compliant"), columns=("area", "owner", "due"),
             fields=[F("area", "Area", "select", options=("Recruitment", "Contracts and records", "Pay and benefits", "Performance", "Training", "Health and safety", "Discipline and grievance")),
                     F("evidence", "Evidence", "area"), F("action", "Corrective action", "area"),
                     F("owner", "Action owner", "user"), F("due", "Due date", "date")], about="Checklist with findings and actions."),

    # ----- Data protection and records -----
    Register("obligation", "Compliance checklist (NDPA and GAID)", "compliance", view="compliance.view", manage="compliance.manage",
             title_label="Obligation", statuses=("not_started", "in_progress", "met", "not_applicable"), columns=("feature", "owner", "due"),
             fields=[F("feature", "How the platform supports it", "area"), F("owner", "Named owner", "user"),
                     F("due", "Next verification date", "date"), F("evidence", "Evidence", "area")],
             about="Each obligation with an owner and a verification date. Confirm applicability with a data-protection adviser."),
    Register("processing", "Processing record and lawful basis", "compliance", view="compliance.view", manage="compliance.manage",
             title_label="Data category", statuses=("current", "retired"), columns=("subjects", "basis", "retention"),
             fields=[F("subjects", "Whose data", required=True), F("purpose", "Purpose", "area", True),
                     F("basis", "Lawful basis", "select", True, ("Consent", "Contract", "Legal obligation", "Vital interests", "Public interest", "Legitimate interests")),
                     F("retention", "Retention period"), F("recipients", "Shared with")],
             about="What personal data is held, why and for how long."),
    Register("dsr", "Data subject requests", "compliance", view="compliance.view", manage="compliance.manage",
             title_label="Requester name", statuses=("received", "verifying", "in_progress", "completed", "refused"),
             columns=("email", "request", "due"),
             fields=[F("email", "Email", "email", True), F("request", "Request", "select", True, ("Access", "Correction", "Deletion", "Objection", "Portability")),
                     F("details", "Details", "area"), F("due", "Respond by", "date"), F("response", "Response given", "area")],
             about="Requests from people about their own data."),
    Register("incident", "Security incidents", "compliance", view="compliance.view", manage="compliance.manage",
             title_label="Incident", statuses=("open", "contained", "closed"), columns=("severity", "found_on", "due", "reported"),
             fields=[F("found_on", "Discovered on", "date", True), F("severity", "Severity", "select", True, LEVELS),
                     F("personal_data", "Personal data involved", "check"), F("what", "What happened", "area", True),
                     F("actions", "Containment and recovery", "area"), F("owner", "Incident owner", "user"),
                     F("due", "Regulator notification deadline", "date"), F("reported", "Reported to the Commission on", "date")],
             about="Incident log. Personal-data breaches are normally notifiable within 72 hours."),

    # ----- Client service -----
    Register("ticket", "Complaints and support", "service", view="service.manage", manage="service.manage",
             title_label="Subject", statuses=("received", "in_progress", "resolved", "closed"), columns=("kind", "email", "priority", "due"),
             fields=[F("kind", "Type", "select", True, ("Complaint", "Support", "Refund or exception")), F("name", "Name"),
                     F("email", "Email", "email"), F("priority", "Priority", "select", options=LEVELS),
                     F("details", "Details", "area", True), F("owner", "Handled by", "user"), F("due", "Respond by", "date"),
                     F("resolution", "Resolution", "area")], about="Complaints, support requests and exceptions with response dates."),
    Register("feedback", "User feedback", "service", view="service.manage", manage="service.manage", open_form=True,
             title_label="Summary", statuses=("new", "reviewed", "actioned"), columns=("area", "rating"),
             fields=[F("area", "Area", "select", options=("Website", "Booking", "Academy", "Internal system", "Other")),
                     F("rating", "Rating (1-5)", "select", options=SCALE), F("comment", "Comment", "area", True)],
             about="Feedback from users, reviewed each quarter."),
    Register("invoice", "Billing and receipts", "service", view="finance.manage", manage="finance.manage",
             title_label="Client name", statuses=("draft", "issued", "paid", "void"), columns=("email", "due", "paid_on"),
             compute=invoice_total, validate=check_lines,
             fields=[F("email", "Client email", "email"), F("items", "Items, one per line: description | quantity | unit price", "area", True),
                     F("vat", "VAT %", "number"), F("due", "Payment due", "date"), F("paid_on", "Paid on", "date"),
                     F("method", "Payment method", "select", options=("Bank transfer", "Cash", "Card", "Other")),
                     F("payment_ref", "Payment reference")], about="Invoices, recorded payments and printable receipts."),

    # ----- Governance and performance -----
    Register("announcement", "Announcements", "governance", view="dashboard.view", manage="governance.manage",
             title_label="Headline", statuses=("current", "archived"), columns=("due",),
             fields=[F("body", "Message", "area", True), F("due", "Show until", "date")], about="Shown on the staff dashboard."),
    Register("decision", "Decision log", "governance", view="dashboard.view", manage="governance.manage",
             title_label="Decision", statuses=("proposed", "decided", "reversed"), columns=("decided_on", "owner"),
             fields=[F("decided_on", "Date", "date"), F("context", "Context", "area"), F("decision", "What was decided", "area", True),
                     F("owner", "Accountable", "user")], about="Company decisions and why they were made."),
    Register("approval", "Reports and approvals", "governance", view="dashboard.view", manage="governance.manage", open_form=True,
             self_view=True, title_label="Report or request", statuses=("pending", "approved", "rejected"), columns=("kind", "approver", "due"),
             validate=approval_gate,
             fields=[F("kind", "Type", "select", options=("Activity report", "Expense", "Leave", "Purchase", "Other")),
                     F("body", "Details", "area", True), F("approver", "Approver", "user", True), F("due", "Needed by", "date"),
                     F("reply", "Approver's comment", "area")], about="Submit a report or request to a named approver."),
    Register("responsibility", "Responsibility matrix", "governance", view="dashboard.view", manage="governance.manage",
             title_label="Function", statuses=("unassigned", "assigned"), columns=("owner", "deputy", "hours"),
             fields=[F("owner", "Accountable person", "user"), F("deputy", "Deputy", "user"), F("hours", "Protected hours per week", "number"),
                     F("duties", "What this covers", "area")], about="One named owner for each function."),
    Register("kpi", "KPI tracker", "governance", view="governance.manage", manage="governance.manage", self_view=True,
             title_label="Indicator", statuses=("on_track", "at_risk", "off_track"), columns=("level", "target", "current", "owner"),
             compute=target_progress,
             fields=[F("level", "Level", "select", True, LEVEL_OF), F("baseline", "Starting value", "number"),
                     F("target", "Target", "number", True), F("current", "Actual", "number"), F("unit", "Unit"),
                     F("commentary", "Commentary", "area"), F("owner", "Action owner", "user")],
             about="Targets, actuals and commentary."),
    Register("change", "Scope change requests", "governance", view="governance.manage", manage="governance.manage",
             title_label="Change requested", statuses=("proposed", "approved", "deferred", "rejected"), columns=("phase", "budget"),
             validate=change_gate,
             fields=[F("phase", "Phase affected"), F("case", "Business case", "area"), F("budget", "Budget line (₦)", "money"),
                     F("tests", "Acceptance tests", "area"), F("swap", "Work removed or date extended", "area")],
             about="Gate for anything added to the agreed scope."),
    Register("capci", "CapCI definition", "governance", view="governance.manage", manage="governance.manage",
             title_label="Version", statuses=("draft", "signed_off"), validate=capci_gate,
             fields=[F("meaning", "What CapCI means", "area"), F("users", "Who uses it", "area"), F("functions", "Functions", "area"),
                     F("data_held", "Data it holds", "area"), F("tests", "Acceptance tests", "area"), F("phase", "Launch phase"),
                     F("order", "Order of the parts", "area")], about="Management's definition and sign-off."),

    # ----- Public content -----
    Register("article", "Insights and case studies", "content", view="content.manage", manage="content.manage",
             title_label="Title", statuses=("draft", "review", "published"), columns=("kind", "segment", "verifier"), validate=publish_gate,
             fields=[F("kind", "Type", "select", True, ("Insight", "Case study", "Testimonial")),
                     F("segment", "Audience", "select", options=("Public sector", "Large company", "SME", "Development sector", "General")),
                     F("summary", "Summary", "area", True), F("body", "Full text", "area", True),
                     F("consent", "Written client consent is on file", "check"), F("verifier", "Claims verified by", "user")],
             about="Nothing is published without verification, and client stories need consent."),
]
BY_KEY = {r.key: r for r in REGISTERS}
GROUPS = {"planning": "Project planning (APEX_HP)", "people": "People (PRISM_HP)", "compliance": "Data protection",
          "service": "Client service", "governance": "Governance and performance", "content": "Website content"}
