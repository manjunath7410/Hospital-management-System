# AGENTS.md — Hospital Management System

**Version:** 0.1 (Phase 0)  
**Last updated:** 2026-11-30  
**Spec:** docs/SPEC.md

---

## 1. Project Summary

A production-grade Hospital Management System (HMS) built with Django 5.2 LTS. It handles real patient data across two interfaces:

- **Patient portal** (`/`): self-registration, doctor discovery, appointment booking/rescheduling/cancellation, visit note access.
- **Administration portal** (`/staff/`): reception, doctor, and hospital-admin operations.

One Django project, one PostgreSQL database, one set of business services shared by both portals.

---

## 2. Technology Stack

| Area | Choice |
|---|---|
| Language | Python 3.12+ |
| Framework | Django 5.2 LTS (latest patch) |
| Database | PostgreSQL 16+ (all environments, no SQLite) |
| Frontend | Django templates + Bootstrap 5 + HTMX |
| Config | django-environ, `.env` (git-ignored), `.env.example` |
| Passwords | Argon2 (django[argon2]) |
| Login throttle | django-axes |
| Staff 2FA | django-otp (TOTP) |
| CSP | django-csp |
| Background work | DB outbox + idempotent management command |
| Static files | WhiteNoise |
| App server | Gunicorn |
| Quality | pytest, pytest-django, factory_boy, coverage, ruff, pip-audit |
| Delivery | Dockerfile, docker-compose.yml, GitHub Actions CI |

---

## 3. Repository Layout

```
config/
  settings/
    base.py         # shared settings
    dev.py          # DEBUG=True, console email, local DB
    test.py         # test-specific overrides
    prod.py         # production hardening
  urls.py
  wsgi.py
  asgi.py

apps/
  core/             # BaseModel, shared utils, error pages
  accounts/         # CustomUser, login, roles, 2FA
  patients/         # PatientProfile, MRN generation
  directory/        # Department, DoctorProfile
  scheduling/       # WeeklySchedule, ScheduleException, Holiday, slot engine
  appointments/     # Appointment, AppointmentEvent, booking rules
  records/          # VisitNote, PrescriptionItem, NoteAmendment
  notifications/    # NotificationOutbox, sender command
  audit/            # AuditLog (append-only)
  portal/           # Patient-facing views
  staffportal/      # Staff-facing views

templates/
static/
tests/
docs/
```

---

## 4. Architecture Invariants (never violate these)

1. **Services layer**: every write to the database goes through a function in `services.py`. No view, management command, or Django admin action bypasses this.
2. **Selectors layer**: non-trivial reads go through `selectors.py`.
3. **Thin views**: authenticate → authorise → validate form → call service → render. Zero business logic in views.
4. **UUID in URLs**: every object exposed in a URL uses `uuid` (never sequential PK).
5. **Queryset scoping**: every view and HTMX endpoint scopes querysets to the current user. A request for another person's object returns 404.
6. **ATOMIC_REQUESTS = False**: use explicit `transaction.atomic()` inside services.
7. **Custom user first**: the custom user model is created before any migration.
8. **Soft deletes**: deactivate records; never hard-delete clinical or appointment data.
9. **PROTECT FKs**: foreign keys to clinical and appointment data use `on_delete=PROTECT`.

---

## 5. Security Invariants (non-negotiable)

- `DEBUG=False` in production; secrets only from environment variables.
- Strict `ALLOWED_HOSTS`, CSRF trusted origins, HTTPS redirect, HSTS.
- Secure, HttpOnly, SameSite cookies.
- Content Security Policy via django-csp.
- CSRF protection on every state-changing request; state changes use POST only.
- Argon2 password hashing; strong password validators.
- Login throttling (django-axes); mandatory TOTP 2FA for all staff.
- Staff idle session timeout: 30 minutes.
- Responses never reveal whether an email is registered.
- Rate limits on registration, password reset, and booking.
- No raw SQL with string formatting; no `|safe` on user input.
- No medical or personal data in URLs, logs, or error reports.
- Disable browser caching on authenticated pages.
- Audit log is append-only; it cannot be edited or deleted through the application.
- Superuser access to visit notes is audited.

