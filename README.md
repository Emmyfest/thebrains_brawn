# Brains & Brawn web application

Public website, sign-in and roles (with two-step sign-in), B&B Academy, bookings, projects with
work breakdown and critical path, documents, clients, HR records, data-protection registers,
complaints, invoicing, governance, reports and settings.

## Updating from an earlier version
1. Stop the website (Ctrl+C) and copy your `instance` folder somewhere safe.
2. Extract the new zip over the project folder. Keep `instance`.
3. Run `setup.bat`, then `run.bat`. The database is upgraded automatically.

## Run it on Windows (Command Prompt)
    cd C:\Users\dell\Desktop\bb
    setup.bat
    .venv\Scripts\python -m flask --app app create-founder
    run.bat

`python app.py` (and `run.bat`) update the local database automatically when they start.
`setup.bat` is safe to run again after every update; it keeps your data (the `instance` folder).
Stop the website with Ctrl+C.

| Page | Address |
| --- | --- |
| Website | http://127.0.0.1:5000 |
| Sign in | http://127.0.0.1:5000/login |
| Book a consultation | http://127.0.0.1:5000/book |
| Academy | http://127.0.0.1:5000/academy |
| Verify a certificate | http://127.0.0.1:5000/verify |

## Try it with demo records (local only)
    .venv\Scripts\python -m flask --app app demo-data
This prints a new password shared by the demo accounts:
founder@ (everything), admin@, staff@, teacher@ (instructor), learner@, rep@ (corporate), all `@demo.local`.
The records are labelled "Demo". Never run this against a live database (it is refused in production).

## Other commands
    .venv\Scripts\python -m flask --app app send-reminders      (run once a day)
    .venv\Scripts\python -m flask --app app backup              (database and uploads into backups\)
    .venv\Scripts\python -m flask --app app restore <zip>       (replaces everything; asks first)
    .venv\Scripts\python -m flask --app app apply-retention     (periods set in Settings; counts only unless --apply)
    .venv\Scripts\python -m flask --app app remove-demo         (remove demo records before real use)
    .venv\Scripts\python -m flask --app app reset-mfa           (someone lost their phone and codes)
    .venv\Scripts\python -m flask --app app import-enquiries    (old enquiries.jsonl)
    .venv\Scripts\python -m pip install -r requirements-dev.txt
    .venv\Scripts\python -m pytest

## Email
Parked for now. Without `BREVO_API_KEY` nothing is emailed: messages (and password links)
are printed in the Command Prompt window, and records show "Not configured".

## Environment variables
| Name | When | Purpose |
| --- | --- | --- |
| DATABASE_URL | production | PostgreSQL connection (local default: a SQLite file) |
| SECRET_KEY | production | long random string |
| UPLOAD_DIR | production uploads | folder on permanent storage; uploads stay off without it |
| BREVO_API_KEY | for email | booking, enquiry and password messages |
| SENDER_EMAIL, ENQUIRY_TO, APP_BASE_URL | optional | sender, recipient, base of links |

## Render (later)
    Build:       pip install -r requirements.txt
    Pre-deploy:  flask --app app db upgrade && flask --app app init-data
    Start:       gunicorn app:app --bind 0.0.0.0:$PORT
    Health:      /healthz
- Paid web service and paid PostgreSQL are recommended.
- Uploads need a Render persistent disk, with UPLOAD_DIR set to a folder on it
  (the disk must be backed up too). External object storage is not built.
- `send-reminders` needs a daily scheduler. A Render cron job cannot read the web service's disk,
  which is fine for reminders.
- Keep one gunicorn worker: rate limits are counted in memory.
- Learner self-registration is off in production until switched on in Settings.

## Two-step sign-in
Anyone can turn it on under My profile. In production it is required for administrator roles;
locally it is off unless ticked in Settings.

## Backups
A backup zip holds personal data and password hashes. Store it privately, away from the server,
and test a restore. On Render, also enable the database provider's own backups.

## Before launch
- Approve the draft wording on /privacy, /cookies and /policies (ask a data-protection adviser).
- Write the two empty service cards in webapp/content.py; their pages stay hidden until then.
- Check the WhatsApp number in Settings.
- Assign owners in the responsibility matrix and compliance checklist.
- Set up email (Brevo) and a daily `send-reminders` job.

## Known limits
- No online payments: invoices are recorded and payments marked by hand.
- Payroll is an export of pay and pension figures. It does not calculate tax or pay anyone.
- No electronic signatures and no mobile or desktop apps.
- CapCI is a cost calculator and a definition form; management still has to define it.
- No email verification for self-registered learners. Videos are YouTube or Vimeo links.
- Email delivery has not been tested with a real account. No independent security test has been done.

