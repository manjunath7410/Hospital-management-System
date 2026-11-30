# Production Deployment Guide

## 1. Environment & Settings

Set `DJANGO_SETTINGS_MODULE=config.settings.prod` and provide all secrets strictly from environment variables (or your orchestrator secret store):

| Variable | Requirement |
|---|---|
| `DJANGO_SECRET_KEY` | Random >= 50-character string; must not contain `"insecure"` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated production hostnames (never `*`) |
| `CSRF_TRUSTED_ORIGINS` | Explicit HTTPS origins, e.g. `https://hms.example.com` |
| `DATABASE_URL` | `postgresql://USER:PASSWORD@HOST:PORT/DB_NAME?sslmode=require` |
| `DJANGO_ADMIN_URL` | Non-default admin path ending in `/` (e.g. `ops-console-9f2a/`) |
| `HOSPITAL_TIMEZONE` | IANA timezone (default `Asia/Kolkata`) |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | Production SMTP credentials |
| `USE_X_FORWARDED_FOR` | `True` **only** behind a trusted reverse proxy (e.g. Nginx) that overwrites `X-Forwarded-For` |

## 2. Build, Static Assets & Migrations

```bash
pip install -r requirements.txt
pip install --no-deps -e .
python manage.py collectstatic --noinput
python manage.py check --deploy --settings=config.settings.prod
python manage.py migrate
```

- `WhiteNoise` (`CompressedManifestStaticFilesStorage`) serves hashed static files directly from Gunicorn or upstream Nginx.
- Never run `python manage.py seed_demo` in production (it explicitly refuses when `DEBUG=False` or `prod` settings are active).

## 3. Running Gunicorn Behind Nginx

1. Start PostgreSQL and web service with [docker-compose.prod.yml](../docker-compose.prod.yml) or systemd:
   ```bash
   gunicorn config.wsgi:application \
       --bind 127.0.0.1:8000 \
       --workers 4 \
       --timeout 60 \
       --access-logfile - \
       --error-logfile -
   ```
2. Terminate TLS 1.2/1.3 in Nginx using [deploy/nginx.conf](../deploy/nginx.conf), forwarding `Host`, `X-Forwarded-Proto https`, and `X-Forwarded-For $remote_addr`.
3. Verify `/health/` returns HTTP `200 {"status": "ok"}` and `/health/ready/` returns `200 {"status": "ok", "database": "ok"}`.

## 4. Scheduled Background Tasks

Run `send_notifications` every 1–5 minutes via cron or a systemd timer:

```cron
* * * * * cd /app && /app/.venv/bin/python manage.py send_notifications --settings=config.settings.prod >> /var/log/hms-notifications.log 2>&1
```

Because `process_pending_notifications` uses `select_for_update(skip_locked=True)` inside per-row transactions, overlapping scheduler runs cannot double-send emails.

## 5. Production Pre-Flight Checklist

- `DEBUG` is `False`
- `python manage.py check --deploy --settings=config.settings.prod` reports `0 issues`
- Production CSP uses strict `'self'` for both `script-src` and `style-src` (zero `'unsafe-inline'`)
- HSTS, `SECURE_SSL_REDIRECT`, `HttpOnly` / `Secure` / `SameSite=Strict` cookies enabled
- All staff accounts enrolled in TOTP 2FA
