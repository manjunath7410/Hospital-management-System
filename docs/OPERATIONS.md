# Operations, Encryption, Backups & Data Retention

This runbook satisfies the operational security and data lifecycle controls required by [docs/SPEC.md](SPEC.md).

---

## 1. Encryption at Rest & in Transit

- **Data in transit**:
  - Enforce TLS 1.2 / TLS 1.3 at Nginx ([deploy/nginx.conf](../deploy/nginx.conf)) with `SECURE_SSL_REDIRECT=True` and 1-year `SECURE_HSTS_SECONDS=31536000` (`includeSubDomains`, `preload`).
  - Configure PostgreSQL with SSL/TLS (`?sslmode=require` or `verify-full` in `DATABASE_URL`) when database and application run on separate hosts.
- **Data at rest**:
  - Store PostgreSQL data volumes on full-disk encrypted storage (e.g., Linux LUKS / dm-crypt, AWS EBS KMS, GCP Persistent Disk CMEK, or BitLocker on Windows hosts).
  - Encrypt database backup files before off-site upload (see Section 2).
  - Store secrets (`DJANGO_SECRET_KEY`, DB password, SMTP password) solely in host secret managers or restricted `.env` files (`chmod 600`), never in Git or Docker images.

---

## 2. Encrypted Backups

Use the provided backup scripts to generate PostgreSQL custom-format dumps (`pg_dump --format=custom`):

- **Linux / macOS (with GPG encryption):**
  ```bash
  export BACKUP_GPG_RECIPIENT="ops-backups@hospital.example.com"
  ./scripts/backup_db.sh
  ```
- **Windows (PowerShell):**
  ```powershell
  .\scripts\backup_db.ps1 -BackupDir ".\backups"
  ```

### Backup Security Controls

1. Store backup encryption keys separately from database volumes and web servers.
2. Replicate encrypted `.dump.gpg` archives off-site / cross-region with object-lock or immutable retention policies.
3. Retain daily automated snapshots for at least 30 days and monthly snapshots per local medical-record statutes.
4. Never save backup artifacts inside the Git repository (`backups/` and `*.dump*` are `.gitignore`d).

---

## 3. Restore Testing Procedure

Untested backups are not backups. Run a scheduled restore verification at least monthly against an isolated database or ephemeral PostgreSQL 16 container:

- **Linux / macOS:**
  ```bash
  ./scripts/restore_db.sh backups/hms_20261130T140948Z.dump.gpg hms_restore_verify
  ```
- **Windows (PowerShell):**
  ```powershell
  .\scripts\restore_db.ps1 -BackupFile .\backups\hms_20261130T140948Z.dump -TargetDb hms_restore_verify
  ```

### Last Verified Restore Test (2026-11-30)

Verified against PostgreSQL 16 (`postgres:16-alpine`):
- Dump created via `.\scripts\backup_db.ps1 -BackupDir ".\backups"` (`.\backups\hms_20261130T140948Z.dump`).
- Restored into disposable container `hms-restore-verify` with `CREATE EXTENSION IF NOT EXISTS btree_gist;` and `pg_restore --clean --if-exists --no-owner`.
- Confirmed non-zero table integrity (`appointments=5`, `patients=4`, `visit_notes=1`).

---

## 4. Data Retention & Immutability Policy

- **Clinical & Appointment Records (`Appointment`, `AppointmentEvent`, `VisitNote`, `PrescriptionItem`, `NoteAmendment`)**:
  - Soft-deactivation only (`is_active = False` on profiles, departments, doctors).
  - Foreign keys enforce `on_delete=PROTECT` to forbid accidental cascading deletion of patient or clinical history.
  - Finalised `VisitNote` records are immutable; updates are recorded exclusively as `NoteAmendment` entries.
- **Audit Trail (`AuditLog`)**:
  - Strictly append-only (`AuditLog.save()` rejects updates and `AuditLog.delete()` raises `ValidationError`).
  - Contains no clinical diagnoses, symptoms, or prescriptions.
  - Retain per regulatory requirements (typically minimum 7–10 years for healthcare audit trails, archived offline only under legal review).
- **Notifications (`NotificationOutbox`)**:
  - Contains recipient email and non-clinical appointment reference only. Stale `SENT`/`CANCELLED` outbox rows older than institutional retention thresholds (e.g. 90 days) may be purged only after scheduled administrative sign-off.

---

## 5. Runtime Monitoring, Logs & Incident Response

- **Health probes**:
  - Liveness: `GET /health/` -> `200 {"status": "ok"}`
  - DB readiness: `GET /health/ready/` -> `200 {"status": "ok", "database": "ok"}` (`503` if PostgreSQL unavailable)
- **Structured JSON logs**:
  - Production logging outputs single-line JSON via `apps.core.logging.JsonFormatter` for SIEM/log shipping without logging clinical payloads or passwords.
- **Audit review**:
  - Hospital Admins monitor `/staff/admin/audit-logs/` for repeated `LOGIN_LOCKED`, `TWO_FACTOR_FAILED`, `STAFF_OVERRIDE`, `DATA_EXPORTED`, `ROLE_CHANGED`, and superuser `VISIT_NOTE_VIEWED` events.
- **Outbox triage**:
  - Periodically inspect `NotificationOutbox` rows in `FAILED` status (`attempts >= NOTIFICATION_MAX_ATTEMPTS`) in Django Admin to diagnose SMTP outages or bounced addresses.