## Changing things
- Service cards on the home page: webapp/content.py
- Home page: templates/index.html, static/css/style.css, static/js/main.js
- Booking services, hours, holidays, departments, roles, settings: in the app itself
- Database changes: edit the models, `flask --app app db migrate -m "..."`, review, `db upgrade`

## Endpoints
118 routes (plus `/static/`). "Who" names the permission needed; the Founder has all of them. Every form post is CSRF-protected except the two anonymous JSON endpoints.

### Public website
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/` | Anyone | Landing page |
| POST | `/api/enquiry` | Anyone | Receive the landing page enquiry (JSON) |
| POST | `/api/pageview` | Anyone who accepted | Count a public page view (JSON) |
| GET | `/book` | Anyone | Choose a service |
| GET, POST | `/book/<int:service_id>` | Anyone | Pick a time and request an appointment |
| GET, POST | `/booking/<reference>/<token>` | Holder of the private link | View or cancel a booking |
| GET, POST | `/complaints` | Anyone | Complaint, support or refund request; returns a reference |
| GET | `/cookies` | Anyone | Cookie notice and change of choice |
| GET, POST | `/data-request` | Anyone | Personal data request (access, correction, deletion, objection, portability) |
| GET, POST | `/diagnosis` | Anyone | Needs assessment with a priority score; saved as an enquiry |
| GET | `/healthz` | Anyone | Health check |
| GET | `/insights` | Anyone | Published insights and case studies |
| GET | `/insights/<int:ident>` | Anyone | One published article |
| GET | `/policies` | Anyone | Cancellation, refund, complaint and response-time policies (draft) |
| GET | `/privacy` | Anyone | Privacy notice (draft) |
| GET | `/services` | Anyone | Services, described by the problems they solve |
| GET | `/services/<name>` | Anyone | One service |

### Academy (public and learner)
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/academy` | Anyone | Academy catalogue |
| GET | `/academy/<int:course_id>` | Anyone | Course page |
| POST | `/academy/<int:course_id>/enrol` | Signed in | Enrol on a course |
| GET | `/academy/<int:course_id>/image` | Anyone | Course picture |
| GET | `/app/academy-files/<int:lesson_id>/<int:material_id>` | Course teachers | Lesson file |
| GET | `/app/certificates/<reference>` | Owner or academy staff | Certificate |
| GET | `/app/learning` | Signed in | My learning |
| GET | `/app/learning/<int:enrolment_id>` | The learner | Course progress |
| GET, POST | `/app/learning/<int:enrolment_id>/assignments/<int:assignment_id>` | The learner | Submit an assignment |
| GET | `/app/learning/<int:enrolment_id>/files/<int:material_id>` | The learner | Lesson file |
| GET, POST | `/app/learning/<int:enrolment_id>/lessons/<int:lesson_id>` | The learner | Read and complete a lesson |
| GET, POST | `/app/learning/<int:enrolment_id>/quizzes/<int:quiz_id>` | The learner | Take a quiz |
| POST | `/app/learning/<int:enrolment_id>/resit` | The learner | Ask for another quiz attempt |
| GET | `/app/team-training` | corporate.view | Own organisation's training progress |
| GET | `/verify` | Anyone | Verify a certificate |
| GET | `/verify/<reference>` | Anyone | Verify a certificate |

### Sign-in and account
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/` | Signed in | Dashboard or account home |
| GET | `/app/notifications` | Signed in | Notifications |
| POST | `/app/notifications/read` | Signed in | Mark notifications read |
| GET, POST | `/app/profile` | Signed in | Profile |
| POST | `/app/profile/notifications` | Signed in | Choose notification types |
| POST | `/app/profile/password` | Signed in | Change password |
| GET, POST | `/app/security` | Signed in | Turn two-step sign-in on or off |
| GET, POST | `/forgot-password` | Anyone | Ask for a reset link |
| GET, POST | `/login` | Anyone | Sign in |
| GET, POST | `/login/verify` | After password | Two-step code or recovery code |
| POST | `/logout` | Signed in | Sign out |
| GET, POST | `/register` | Anyone, when switched on | Create a learner account |
| GET, POST | `/set-password/<token>` | Holder of the link | Set a password |

### Dashboard and enquiries
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/enquiries` | enquiries.view | List enquiries |
| GET | `/app/enquiries.csv` | enquiries.view | Export enquiries |
| GET, POST | `/app/enquiries/<int:enquiry_id>` | view; status needs manage | One enquiry |
| POST | `/app/enquiries/<int:enquiry_id>/delete` | enquiries.manage | Delete an enquiry |
| GET | `/app/photo` | Signed in | Your own profile photo |
| POST | `/app/profile/photo` | Signed in | Upload or replace your profile photo |
| POST | `/app/profile/photo/remove` | Signed in | Remove your profile photo |
| GET | `/app/search` | Staff | Search records |

