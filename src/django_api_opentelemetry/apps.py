"""Everything that adding the app to ``INSTALLED_APPS`` switches on."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from django.apps import AppConfig

MIDDLEWARE_PATH = "django_api_opentelemetry.middleware.TelemetryMiddleware"


class TelemetryConfig(AppConfig):
    name = "django_api_opentelemetry"

    def ready(self) -> None:
        from django.conf import settings
        from django.core.signals import got_request_exception

        from ._config import get_config
        from ._telemetry import fail_open
        from .middleware import log_unhandled_exception

        get_config()  # Report invalid settings at startup.

        if MIDDLEWARE_PATH not in settings.MIDDLEWARE:
            settings.MIDDLEWARE = [MIDDLEWARE_PATH, *settings.MIDDLEWARE]
        got_request_exception.connect(
            log_unhandled_exception, dispatch_uid="django_api_opentelemetry"
        )
        if _is_installed("django-ninja"):
            with fail_open("instrument Django Ninja"):
                from . import _ninja

                _ninja.install()
        if _is_installed("djangorestframework"):
            with fail_open("instrument Django REST framework"):
                from . import _drf

                _drf.install()


def _is_installed(distribution: str) -> bool:
    try:
        version(distribution)
    except PackageNotFoundError:
        return False
    return True
