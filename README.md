# Hospital Management System (HMS)

A production-grade Hospital Management System built with **Django 5.2 LTS** and **PostgreSQL 16+**.

It serves a single integrated system backed by one PostgreSQL database across two interfaces:

- **Patient Portal (`/`)**: self-registration with email verification, department/doctor search, on-demand slot booking, rescheduling, cancellation, finalised visit notes, and printable prescriptions.
- **Staff Administration Portal (`/staff/`)**: mandatory TOTP 2FA and 30-minute idle timeout across reception operations, doctor consultations & clinical notes/prescriptions, hospital administration, operational reports, formula-safe CSV export, and audit log viewing.

## Requirements

- **Python** 3.12 or 3.13
- **PostgreSQL** 16+ (Docker or local install — SQLite is not used)
- No Node build step or external CDN; Bootstrap 5 and HTMX 2 assets are vendored locally under `static/vendor/`.

## Quick Start (Fresh Clone)

### 1. Create a virtual environment and install pinned dependencies

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
pip install --no-deps -e .
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
pip install --no-deps -e .
```

### 2. Configure environment variables

Copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

Fill in `DJANGO_SECRET_KEY` and PostgreSQL settings. Never commit `.env`.

### 3. Start PostgreSQL 16+

**Option A: Using Docker (recommended)**
```powershell
docker compose up -d db --wait
```

**Option B: Local PostgreSQL 16+ (without Docker)**
1. Install PostgreSQL 16+ (e.g. `winget install PostgreSQL.PostgreSQL.16` on Windows, Homebrew/apt on macOS/Linux).
2. Open `psql` as the `postgres` superuser and run:
   ```sql
   CREATE USER hms WITH PASSWORD 'hms' CREATEDB;
   CREATE DATABASE hms OWNER hms;
   \c hms
   CREATE EXTENSION IF NOT EXISTS btree_gist;
   ```
   *(Granting `CREATEDB` lets `pytest` create and tear down `hms_test` automatically.)*

### 4. Apply migrations, seed demo data (optional, dev only), and run

```powershell
python manage.py migrate
python manage.py create_hospital_admin   # creates initial Hospital Admin for /login/?portal=admin
python manage.py createsuperuser         # optional technical superuser
python manage.py seed_demo               # optional: fictional demo data (refuses DEBUG=False)
python manage.py runserver
```

- Health checks: `http://127.0.0.1:8000/health/` (liveness) and `http://127.0.0.1:8000/health/ready/` (PostgreSQL readiness).
- Notification delivery worker (run periodically via cron / scheduler):
  ```powershell
  python manage.py send_notifications
  ```

## Quality, Security & Production Checks

```powershell
pytest --cov=apps --cov-report=term-missing
ruff check .
ruff format --check .
python manage.py makemigrations --check --dry-run
pip-audit
python manage.py check --deploy --settings=config.settings.prod
```

## Documentation

- [Architecture & Invariants](docs/ARCHITECTURE.md)
- [Production Deployment Guide](docs/DEPLOYMENT.md)
- [Operations, Backups & Retention](docs/OPERATIONS.md)
- [Architectural Decisions](docs/DECISIONS.md)
- [Final Readiness & Limitations Report](docs/FINAL_REPORT.md)
- Role User Guides:
  - [Patient Guide](docs/guides/patient_guide.md)
  - [Receptionist Guide](docs/guides/receptionist_guide.md)
  - [Doctor Guide](docs/guides/doctor_guide.md)
  - [Hospital Admin Guide](docs/guides/hospital_admin_guide.md)