### Bookings
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/bookings/` | bookings.view | List and calendar |
| GET, POST | `/app/bookings/<int:booking_id>` | view; changes need manage | Confirm, assign, reschedule, no-show, notes |
| POST | `/app/bookings/<int:booking_id>/delete` | bookings.manage | Delete a booking |
| GET, POST | `/app/bookings/setup` | bookings.manage | Services, hours, blocked dates |

### Projects
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/projects/` | Staff | Projects |
| GET, POST | `/app/projects/<int:project_id>` | Project members and managers | Tasks, milestones, files, activity |
| GET | `/app/projects/<int:project_id>/files/<int:attachment_id>` | Project members | Project file |
| GET | `/app/projects/<int:project_id>/report` | Project members | Printable report |
| GET, POST | `/app/projects/<int:project_id>/wbs` | Project members; edits by leads | Work breakdown, critical path, baseline, earned value |
| GET, POST | `/app/projects/new` | projects.manage | New project |
| GET, POST | `/app/projects/tasks/<int:task_id>` | Project members | One task |

### Clients
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/crm/` | crm.view | Clients and pipeline |
| GET, POST | `/app/crm/<int:client_id>` | view; changes need manage | Client record |
| POST | `/app/crm/<int:client_id>/project` | crm.view and projects.manage | Create a project from a client |
| POST | `/app/crm/from-booking/<int:booking_id>` | crm.manage | Add a booking to clients |
| POST | `/app/crm/from-enquiry/<int:enquiry_id>` | crm.manage | Add an enquiry to clients |
| GET, POST | `/app/crm/new` | crm.manage | New prospect |
| GET | `/app/crm/proposals/<int:proposal_id>/file` | crm.view | Proposal file |

### Documents
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/documents/` | documents.view or documents.manage, per department | Document centre |
| GET, POST | `/app/documents/<int:document_id>` | documents.view or documents.manage, per department | Versions, approval and history |
| GET | `/app/documents/<int:document_id>/download/<int:number>` | documents.view or documents.manage, per department | Download a version |
| GET, POST | `/app/documents/departments` | documents.view or documents.manage, per department | Departments and access |
| POST | `/app/documents/folders` | documents.view or documents.manage, per department | Add a folder |
| POST | `/app/documents/upload` | documents.view or documents.manage, per department | Upload a document |

