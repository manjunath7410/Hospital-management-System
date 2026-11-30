"""Shared utility helpers for HMS."""

from django.http import HttpRequest


def get_client_ip(request: HttpRequest | None) -> str | None:
    """
    Return the client IP address from the request.

    Uses REMOTE_ADDR directly so untrusted clients cannot spoof X-Forwarded-For.
    When deployed behind a trusted reverse proxy (e.g. Nginx), configure WSGI/proxy
    headers safely or update this helper alongside trusted proxy validation.
    """
    if request is None:
        return None
    ip = request.META.get("REMOTE_ADDR")
    return ip or None


FORMULA_TRIGGER_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Prefix spreadsheet formula triggers so exported CSV cells cannot execute formulas."""
    if value is None:
        return ""
    text = str(value)
    if text and (
        text[0] in FORMULA_TRIGGER_PREFIXES or text.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + text
    return text