---

## 6. Business Rules (enforced in services, not views)

### Booking rules

| Rule | Value (configurable in settings) |
|---|---|
| Minimum lead time (online) | 60 minutes |
| Maximum booking window (online) | 60 days |
| Max upcoming appointments per patient | 3 |
| Max non-cancelled appointments per patient per doctor per day | 1 |
| Cancellation / reschedule cut-off | 2 hours before start |
| Staff walk-in lead time | 0 (slot currently in progress allowed) |
| No-show allowed from | 15 minutes after start |

### Slot generation (on-demand)

```
available = weekly_sessions ∪ approved_extra_sessions
           \ approved_leave
           \ holidays             (unless extra session overrides)
           \ existing_non_cancelled_appointments
           \ past_time            (except staff walk-in)
```

Slots are half-open `[start, end)`. Partial slots at session end are dropped.

### Double-booking protection

- PostgreSQL `ExclusionConstraint` on `tstzrange(start_at, end_at)` per doctor and per patient, excluding cancelled appointments.
- Services lock rows with `select_for_update()` in fixed order: existing appointment → doctor → patient.
- Constraint violation → friendly message + fresh slot list; never 500.

### Status workflow

```
SCHEDULED  →  CHECKED_IN  |  CANCELLED  |  NO_SHOW
CHECKED_IN  →  IN_CONSULTATION  |  CANCELLED
IN_CONSULTATION  →  COMPLETED
```

- Check-in: appointment date only.
- NO_SHOW: ≥ 15 minutes after start.
- COMPLETED: requires a finalised VisitNote.
- Every transition creates an AppointmentEvent.

### Visit notes

- Doctor may save drafts; finalised notes are immutable.
- Corrections use NoteAmendment.
- COMPLETED status requires a finalised note.

### Leave and schedule changes

- Approval of leave or change to schedule/holiday blocks new bookings immediately.
- Existing affected appointments are never silently moved. Set `needs_reschedule` flag, notify, add to reception work queue.

### Account linking

- Never auto-link an online account to a walk-in record by matching email/phone.
- Staff link manually after identity verification; action is audited.
- Linking allowed only when the online account's profile has no appointments.

---

## 7. Roles and Permissions

Groups created by data migration. Deny by default.

| Capability | Patient | Receptionist | Doctor | Hospital Admin |
|---|---|---|---|---|
| Own profile | View, edit contact | Own account | Own account | Own account |
| Other patient demographics | No | Search, create, edit | Only own appointment patients | View, edit |
| Book / reschedule / cancel | Own only | Any patient | No | Any patient |
| Check-in, no-show | No | Yes | No | Yes |
| Start / complete consultation | No | No | Own only | No |
| Write visit notes | No | No | Own appointments | No |
| Read visit notes | Own (finalised) | No | Own + upcoming/active appts | No |
| Manage doctors, depts, schedules | No | No | Request leave | Yes |
| Manage staff accounts | No | No | No | Yes |
| Reports, exports, audit log | No | No | No | Yes |

---

## 8. Data Model Summary

All models inherit a `BaseModel` with `id` (UUID PK), `created_at`, `updated_at`.

| Model | Key fields |
|---|---|
| `User` | email (unique, case-insensitive login), full_name, phone, is_active, email_verified_at |
| `PatientProfile` | user (optional 1-1), mrn (unique), name, dob, sex, phone, email, is_active, address, emergency_contact, blood_group, allergies |
| `Department` | name, description, is_active |
| `DoctorProfile` | user, department, qualifications, reg_number (unique), consultation_fee (Decimal), slot_length_minutes, bio, accepts_online_booking, is_active |
| `WeeklySchedule` | doctor, weekday, start_time, end_time (no overlapping sessions) |
| `ScheduleException` | doctor, start_dt, end_dt, type (leave/extra), reason, approval_status |
| `Holiday` | date, name |
| `Appointment` | uuid PK, ref_code (readable), patient, doctor, start_at, end_at, status, source, reason, needs_reschedule, fee_snapshot, booked_by, cancelled_by, cancel_reason |
| `AppointmentEvent` | appointment, actor, action, old/new status, old/new times, reason (append-only) |
| `VisitNote` | appointment (1-1), symptoms, diagnosis, clinical_notes, advice, follow_up_date, finalised_at |
| `PrescriptionItem` | visit_note, medicine, dose, frequency, duration, instructions |
| `NoteAmendment` | visit_note, author, text, reason |
| `NotificationOutbox` | recipient, type, appointment, dedupe_key (unique), scheduled_at, status, attempts, last_error |
| `AuditLog` | actor, action, object_type, object_id, ip, timestamp, metadata (no medical content) |

