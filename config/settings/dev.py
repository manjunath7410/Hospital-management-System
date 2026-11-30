"""Development settings — DEBUG=True, console email, permissive hosts."""

from .base import *  # noqa: F401, F403, F811
from .base import ROOT_DIR, env

DEBUG = True
ALLOWED_HOSTS = ["*"]

# Console email — no SMTP needed in development
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Show emails in browser if django-debug-toolbar is added later
# EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
# EMAIL_FILE_PATH = str(ROOT_DIR / "tmp" / "emails")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{levelname} {message}", "style": "{"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "django.db.backends": {
            "handlers": ["console"],
            "level": env("SQL_LOG_LEVEL"),
            "propagate": False,
        },
    },
}
