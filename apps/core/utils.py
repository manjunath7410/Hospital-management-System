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