---

## 9. Time Handling

- `USE_TZ = True`; store UTC everywhere.
- Hospital timezone: `Asia/Kolkata` (configurable via `HOSPITAL_TIMEZONE` setting).
- Display always in hospital timezone.
- All time-range logic uses half-open `[start, end)` intervals.

---

## 10. Notifications

Triggered events: email verification, password reset, booking confirmation, reschedule, cancellation, 24-hour reminder.

- Outbox rows created in same transaction as the booking change.
- Sender command: `python manage.py send_notifications` — uses `select_for_update(skip_locked=True)`, retries with backoff, idempotent.
- Pending reminders are cancelled/replaced when an appointment changes.
- Messages contain no diagnosis, prescription text, or visit reason.
- Console backend in dev; SMTP from environment in production.
- Interface designed for future SMS adapter.

---

## 11. Key Commands

```bash
# Initial setup
cp .env.example .env               # fill in values
pip install -e ".[dev]"
python manage.py migrate
python manage.py createsuperuser
python manage.py create_groups     # data migration, but can be re-run safely
python manage.py seed_demo         # fictional data only; refuses in production

# Development server
python manage.py runserver

# Tests
pytest --cov=apps --cov-report=term-missing

# Lint
ruff check .
ruff format --check .

# Security audit
pip-audit

# Production checks
python manage.py check --deploy --settings=config.settings.prod

# Notifications
python manage.py send_notifications   # run on a schedule (cron / scheduler)

# Migrations check
python manage.py makemigrations --check
```

---

## 12. Working Rules for AI Agents

1. **Plan first**: do not write application code until the plan is approved.
2. **Re-read `docs/SPEC.md`** (the relevant section) before starting each phase.
3. **Build phases one at a time**: run all checks, show real output, summarise, list open issues, then stop.
4. **Never claim something works** without running it.
5. **Never skip, delete, or weaken a test** to make it pass.
6. **No placeholders, TODO stubs, or dead links** in a finished phase.
7. **Only use maintained packages** confirmed to exist for the chosen Django version.
8. **Ask before destructive actions** (drop DB, delete files, reset migrations, force-push).
9. **Resolve ambiguity**: ask for blocking questions; decide minor choices and log in `docs/DECISIONS.md`.
10. **Small Git commits** after each working unit. Never commit secrets.
11. **Explain commands** that the user must run themselves, in simple steps.

---

## 13. Build Phases

| Phase | Contents |
|---|---|
| 0 | Plan, AGENTS.md, docs/SPEC.md, ER diagram, URL map, risks |
| 1 | Project skeleton, split settings, PostgreSQL, custom user, base templates, lint, tests, CI |
| 2 | Auth, email verification, roles, 2FA, audit foundation, patient profiles |
| 3 | Departments, doctors, schedules, leave, holidays, slot engine |
| 4 | Booking services, constraints, status workflow, events, outbox rows |
| 5 | Patient portal (all screens) |
| 6 | Reception, doctor, admin screens, visit notes |
| 7 | Notification sender, reminders, reports, export, audit viewer |
| 8 | Hardening, seed data, Docker, deployment, backups, documentation |

---

## 14. Out of Scope (Version 1)

Billing/payments, pharmacy stock, laboratory, in-patient beds, insurance, telemedicine, file uploads, family accounts, SMS, public API, multiple hospitals.
