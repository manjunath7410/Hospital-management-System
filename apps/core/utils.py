"""Shared utility helpers for HMS."""

from django.conf import settings
from django.http import HttpRequest


def get_client_ip(request: HttpRequest | None) -> str | None:
    """
    Return the client IP address from the request.

    Defaults to REMOTE_ADDR so untrusted clients cannot spoof X-Forwarded-For.
    Set USE_X_FORWARDED_FOR=True only when deployed behind a trusted reverse proxy
    (such as Nginx) that overwrites or strips incoming X-Forwarded-For headers.
    """
    if request is None:
        return None
    if getattr(settings, "USE_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            client_ip = forwarded.split(",")[0].strip()
            if client_ip:
                return client_ip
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
