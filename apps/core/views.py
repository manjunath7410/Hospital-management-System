"""Core views: health check and custom error handlers."""

from django.http import JsonResponse
from django.shortcuts import render


def health_check(request):
    """
    Lightweight health-check endpoint.

    Intentionally does NOT query the database — it checks only that the
    Django application process is alive and responding.
    """
    return JsonResponse({"status": "ok"})


# ---------------------------------------------------------------------------
# Custom error handlers (registered in config/urls.py)
# ---------------------------------------------------------------------------


def handler403(request, exception=None):
    return render(request, "403.html", status=403)


def handler404(request, exception=None):
    return render(request, "404.html", status=404)


def handler500(request):
    return render(request, "500.html", status=500)
