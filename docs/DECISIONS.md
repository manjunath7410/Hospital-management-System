# Architectural & Implementation Decisions

This file records minor design and engineering choices made while implementing `docs/SPEC.md`.

| ID | Phase | Decision | Rationale |
|---|---|---|---|
| D-01 | 0/1 | Use Python 3.13 and Django 5.2 LTS (latest patch, pinned in `requirements.txt` / `requirements-dev.txt`). | Satisfies Python 3.12/3.13 and Django 5.2 LTS requirement with exact version pinning. |
| D-02 | 0/1 | `accounts.User` is created in the very first migration (`AUTH_USER_MODEL = "accounts.User"`). | Required by Django before any foreign key references `User`. |
| D-03 | 0 | `Appointment.ref_code` format: `HMS-YYYYMMDD-NNNN` (4-digit daily sequence). | Human-readable, short enough to read over the phone, generated safely under DB lock. |
| D-04 | 0 | `PatientProfile.mrn` format: `MRN-NNNNNN` (global 6-digit zero-padded sequence). | Simple, predictable, generated atomically under concurrency. |
| D-05 | 1 | Commit Bootstrap 5 and HTMX minified assets directly under `static/vendor/`. | Guarantees zero CDN usage, works offline, and lets a fresh clone run immediately with WhiteNoise. |
| D-06 | 1 | Set `ATOMIC_REQUESTS = False` explicitly in `DATABASES["default"]` and use `transaction.atomic()` in `services.py`. | Prevents views from silently wrapping operations outside service boundaries. |
| D-07 | 0 | Staff 2FA uses TOTP (`django-otp`) with static backup codes generated at enrollment. | Standard offline-capable 2FA without external hardware/SMS dependencies in v1. |
| D-08 | 0/1 | Mount Django admin at `DJANGO_ADMIN_URL` env var (`manage-portal/` default). | Avoids exposing `/admin/` while restricting access to superusers. |
| D-09 | 0 | `AppointmentEvent` and `AuditLog` are append-only models without `updated_at`. | Enforces immutability at the schema and service layers. |
| D-10 | 0 | `NotificationOutbox.dedupe_key` uses `sha256(appointment_id + type + scheduled_date)`. | Prevents duplicate notifications across retries and reschedules. |
| D-11 | 1 | `/health/` checks application liveness without querying the DB, while DB connectivity is verified in tests and readiness checks. | Keeps container liveness probes lightweight and prevents cascading restarts during transient DB hiccups. |
| D-12 | 2 | Duplicate-email self-registration returns the same `/register/pending/` page and emails a polite sign-in reminder to the existing owner. | Prevents email enumeration on registration while giving legitimate returning users a clear path. |
| D-13 | 2 | Generate `PatientProfile.mrn` using a single-row `PatientMRNCounter` locked with `select_for_update()`. | Pure Django ORM, safe under concurrent PostgreSQL transactions without raw SQL. |
| D-14 | 2 | `get_client_ip` reads `REMOTE_ADDR` directly by default. | Prevents untrusted `X-Forwarded-For` header spoofing until reverse-proxy trust configuration is added in Phase 8. |
| D-15 | 2 | Configure `django-axes` with `AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]` and lowercase username normalization. | Prevents one user mistyping a password on shared hospital Wi-Fi from locking out all staff. |
| D-16 | 3 | Enforce the online 60-day booking window as a rolling UTC timestamp (`now + timedelta(days=60)`) and 60-minute lead time (`now + timedelta(minutes=60)`). | Consistent with the 60-minute lead time phrasing and exact across midnight and timezone boundaries. |
| D-17 | 8 | Remove `'unsafe-inline'` from `style-src` in `config/settings/prod.py` by setting `htmx-config` `includeIndicatorStyles: false` and moving `.htmx-indicator` CSS to `static/css/hms.css`. | Achieves a strict `'self'`-only `script-src` and `style-src` CSP in production without breaking HTMX transitions. |
| D-18 | 8 | Keep `/health/` strictly liveness-only (no DB hit) and expose PostgreSQL readiness at `/health/ready/`, paired with single-line JSON logging (`apps.core.logging.JsonFormatter`). | Preserves lightweight liveness checks while giving orchestrators a database readiness probe and machine-parseable logs. |
| D-19 | 8 | Serve appointment CSV exports via CSRF-protected POST (`admin_reports_export`) and prefix cells matching formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`, or leading spaces + trigger) with `'`. | Enforces the invariant that state-changing actions (`DATA_EXPORTED` audit log) use POST and prevents spreadsheet formula injection. |
