# Architecture Overview

## 1. Design Principles

- **Single integrated monolith**: one Django 5.2 LTS codebase, one PostgreSQL 16+ database, shared service/selector layers serving both `/` (Patient Portal) and `/staff/` (Administration Portal).
- **Strict Service / Selector Split**:
  - **All database writes** go through `services.py` inside explicit `transaction.atomic()` blocks (`ATOMIC_REQUESTS = False`).
  - **Non-trivial / scoped reads** live in `selectors.py` using `select_related` / `prefetch_related` to avoid N+1 queries and enforce ownership/role visibility.
  - **Thin views**: authenticate -> authorise -> validate Django Form -> call service/selector -> render.
- **Server-side Authorisation & Object Scoping**:
  - Django Groups (`patients`, `receptionists`, `doctors`, `hospital_admins`) with deny-by-default decorators (`@patient_required`, `@staff_2fa_required`, `@role_required(...)`).
  - Every object exposed in URLs uses UUIDs (`BaseModel.id`), never sequential integer primary keys.
  - Cross-user or unauthorized object requests return `404` or `403`.
- **PostgreSQL Double-Booking Guarantee**:
  - `btree_gist` extension + two partial `ExclusionConstraint`s on `tstzrange(start_at, end_at, '[)')` (one per doctor, one per patient, excluding `CANCELLED`).
  - Row lock order in services: `Appointment` -> `DoctorProfile` -> `PatientProfile` -> `AppointmentRefCounter`.

## 2. Application Modules

```
config/
  settings/{base,dev,test,prod}.py
  urls.py, wsgi.py, asgi.py
apps/
  core/           BaseModel (UUID PK), health checks, CSV sanitizer, JSON logger, seed_demo
  accounts/       Custom User (UUID PK, email login), TOTP 2FA, middleware, staff accounts
  patients/       PatientProfile, locked MRN counter, manual identity-verified account linking
  directory/      Department, DoctorProfile
  scheduling/     WeeklySchedule, ScheduleException (leave/extra), Holiday, slot engine
  appointments/   Appointment, AppointmentEvent (append-only), booking/status services, reports
  records/        VisitNote (immutable once finalised), PrescriptionItem, NoteAmendment
  notifications/  NotificationOutbox, sender interface, email templates, send_notifications
  audit/          AuditLog (append-only ORM guard), scoped audit selectors
  portal/         Patient-facing views, forms, HTMX slot endpoint, printable prescription
  staffportal/    Reception, doctor consultation, hospital admin views, reports & CSV export
```

## 3. Entity Relationship Diagram

```mermaid
erDiagram
    User ||--o| PatientProfile : "optional 1-1"
    User ||--o| DoctorProfile : "optional 1-1"
    Department ||--o{ DoctorProfile : "employs"
    DoctorProfile ||--o{ WeeklySchedule : "defines sessions"
    DoctorProfile ||--o{ ScheduleException : "leave or extra"
    PatientProfile ||--o{ Appointment : "books"
    DoctorProfile ||--o{ Appointment : "attends"
    Appointment ||--o{ AppointmentEvent : "immutable history"
    Appointment ||--o| VisitNote : "optional 1-1"
    VisitNote ||--o{ PrescriptionItem : "medications"
    VisitNote ||--o{ NoteAmendment : "post-finalise corrections"
    Appointment ||--o{ NotificationOutbox : "confirm / remind / cancel"
    User ||--o{ AuditLog : "actor (optional)"
```

## 4. URL Map Summary

| Prefix | Interface | Access |
|---|---|---|
| `/health/`, `/health/ready/` | Liveness & DB readiness JSON | Public |
| `/register/`, `/login/`, `/logout/`, `/password-reset/`, `/verify-email/...` | Auth & verification | Public / Auth |
| `/2fa/setup/`, `/2fa/verify/` | Staff TOTP enrollment & verification | Staff |
| `/`, `/departments/`, `/doctors/` | Public catalog | Public |
| `/dashboard/`, `/profile/`, `/book/...`, `/appointments/...` | Patient portal | `@patient_required` |
| `/staff/queue/`, `/staff/reschedule-queue/`, `/staff/patients/...` | Reception operations | Receptionist / Hospital Admin |
| `/staff/doctor/today/`, `/staff/doctor/appointments/...`, `/staff/doctor/schedule/`, `/staff/doctor/leave/` | Doctor operations | Doctor |
| `/staff/admin/dashboard/`, `/staff/admin/staff/`, `/staff/admin/departments/`, `/staff/admin/doctors/`, `/staff/admin/schedules/...`, `/staff/admin/leave/`, `/staff/admin/holidays/`, `/staff/admin/reports/`, `/staff/admin/audit-logs/` | Hospital administration | Hospital Admin |
| `/<DJANGO_ADMIN_URL>/` | Technical admin (clinical/audit read-only) | Django Superuser |
