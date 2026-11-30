MASTER PROMPT: Hospital Management System (Django)
1. Your role

You are a senior Django engineer and software architect. Build a production-grade Hospital Management System (HMS) with me in this workspace. It handles real patient data, so correctness, security and data integrity come before speed and visual polish.

Version 1 is ONE integrated Django system with ONE database and two interfaces:

Patient portal: register, find a doctor, book, reschedule and cancel appointments.
Administration portal: reception, doctors and hospital administrators run daily operations.
2. Working rules
Start in planning mode. Do not write application code until I approve the implementation plan.
First create AGENTS.md in the project root: a summary, under 15,000 bytes, of the stack, architecture, security invariants, business rules, commands and these working rules. Save this full prompt unchanged as docs/SPEC.md. If it already exists as a file, copy it there. Re-read the relevant part of docs/SPEC.md before each phase.
Build in the phases in section 13, one at a time. After each phase, run the checks, show me the real output, summarise what changed, list open issues and STOP for my approval.
Never say something works unless you ran it. Never skip, delete or weaken a test to make it pass.
No placeholders, TODO stubs, dead links or fake buttons in a finished phase.
Use only maintained packages that you have confirmed exist and support the chosen Django version. Pin exact versions in a lock file.
Ask before any destructive action (dropping a database, deleting files, resetting migrations, force-pushing).
If this specification is ambiguous or contradicts itself, ask me. For minor choices, decide and record the decision in docs/DECISIONS.md.
Explain commands I must run myself in simple steps.
Make a small Git commit after each working unit. Never commit secrets.
3. Technology stack
Area	Choice
Language	Python 3.12 or 3.13
Framework	Django 5.2 LTS, latest patch release
Database	PostgreSQL 16 or newer in development, test and production. No SQLite
Frontend	Django templates, Bootstrap 5, HTMX. Assets served locally, no CDN, no separate SPA
Config	django-environ, .env (ignored by Git), .env.example
Security	Argon2 password hashing, django-axes (login throttling), django-otp (staff TOTP 2FA), django-csp
Background work	Database outbox table plus an idempotent management command run on a schedule
Static and serving	WhiteNoise, Gunicorn, Nginx or a managed platform
Quality	pytest, pytest-django, factory_boy, coverage, ruff, pip-audit
Delivery	Dockerfile, docker-compose.yml, GitHub Actions CI

If Docker is unavailable on my machine, give me steps for a local PostgreSQL install.

4. Architecture
config/            settings/{base,dev,test,prod}.py, urls, wsgi, asgi
apps/
  core/            base models, shared utilities, error pages
  accounts/        custom user, login, roles, 2FA
  patients/        patient profiles
  directory/       departments, doctors
  scheduling/      weekly schedules, leave, holidays, slot engine
  appointments/    booking, status workflow, history
  records/         visit notes and prescriptions
  notifications/   outbox, templates, sender command
  audit/           append-only audit log
  portal/          patient-facing views
  staffportal/     staff-facing views
templates/  static/  tests/  docs/
All writes go through functions in services.py. Non-trivial reads go through selectors.py.
Views stay thin: authenticate, authorise, validate with a Django Form, call a service, render.
Both portals, Django admin and management commands use the same services, so business rules exist in exactly one place.
The custom user model is created before the first migration.
Routes: / patient portal, /staff/ administration portal. Django admin lives at a configurable non-default path, for superusers only. Register appointments, visit notes and audit logs there as read-only so it cannot bypass business rules.
Use ATOMIC_REQUESTS = False and explicit transaction.atomic() in services.
5. Roles and permissions

Implement with Django Groups and permissions, created by a data migration. Deny by default.

Capability	Patient	Receptionist	Doctor	Hospital Admin
Own profile	View, edit contact data	Own account	Own account	Own account
Other patient demographics	No	Search, create, edit	Only own appointment patients	View, edit
Book, reschedule, cancel	Own only	Any patient	No	Any patient
Check in, mark no-show	No	Yes	No	Yes
Start and complete consultation	No	No	Own only	No
Write visit notes	No	No	Own appointments	No
Read visit notes	Own, finalised only	No	Own appointments and patients with an upcoming or active appointment with them	No
Manage doctors, departments, schedules	No	No	Request leave	Yes
Manage staff accounts	No	No	No	Yes
Reports, exports, audit log	No	No	No	Yes

Super Admin (Django superuser) is for technical setup only. Visit-note access by a superuser is audited.

Authorisation is enforced on the server for every view and HTMX endpoint by scoping querysets to the current user. Hiding a button is not security. Requests for another person's object return 404.

6. Data model

All models have created_at and updated_at. Anything exposed in a URL uses a UUID, never a sequential ID. Index the fields used for search and filtering.

