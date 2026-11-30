"""
Base settings shared across all environments.

Do NOT use this module directly as DJANGO_SETTINGS_MODULE.
Use config.settings.dev, config.settings.test, or config.settings.prod.
"""

from pathlib import Path

import environ

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
APPS_DIR = ROOT_DIR / "apps"

# django-environ
env = environ.Env(
    DJANGO_SECRET_KEY=(str, "django-insecure-change-this-in-production"),
    DEBUG=(bool, False),
    HOSPITAL_TIMEZONE=(str, "Asia/Kolkata"),
    DJANGO_ADMIN_URL=(str, "manage-portal/"),
    AXES_ENABLED=(bool, True),
    SQL_LOG_LEVEL=(str, "WARNING"),
    # Booking rules (all configurable, never hard-coded in services)
    BOOKING_MIN_LEAD_HOURS=(int, 1),
    BOOKING_MAX_DAYS_AHEAD=(int, 60),
    BOOKING_MAX_UPCOMING=(int, 3),
    BOOKING_MAX_PER_DOCTOR_PER_DAY=(int, 1),
    BOOKING_CANCEL_CUTOFF_HOURS=(int, 2),
    BOOKING_NOSHOW_AFTER_MINUTES=(int, 15),
    STAFF_SESSION_TIMEOUT_MINUTES=(int, 30),
)

# Read .env if it exists (CI and production set vars directly)
env_file = ROOT_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(str(env_file))

# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

# ---------------------------------------------------------------------------
# Application definition
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",  # must be before staticfiles
    "django.contrib.staticfiles",
    # Third-party
    "axes",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    # Local
    "apps.core.apps.CoreConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.patients.apps.PatientsConfig",
    "apps.directory.apps.DirectoryConfig",
    "apps.scheduling.apps.SchedulingConfig",
    "apps.appointments.apps.AppointmentsConfig",
    "apps.records.apps.RecordsConfig",
    "apps.notifications.apps.NotificationsConfig",
    "apps.audit.apps.AuditConfig",
    "apps.portal.apps.PortalConfig",
    "apps.staffportal.apps.StaffPortalConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "csp.middleware.CSPMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "axes.middleware.AxesMiddleware",
    "apps.accounts.middleware.Staff2FAAndTimeoutMiddleware",
    "apps.accounts.middleware.NoCacheAuthenticatedMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.core.middleware.HospitalTimezoneMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [ROOT_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ---------------------------------------------------------------------------
# Database — override in environment-specific settings
# ---------------------------------------------------------------------------
DATABASES = {
    "default": env.db(
        "DATABASE_URL",
        default="postgresql://hms:hms@localhost:5432/hms",
    )
}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DATABASES["default"]["ATOMIC_REQUESTS"] = False

# No implicit transactions; services use explicit transaction.atomic()
ATOMIC_REQUESTS = False

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/"

# ---------------------------------------------------------------------------
# Internationalisation & time
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Hospital display timezone (configurable, not hard-coded)
HOSPITAL_TIMEZONE = env("HOSPITAL_TIMEZONE")

# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = ROOT_DIR / "staticfiles"
STATICFILES_DIRS = [ROOT_DIR / "static"]

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# ---------------------------------------------------------------------------
# Default primary key
# ---------------------------------------------------------------------------
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Django admin
# ---------------------------------------------------------------------------
DJANGO_ADMIN_URL = env("DJANGO_ADMIN_URL")

# ---------------------------------------------------------------------------
# Content Security Policy (django-csp 4.0)
# ---------------------------------------------------------------------------
CONTENT_SECURITY_POLICY = {
    "DIRECTIVES": {
        "default-src": ["'self'"],
        "style-src": ["'self'", "'unsafe-inline'"],  # tightened with nonces in Phase 8
        "script-src": ["'self'"],
        "img-src": ["'self'", "data:"],
        "font-src": ["'self'"],
        "frame-ancestors": ["'none'"],
        "base-uri": ["'self'"],
        "form-action": ["'self'"],
    }
}

# ---------------------------------------------------------------------------
# django-axes (login throttling)
# ---------------------------------------------------------------------------
AXES_ENABLED = env("AXES_ENABLED")
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1  # hours
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_USERNAME_CALLABLE = "apps.accounts.roles.normalize_axes_username"
AXES_LOCKOUT_TEMPLATE = "accounts/lockout.html"

# ---------------------------------------------------------------------------
# Rate limiting (registration, password reset, booking)
# ---------------------------------------------------------------------------
RATELIMIT_ENABLED = True
RATELIMIT_REGISTER_LIMIT = 5
RATELIMIT_REGISTER_WINDOW = 300
RATELIMIT_RESET_LIMIT = 5
RATELIMIT_RESET_WINDOW = 300
RATELIMIT_BOOKING_LIMIT = 15
RATELIMIT_BOOKING_WINDOW = 300

# ---------------------------------------------------------------------------
# Booking rules — read by services, never hard-coded there
# ---------------------------------------------------------------------------
BOOKING_MIN_LEAD_HOURS = env("BOOKING_MIN_LEAD_HOURS")
BOOKING_MAX_DAYS_AHEAD = env("BOOKING_MAX_DAYS_AHEAD")
BOOKING_MAX_UPCOMING = env("BOOKING_MAX_UPCOMING")
BOOKING_MAX_PER_DOCTOR_PER_DAY = env("BOOKING_MAX_PER_DOCTOR_PER_DAY")
BOOKING_CANCEL_CUTOFF_HOURS = env("BOOKING_CANCEL_CUTOFF_HOURS")
BOOKING_NOSHOW_AFTER_MINUTES = env("BOOKING_NOSHOW_AFTER_MINUTES")
STAFF_SESSION_TIMEOUT_MINUTES = env("STAFF_SESSION_TIMEOUT_MINUTES")
NOTIFICATION_MAX_ATTEMPTS = env.int("NOTIFICATION_MAX_ATTEMPTS", default=5)
NOTIFICATION_RETRY_BASE_SECONDS = env.int("NOTIFICATION_RETRY_BASE_SECONDS", default=60)

# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
# Staff idle timeout is enforced in a middleware (Phase 2)

# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"

# ---------------------------------------------------------------------------
# Security headers (tightened in prod.py)
# ---------------------------------------------------------------------------
USE_X_FORWARDED_FOR = env.bool("USE_X_FORWARDED_FOR", default=False)
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
