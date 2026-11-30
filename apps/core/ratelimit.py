"""Cache-backed fixed-window rate limiting for sensitive endpoints."""

from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render

from .utils import get_client_ip


def is_rate_limited(*, key: str, limit: int, window_seconds: int) -> bool:
    """
    Increment a fixed-window counter and return True if the limit is exceeded.

    Uses atomic cache.add + cache.incr so concurrent requests are counted safely.
    """
    added = cache.add(key, 1, timeout=window_seconds)
    if added:
        return False
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
        return False
    return count > limit


def rate_limit(*, scope: str, limit_setting: str, window_setting: str, methods=("POST",)):
    """Decorator applying per-IP rate limiting to specified HTTP methods."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if request.method in methods and getattr(settings, "RATELIMIT_ENABLED", True):
                limit = getattr(settings, limit_setting, 10)
                window = getattr(settings, window_setting, 300)
                ip = get_client_ip(request) or "unknown"
                cache_key = f"ratelimit:{scope}:{ip}"
                if is_rate_limited(key=cache_key, limit=limit, window_seconds=window):
                    return render(request, "429.html", status=429)
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