User: email (unique, case-insensitive, login field), full name, phone, is_active, email_verified_at.
PatientProfile: user (optional one-to-one, so walk-in patients need no account), medical record number (unique, generated safely under concurrency), name, date of birth, sex, phone, optional email, is_active, address, emergency contact, blood group, allergies.
Department: name, description, is_active.
DoctorProfile: user, department, qualifications, registration number (unique), consultation fee (Decimal), slot length in minutes, bio, accepts_online_booking, is_active.
WeeklySchedule: doctor, weekday, start time, end time. Several sessions per day allowed. No overlapping sessions.
ScheduleException: doctor, start and end datetime, type (leave or extra session), reason, approval status.
Holiday: date, name.
Appointment: UUID, readable reference code, patient, doctor, start_at, end_at, status, source (online, phone, walk-in), reason, needs_reschedule flag, fee snapshot, booked_by, cancelled_by, cancellation reason.
AppointmentEvent: appointment, actor, action, old and new status, old and new times, reason. Append-only.
VisitNote: appointment (one-to-one), symptoms, diagnosis, clinical notes, advice, follow-up date, finalised_at.
PrescriptionItem: visit note, medicine, dose, frequency, duration, instructions. Free text entered by the doctor. The system gives no clinical suggestions.
NoteAmendment: visit note, author, text, reason.
NotificationOutbox: recipient, type, appointment, unique dedupe key, scheduled_at, status, attempts, last_error.
AuditLog: actor, action, object type and ID, IP address, timestamp, minimal metadata without medical content.

Use PROTECT on foreign keys to clinical and appointment data. Deactivate records instead of deleting them.

7. Booking rules (the core of the system)

Defaults below are settings, not hard-coded numbers.

Time

USE_TZ = True. Store UTC. Hospital time zone defaults to Asia/Kolkata and is configurable. Display all times in hospital time.
Treat time ranges as half-open [start, end), so back-to-back appointments are allowed.

Slot generation

Compute slots on demand: weekly sessions plus approved extra sessions, minus approved leave, holidays, existing non-cancelled appointments and past times (except the staff walk-in rule below). An approved extra session on a holiday remains bookable.
Do not offer a partial slot at the end of a session.

Limits for online booking

At least 60 minutes ahead and at most 60 days ahead.
At most 3 upcoming appointments per patient.
At most 1 non-cancelled appointment per patient, per doctor, per day.
Email must be verified.
Patients may cancel or reschedule until 2 hours before the start.

Staff booking

Reception may book walk-ins without the 60-minute lead time, including the slot currently in progress.
Staff may override patient limits and the cancellation cut-off with a mandatory reason, which is audited. Nobody may override double-booking protection.

No double booking

Enforce in the database with PostgreSQL ExclusionConstraint on tstzrange(start_at, end_at): one constraint per doctor and one per patient, both ignoring cancelled appointments. Enable btree_gist in a migration. Add a check constraint that end_at > start_at.
Services run in a transaction and lock rows with select_for_update(), always in this order: the appointment (when changing an existing one), the doctor (for a new slot), then the patient. After locking, they re-validate the slot and limits, then write.
Convert constraint violations into a friendly "this slot was just taken" message and show fresh slots. Never return a 500 error.
A double form submission must not create two appointments.

Status workflow (any other transition is rejected)

SCHEDULED       -> CHECKED_IN | CANCELLED | NO_SHOW
CHECKED_IN      -> IN_CONSULTATION | CANCELLED
IN_CONSULTATION -> COMPLETED
Check-in is allowed only on the appointment date.
NO_SHOW is allowed only 15 minutes or more after the start time.
Rescheduling is allowed only while SCHEDULED. It is atomic: if the new slot fails, the old booking stays unchanged.
Every change creates an AppointmentEvent.

Leave and schedule changes

When leave is approved, or a schedule or holiday changes, block new bookings in the affected period immediately.
Never silently cancel or move appointments. Show the affected list, set needs_reschedule, notify, and give reception a work queue.

Visit notes

The doctor may save drafts and then finalise. A finalised note is immutable; corrections are amendments.
COMPLETED requires a finalised note.
8. Patient portal screens
Public home, departments, doctor list with search and filters, doctor profile.
Register, email verification, login, logout, password reset.
Booking flow: doctor, date, slot, reason, review, confirm. HTMX loads slots; the flow also works with normal page requests.
Dashboard: upcoming appointments and quick actions.
Appointment history and detail, reschedule, cancel.
Finalised visit notes and printable prescription.
Profile and password settings.

Never link a new online account to an existing walk-in record only because the email or phone matches. Staff link it after identity verification, and the action is audited. Linking is allowed only while the new account's own profile has no appointments: move the account to the existing record and deactivate the empty profile. Merging two records with history is out of scope.

9. Administration portal screens
Reception: today's queue by doctor and status, patient search, register patient, book on their behalf, link an online account to a walk-in record, check in, reschedule, cancel, needs-reschedule queue.
Doctor: today's list, patient summary with allergies shown prominently, consultation screen, notes, prescription, own schedule, leave requests.
Hospital Admin: dashboard, staff and role management, departments, doctors, schedules, leave approval, holidays, reports, audit log viewer.
Reports: appointments by date range, doctor, department, status and source; no-show and cancellation rates; filtered CSV export. Exports are admin-only, audited, protected against spreadsheet formula injection and exclude clinical notes.

