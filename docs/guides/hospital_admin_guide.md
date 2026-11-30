# Hospital Admin User Guide

1. **Sign In & Scope**: Sign in with staff credentials and TOTP 2FA. Hospital Admins manage staffing, directory, schedules, operational queues, reports, and security audit logs—**Hospital Admins do not read or write clinical visit notes**.
2. **Admin Dashboard (`/staff/admin/dashboard/`)**: Review today's appointment counts, pending leave requests, and needs-reschedule volume.
3. **Staff & Roles (`/staff/admin/staff/`)**: Create staff accounts (`receptionists`, `doctors`, `hospital_admins`) and update roles/active status (self-deactivation is blocked; all role changes are audited).
4. **Directory & Schedules (`/staff/admin/departments/`, `/staff/admin/doctors/`)**: Manage clinical departments, onboard doctors, edit weekly schedule blocks, review leave requests (`/staff/admin/leave/`), create extra sessions (including holiday overrides), and manage hospital holidays (`/staff/admin/holidays/`).
5. **Operational Reports & CSV Export (`/staff/admin/reports/`)**:
   - Filter appointments by date range, department, doctor, status, and booking source.
   - Review cancellation and no-show rates.
   - Use **Export Filtered CSV** (POST + CSRF + audited `DATA_EXPORTED`); exported files exclude clinical notes and neutralise spreadsheet formula triggers.
6. **Audit Log Viewer (`/staff/admin/audit-logs/`)**: Inspect append-only security/operational audit logs filtered by action, object type, actor, and date range.
7. **Superuser Separation**: Use Django Admin (`/<DJANGO_ADMIN_URL>/`) strictly for technical setup; clinical and audit tables are read-only there, and any superuser inspection of a `VisitNote` generates an audit log entry.
