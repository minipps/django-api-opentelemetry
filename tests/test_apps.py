"""What happens when the app is added to ``INSTALLED_APPS``."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.signals import got_request_exception

import django_api_opentelemetry
from django_api_opentelemetry.apps import MIDDLEWARE_PATH, TelemetryConfig


@pytest.fixture
def app_config() -> Any:
    yield TelemetryConfig("django_api_opentelemetry", django_api_opentelemetry)
    got_request_exception.disconnect(dispatch_uid="django_api_opentelemetry")


def run_python(code: str) -> str:
    """Run code in a fresh interpreter, because Django can only start once."""
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout + result.stderr


def test_middleware_is_added_first_and_only_once(
    app_config: TelemetryConfig, settings: Any
) -> None:
    settings.MIDDLEWARE = ("django.middleware.common.CommonMiddleware",)

    app_config.ready()
    app_config.ready()

    assert settings.MIDDLEWARE == [
        MIDDLEWARE_PATH,
        "django.middleware.common.CommonMiddleware",
    ]


def test_middleware_stays_where_the_project_put_it(
    app_config: TelemetryConfig, settings: Any
) -> None:
    settings.MIDDLEWARE = ["first.Middleware", MIDDLEWARE_PATH]

    app_config.ready()

    assert settings.MIDDLEWARE == ["first.Middleware", MIDDLEWARE_PATH]


def test_invalid_settings_stop_django_from_starting(
    app_config: TelemetryConfig, settings: Any
) -> None:
    settings.DJANGO_NINJA_OTEL = {"metrics": "yes"}

    with pytest.raises(ImproperlyConfigured, match="metrics"):
        app_config.ready()


def test_starting_django_is_cheap() -> None:
    """No frameworks, no SDK and no threads unless they are needed."""
    output = run_python(
        """
        import importlib.metadata, sys, threading

        def version(name, original=importlib.metadata.version):
            if name in ("django-ninja", "djangorestframework"):
                raise importlib.metadata.PackageNotFoundError(name)
            return original(name)

        importlib.metadata.version = version

        import django
        from django.conf import settings
        from django.http import HttpResponse
        from django.urls import path

        urlpatterns = [path("", lambda request: HttpResponse("ok"))]
        settings.configure(
            ALLOWED_HOSTS=["testserver"],
            INSTALLED_APPS=["django_api_opentelemetry"],
            ROOT_URLCONF=__name__,
        )
        django.setup()

        from django.test import Client

        assert Client().get("/").content == b"ok"
        assert threading.active_count() == 1
        for name in ("ninja", "rest_framework", "opentelemetry.sdk"):
            assert name not in sys.modules, name
        """
    )
    assert output == ""


@pytest.mark.parametrize(
    ("module", "owner", "method", "warning"),
    [
        ("ninja", "ninja.operation.Operation", "_get_values", "Django Ninja"),
        (
            "rest_framework",
            "rest_framework.views.APIView",
            "initial",
            "Django REST framework",
        ),
    ],
)
def test_an_incompatible_framework_is_left_untouched(
    module: str, owner: str, method: str, warning: str
) -> None:
    """If a future release renames a method we wrap, the site must still start."""
    pytest.importorskip(module)
    output = run_python(
        f"""
        import django
        from django.conf import settings
        from django.utils.module_loading import import_string

        settings.configure(INSTALLED_APPS=["django_api_opentelemetry"])
        owner = import_string({owner!r})
        del owner.{method}
        before = dict(vars(owner))
        django.setup()
        assert dict(vars(owner)) == before
        """
    )
    assert f"OpenTelemetry could not instrument {warning}" in output