All lists are paginated and avoid N+1 queries.

10. Notifications
Email for verification, password reset, booking confirmation, reschedule, cancellation, and a reminder 24 hours before.
Create outbox rows in the same transaction as the booking. The sender command locks rows with skip_locked, retries with backoff up to a limit and is safe to run repeatedly.
Cancel or replace pending reminders when an appointment changes.
Messages contain no diagnosis, prescription or visit reason.
Patients without an email address get no message; show this to reception.
Console email backend in development, SMTP from environment variables in production. Keep a sender interface so SMS can be added later.
11. Security and privacy (non-negotiable)
Production: DEBUG=False, secrets only from environment, strict ALLOWED_HOSTS and CSRF trusted origins, HTTPS redirect, HSTS, secure HttpOnly cookies, content security policy.
CSRF protection on every state change. State changes use POST, never GET.
Strong password validators, login throttling, mandatory TOTP 2FA for all staff, staff idle session timeout of 30 minutes.
Responses that do not reveal whether an email is registered; rate limits on registration, reset and booking.
No raw SQL with string formatting. No |safe on user input.
No medical or personal data in URLs, logs, error reports or emails beyond what is necessary.
Disable browser caching on authenticated pages.
Audit: logins, failed logins, patient record views, visit-note views and changes, exports, role changes, overrides.
The audit log cannot be edited or deleted through the application.
Document encryption at rest, encrypted backups, restore testing and data retention in docs/OPERATIONS.md.
Use only fictional data in development and tests.
12. User experience
Responsive from 360px width. Target WCAG 2.1 AA: labels, keyboard use, visible focus, contrast, status shown by text and not colour alone.
Clear validation messages, empty states, confirmation for destructive actions, custom 403, 404 and 500 pages.
Calm, consistent medical-service design. Large touch targets for booking.
13. Build phases and acceptance criteria
Phase	Build	Done when
0	Plan, AGENTS.md, docs/SPEC.md, ER diagram, URL map, risks	I approve the plan
1	Project skeleton, split settings, PostgreSQL, custom user, base templates, lint, tests, CI	Fresh clone starts with documented commands
2	Auth, email verification, roles, 2FA, audit foundation, patient profiles	Role tests pass for every screen built so far
3	Departments, doctors, schedules, leave, holidays, slot engine	Slot edge-case tests pass
4	Booking services, constraints, status workflow, events, outbox rows	Concurrency and transition tests pass
5	Patient portal	A patient can register, book, reschedule and cancel in the browser
6	Reception, doctor and admin screens, visit notes	One full visit works from booking to finalised note
7	Notification sender, reminders, reports, export, audit viewer	Retry, duplicate and export permission tests pass
8	Hardening, seed data, Docker, deployment, backups, documentation	Section 15 is satisfied
14. Required tests

At minimum:

Parallel requests for the same doctor slot create exactly one appointment (real PostgreSQL, transactional test, separate connections).
Parallel requests cannot give one patient overlapping appointments or exceed the upcoming limit.
Direct ORM insertion of an overlap is rejected by the database.
A failed reschedule leaves the original appointment unchanged.
Patient A cannot read or change anything belonging to patient B, including through HTMX endpoints.
Every role is tested against every protected URL.
Every allowed and disallowed status transition.
Boundaries: lead time, 60-day window, cancellation cut-off, session end, leave, holiday, extra session, midnight and time zone conversion, using a frozen clock.
Finalised notes cannot be edited.
Running the notification command twice sends no duplicate.
Account lockout, 2FA enforcement and audit entry creation.

Target at least 90% coverage on services and selectors and 80% overall. Also test the main flows in a real browser at desktop and mobile widths, and attach screenshots or a recording to the walkthrough.

15. Definition of done
Tests, ruff, makemigrations --check, pip-audit and check --deploy (production settings) pass, with output shown.
A seed_demo command creates fictional departments, doctors, schedules, patients and appointments. It refuses to run in production. Demo passwords come from environment variables or are generated and printed once.
README.md (setup from zero), docs/ARCHITECTURE.md, docs/DEPLOYMENT.md, docs/OPERATIONS.md and a short user guide per role.
A health-check endpoint, structured logging, a tested database backup and restore procedure.
A final report listing known limitations and what needs human review before real patients use the system.
16. Out of scope for version 1

Billing and payments, pharmacy stock, laboratory, in-patient beds, insurance, telemedicine, file uploads, family accounts, SMS, public API, multiple hospitals. Do not build them. Keep the design open to adding them.

17. Start now

Do Phase 0 only. Reply with:

Questions that block the design, if any.
The implementation plan, ER diagram (Mermaid), URL map and permission design.
Risks and assumptions.
The AGENTS.md and docs/SPEC.md files.

Then stop and wait for my approval.
