"""
Test settings.

Overrides SECRET_KEY and DATABASES so the test suite runs without a .env file.
Environment variables DB_HOST / DB_USER / DB_PASSWORD / DB_NAME are set by CI.
"""

from .base import *  # noqa: F401, F403, F811
from .base import env

# Hard-code a test secret — not a real credential.
SECRET_KEY = "test-only-secret-key-not-used-in-any-real-environment-xxxxxxxxxxx"  # noqa: S105

# PostgreSQL — still required (no SQLite).
# CI sets DB_HOST=localhost, DB_USER=postgres, DB_PASSWORD=postgres.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME", default="hms"),
        "USER": env("DB_USER", default="hms"),
        "PASSWORD": env("DB_PASSWORD", default="hms"),
        "HOST": env("DB_HOST", default="localhost"),
        "PORT": env("DB_PORT", default="5432"),
        "TEST": {
            "NAME": env("TEST_DB_NAME", default="hms_test"),
        },
        "CONN_MAX_AGE": 0,
        "ATOMIC_REQUESTS": False,
    }
}

# Fast password hashing in tests
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Disable axes so login tests don't block each other
AXES_ENABLED = False

# Disable rate limiting in general tests (enabled explicitly in rate-limit tests)
RATELIMIT_ENABLED = False

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

# Capture emails in memory
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# No compressed/hashed static files needed in tests
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

# Suppress CSP headers in tests to avoid interference
CONTENT_SECURITY_POLICY = None

LOGGING = {
    "version": 1,
    "disable_existing_loggers": True,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "CRITICAL"},
}
