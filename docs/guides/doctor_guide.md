# Doctor User Guide

1. **Sign In & 2FA**: Sign in with your staff email/password and verify your 6-digit TOTP code. Sessions lock automatically after **30 minutes** of inactivity.
2. **Today's Consultations (`/staff/doctor/today/`)**:
   - Review your appointments for the day; allergy alerts appear immediately on both the list and consultation screen.
3. **Consultation & Visit Notes (`/staff/doctor/appointments/<uuid>/`)**:
   - Click **Start Consultation** once a patient is checked in.
   - Check the prominent **Critical Allergy Alert** banner before prescribing.
   - Prior finalised visit notes from other clinicians are visible **only** while the patient has an active or upcoming appointment with you.
   - Save drafts (`Symptoms`, `Diagnosis`, `Clinical Notes`, `Advice`, `Follow-up Date`) and add free-text **Prescription Items**.
   - Click **Finalise Visit Note** when clinical documentation is ready—finalised notes are immutable.
   - Click **Complete Consultation** (enabled only after the visit note is finalised).
   - Post-finalisation corrections must use **Record Amendment** with a reason.
4. **Own Schedule & Leave Requests (`/staff/doctor/schedule/`, `/staff/doctor/leave/`)**: View weekly clinic sessions and submit leave requests for Hospital Admin approval.
