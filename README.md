# Hospital Management System (HMS)

A production-grade Hospital Management System built with Django 5.2 LTS and PostgreSQL 16+.

## Requirements

- Python 3.12 or 3.13
- PostgreSQL 16+ (Docker or local installation)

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
Update `DJANGO_SECRET_KEY` and database credentials if needed. Never commit `.env`.

### 3. Start PostgreSQL 16+

**Option A: Using Docker (recommended)**
```powershell
docker compose up -d db
```

**Option B: Local PostgreSQL 16+ (without Docker)**
1. Install PostgreSQL 16+ (for Windows, download from https://www.postgresql.org/download/windows/ or install via `winget install PostgreSQL.PostgreSQL.16`).
2. Open `psql` as the `postgres` superuser and create the database user and database:
   ```sql
   CREATE USER hms WITH PASSWORD 'hms' CREATEDB;
   CREATE DATABASE hms OWNER hms;
   \c hms
   CREATE EXTENSION IF NOT EXISTS btree_gist;
   ```
   *(Granting `CREATEDB` lets `pytest` create and tear down the test database automatically.)*

### 4. Apply migrations and start the server

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Visit `http://127.0.0.1:8000/health/` — you should see `{"status": "ok"}`.

## Running Checks

```powershell
pytest --cov=apps --cov-report=term-missing
ruff check .
ruff format --check .
python manage.py makemigrations --check --dry-run
pip-audit
```
