# Final Readiness, Known Limitations & Pre-Production Review Report

**Project:** Hospital Management System (HMS) — Version 1  
**Stack:** Django 5.2.19 LTS · Python 3.13 · PostgreSQL 16+ · Bootstrap 5 / HTMX (local vendored assets)

---

## 1. Definition of Done Verification Status

| Requirement (`docs/SPEC.md` Section 15) | Verification Evidence |
|---|---|
| Automated test suite (services/selectors >= 90%, overall >= 80%) | `pytest --cov=apps --cov-report=term-missing`: **75 passed**, **94.50%** overall coverage (all core services/selectors 93%–100%). |
| Real PostgreSQL concurrency, ExclusionConstraints & workflow tests | Parallel multi-connection PostgreSQL 16 tests confirm double-booking protection per doctor & patient, atomic reschedules, and all status transitions. |
| Linter, formatting & migration consistency | `ruff check .` (all checks passed), `ruff format --check .` (142 files formatted), `python manage.py makemigrations --check --dry-run` (no changes). |
| Production deployment hardening & checks | `python manage.py check --deploy --settings=config.settings.prod` passes with **0 issues** (`DEBUG=False`, strict `'self'`-only CSP, HSTS, Secure/HttpOnly/`SameSite=Strict` cookies, structured JSON logs). |
| Dependency vulnerability scan | `pip-audit` reports **0 known vulnerabilities**. |
| `seed_demo` command | Creates fictional departments, doctors, schedules, patients, and appointments via services; refuses `DEBUG=False` and production settings; uses `HMS_DEMO_PASSWORD` env var or generates a random password printed once; idempotent. |
| Container image build | `docker compose build web` builds `hospitalmanagementsystem-web` (`collectstatic` collects 135 static files cleanly). |
| Health checks & structured logging | `/health/` (liveness JSON) and `/health/ready/` (PostgreSQL `SELECT 1` readiness JSON); `apps.core.logging.JsonFormatter` single-line JSON output. |
| Tested backup & restore procedure | Executed `scripts/backup_db.ps1` against PostgreSQL 16 (`hms_20261130T140948Z.dump`) and restored into disposable PostgreSQL 16 container `hms-restore-verify` with verified table counts. |
| Real browser testing (desktop & mobile) | Verified Patient Portal (Phase 5) and Staff/Admin Portal (`/staff/`, `/staff/admin/dashboard/`, `/staff/patients/`, `/staff/admin/reports/`, `/staff/admin/audit-logs/`, `/staff/queue/`) in Chromium at `1280x800` and `375x812` with 0 console/network errors and no horizontal page overflow. |
| Documentation & role guides | [README.md](../README.md), [ARCHITECTURE.md](ARCHITECTURE.md), [DEPLOYMENT.md](DEPLOYMENT.md), [OPERATIONS.md](OPERATIONS.md), [DECISIONS.md](DECISIONS.md), and [guides/](guides/patient_guide.md). |

---

## 2. Version 1 Out-of-Scope Boundaries

Per `docs/SPEC.md` Section 16, Version 1 intentionally excludes:
- Billing, invoicing, payment gateways, and insurance claims
- Pharmacy stock/dispensing, laboratory orders/results, inpatient bed management
- Telemedicine/video, patient/clinical file uploads, family/proxy accounts
- Live SMS delivery (channel-agnostic `BaseNotificationSender` interface is prepared for future adapters)
- Public REST/GraphQL API and multi-hospital tenancy

---

## 3. Known Technical & Operational Limitations

1. **Multi-worker rate limit backend**: By default, `django.core.cache` uses in-process memory (`LocMemCache`). In multi-worker Gunicorn or multi-container production deployments, rate limiting on registration, password reset, and booking is per-worker unless a shared Redis or Memcached backend is configured in `CACHES`.
2. **External scheduler dependency**: `NotificationOutbox` delivery depends on cron / systemd / orchestrator calling `python manage.py send_notifications` on a regular schedule.
3. **Single hospital timezone**: One configured `HOSPITAL_TIMEZONE` (`Asia/Kolkata` by default) governs slot generation, display, and day-boundary reporting for the single Version 1 clinic.
4. **Select element rendering in Chromium**: On mobile viewports (`375x812`), `.form-select` with `min-height: 44px` may render an extra native dropdown triangle alongside Bootstrap's right chevron in Chromium (cosmetic only; form submission and keyboard selection work normally).
5. **Email delivery assumes configured SMTP & DNS auth**: Production requires real SMTP credentials and valid domain SPF/DKIM/DMARC records so verification and appointment emails are not flagged as spam.

---

## 4. Checklist Requiring Human Review Before Real Patient Use

- **Legal, Regulatory & Clinical Privacy Review**:
  - Counsel and compliance officer review against applicable healthcare and privacy regulations (e.g., India DPDP Act 2023 / DISHA, HIPAA, or GDPR health-data rules).
  - Legal review of Patient Registration Consent / Privacy Notice, data retention schedules, and audit-log archival SOP.
- **Clinical Governance Sign-Off**:
  - Medical director validation of consultation note fields, prescription free-text layout, allergy banner prominence, and post-finalisation amendment workflow.
  - Receptionist identity verification SOP sign-off prior to manual walk-in/online account linking.
- **Security & Infrastructure Sign-Off**:
  - Independent penetration test (authenticated & unauthenticated across both portals and HTMX endpoints).
  - Provisioning of unique high-entropy `DJANGO_SECRET_KEY`, strict `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, TLS 1.2/1.3 certificates, PostgreSQL SSL (`sslmode=verify-full`), disk encryption at rest, off-site encrypted GPG backup storage with key separation, and shared Redis cache if scaling beyond 1 worker.
  - Staff onboarding procedure ensuring TOTP 2FA authenticator apps and offline backup codes are distributed securely.