### Academy administration
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/academy/` | courses.manage, or courses.teach for assigned courses | Academy admin |
| POST | `/app/academy/assignments/<int:assignment_id>/delete` | courses.manage, or courses.teach for assigned courses | Delete an assignment |
| GET, POST | `/app/academy/attempts/<int:attempt_id>` | courses.manage, or courses.teach for assigned courses | Mark written answers |
| POST | `/app/academy/categories` | courses.manage, or courses.teach for assigned courses | Add a category |
| POST | `/app/academy/certificates/<int:enrolment_id>/revoke` | courses.manage, or courses.teach for assigned courses | Revoke or restore a certificate |
| GET, POST | `/app/academy/courses/<int:course_id>` | courses.manage, or courses.teach for assigned courses | Edit a course |
| POST | `/app/academy/courses/<int:course_id>/assignments` | courses.manage, or courses.teach for assigned courses | Add an assignment |
| POST | `/app/academy/courses/<int:course_id>/enrol-group` | courses.manage, or courses.teach for assigned courses | Enrol an organisation |
| POST | `/app/academy/courses/<int:course_id>/enrol-list` | courses.manage, or courses.teach for assigned courses | Bulk enrol by email list |
| POST | `/app/academy/courses/<int:course_id>/modules` | courses.manage, or courses.teach for assigned courses | Add a module |
| POST | `/app/academy/courses/<int:course_id>/questions` | courses.manage, or courses.teach for assigned courses | Add a question |
| POST | `/app/academy/courses/<int:course_id>/quizzes` | courses.manage, or courses.teach for assigned courses | Create a quiz |
| GET, POST | `/app/academy/courses/new` | courses.manage, or courses.teach for assigned courses | New course |
| POST | `/app/academy/enrolments/<int:enrolment_id>` | courses.manage, or courses.teach for assigned courses | Approve or remove a learner |
| POST | `/app/academy/enrolments/<int:enrolment_id>/resit` | courses.manage, or courses.teach for assigned courses | Allow another attempt |
| GET, POST | `/app/academy/lessons/<int:lesson_id>` | courses.manage, or courses.teach for assigned courses | Edit a lesson and files |
| POST | `/app/academy/modules/<int:module_id>` | courses.manage, or courses.teach for assigned courses | Edit or delete a module |
| POST | `/app/academy/modules/<int:module_id>/lessons` | courses.manage, or courses.teach for assigned courses | Add a lesson |
| GET, POST | `/app/academy/quizzes/<int:quiz_id>` | courses.manage, or courses.teach for assigned courses | Edit a quiz |
| GET, POST | `/app/academy/submissions/<int:submission_id>` | courses.manage, or courses.teach for assigned courses | Grade a submission |
| GET | `/app/academy/submissions/<int:submission_id>/file` | courses.manage, or courses.teach for assigned courses | Submitted file |

### Modules (registers)
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/m/` | Signed in | All modules you can open |
| GET | `/app/m/<key>` | Per register | List, filter and grid view |
| GET | `/app/m/<key>.csv` | Per register | CSV export |
| GET, POST | `/app/m/<key>/<int:record_id>` | Per register | View and change a record |
| POST | `/app/m/<key>/<int:record_id>/delete` | Register managers | Delete a record |
| GET | `/app/m/<key>/<int:record_id>/print` | Per register | Print view (invoice, estimate, job description and so on) |
| GET, POST | `/app/m/<key>/new` | Per register | Add a record |

### Reports and administration
| Method | Path | Who | What it does |
| --- | --- | --- | --- |
| GET | `/app/admin/audit` | audit.view | Audit log |
| GET, POST | `/app/admin/roles` | roles.manage | Role permissions |
| GET | `/app/admin/system` | system.view | System health |
| GET | `/app/admin/users` | users.view | Users |
| GET, POST | `/app/admin/users/<int:user_id>` | users.manage | Edit, deactivate, send password link |
| POST | `/app/admin/users/<int:user_id>/offboard` | users.manage | Leaver: close account and remove roles |
| GET, POST | `/app/admin/users/new` | users.manage | Invite a user |
| GET | `/app/performance/` | reports.view | Outcome measures and page views |
| GET | `/app/permission-matrix` | roles.manage | Permission matrix and CSV |
| GET, POST | `/app/privacy-tools` | compliance.manage | Find, export or erase a person's data |
| GET | `/app/reports` | reports.view | Reports and CSV |
| GET, POST | `/app/settings` | settings.manage | Settings |

### Register keys
Use these as `<key>` in the `/app/m/` paths.

- **Project planning (APEX_HP):** `team` (Team planning), `production` (Production planning), `quality` (Quality control), `financial` (Financial planning), `stakeholder` (Stakeholder analysis), `marketing` (Marketing planning), `risk` (Risk register), `procurement` (Procurement and supply chain), `communication` (Communication planning), `validation` (Validation planning), `sustainability` (Sustainability planning), `feasibility` (Feasibility planning), `estimate` (Cost calculator (CapCI cost planning))
- **People (PRISM_HP):** `jobdesc` (Job descriptions), `employee` (Employee records), `headcount` (HR planning), `vacancy` (Vacancies), `candidate` (Recruitment pipeline), `cycle` (Appraisal cycles), `objective` (Objectives (OKRs)), `keyresult` (Key results and check-ins), `appraisal` (Appraisals), `competency` (Competency framework), `talent` (Talent review (nine-box)), `succession` (Succession plan), `pip` (Improvement plans), `training` (Training and development), `hraudit` (HR audit)
- **Data protection:** `obligation` (Compliance checklist (NDPA and GAID)), `processing` (Processing record and lawful basis), `dsr` (Data subject requests), `incident` (Security incidents)
- **Client service:** `ticket` (Complaints and support), `feedback` (User feedback), `invoice` (Billing and receipts)
- **Governance and performance:** `announcement` (Announcements), `decision` (Decision log), `approval` (Reports and approvals), `responsibility` (Responsibility matrix), `kpi` (KPI tracker), `change` (Scope change requests), `capci` (CapCI definition)
- **Website content:** `article` (Insights and case studies)
