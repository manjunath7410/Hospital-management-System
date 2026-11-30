# Receptionist User Guide

1. **Sign In & Mandatory 2FA**: Sign in at `/login/`. On first staff sign-in, enroll an authenticator app at `/2fa/setup/` and store your 8 backup codes offline. Idle sessions expire after **30 minutes**.
2. **Daily Queue (`/staff/queue/`)**:
   - Filter appointments by date, doctor, and status.
   - Check in arriving patients on their appointment date (**Check In**).
   - Mark missing patients as **No-Show** starting **15 minutes** after the scheduled start time.
3. **Patient Search & Walk-In Registration (`/staff/patients/`)**:
   - Search by name, MRN, phone, or email.
   - Use **Register New Patient** for walk-ins (email optional). If a patient lacks an email address, a warning badge reminds reception that automated confirmations and 24-hour reminders will not be sent.
4. **Booking, Overrides & Account Linking**:
   - From a patient's record, click **Book Appointment** to book Phone or Walk-In slots (walk-ins may book currently active slots).
   - Patient limit or 2-hour cut-off overrides require a **mandatory override reason** (audited). Double-booking protection cannot be overridden.
   - To connect a verified online account to an existing walk-in record, verify identity in person first and use **Online Account Linking** (allowed only when the online account has 0 appointments).
5. **Needs Reschedule Queue (`/staff/reschedule-queue/`)**: Follow up by phone or reschedule/cancel appointments flagged after doctor leave, schedule edits, or new holidays.
