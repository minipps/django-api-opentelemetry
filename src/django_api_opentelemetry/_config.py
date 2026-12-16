"""Read and validate the ``DJANGO_API_OTEL`` setting."""

from __future__ import annotations

import os
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

if TYPE_CHECKING:
    from django.http import HttpRequest
    from opentelemetry.metrics import MeterProvider
    from opentelemetry.trace import TracerProvider

    from ._export import logs as otel_logs

_SETTING = "DJANGO_API_OTEL"
_AUTO_CONFIGURE_ENV = "DJANGO_API_OTEL_AUTO_CONFIGURE"
_ENV_BOOLEANS = {
    **dict.fromkeys(("1", "true", "yes", "on"), True),
    **dict.fromkeys(("", "0", "false", "no", "off"), False),
}
_PROVIDER_METHODS = {
    "tracer_provider": "get_tracer",
    "meter_provider": "get_meter",
    "logger_provider": "get_logger",
}


@dataclass(frozen=True, slots=True)
class Config:
    tracing: bool = True
    metrics: bool = True
    logs: bool = True
    operation_spans: bool = True
    http_instrumentation: bool = True
    privacy_mode: bool = False
    auto_configure: bool = False
    exclude: Callable[[HttpRequest], bool] | None = None
    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None
    logger_provider: otel_logs.LoggerProvider | None = None


def get_config() -> Config:
    """Return the configuration, or raise ``ImproperlyConfigured``."""
    values = _renamed(lambda name: getattr(settings, name, None), _SETTING)
    if values is None:
        values = {}
    if not isinstance(values, Mapping):
        raise ImproperlyConfigured("DJANGO_API_OTEL must be a dictionary.")
    for name, value in values.items():
        _validate(name, value)

    options = dict(values)
    if "auto_configure" not in options:
        options["auto_configure"] = _auto_configure_from_environment()
    if os.environ.get("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        options.update(tracing=False, metrics=False, logs=False)
    return Config(**options)


def _validate(name: Any, value: Any) -> None:
    if name not in Config.__dataclass_fields__:
        raise ImproperlyConfigured(f"DJANGO_API_OTEL has no {name!r} option.")
    if name == "exclude":
        if value is not None and not callable(value):
            raise ImproperlyConfigured(
                "DJANGO_API_OTEL['exclude'] must be a function that takes a request."
            )
    elif name in _PROVIDER_METHODS:
        method = _PROVIDER_METHODS[name]
        if value is not None and not callable(getattr(value, method, None)):
            raise ImproperlyConfigured(
                f"DJANGO_API_OTEL[{name!r}] must have a {method}() method."
            )
    elif not isinstance(value, bool):
        raise ImproperlyConfigured(f"DJANGO_API_OTEL[{name!r}] must be a boolean.")


def _auto_configure_from_environment() -> bool:
    value = (_renamed(os.environ.get, _AUTO_CONFIGURE_ENV) or "").strip().lower()
    if value not in _ENV_BOOLEANS:
        raise ImproperlyConfigured(f"{_AUTO_CONFIGURE_ENV} must be true or false.")
    return _ENV_BOOLEANS[value]


def _renamed(get: Callable[[str], Any], name: str) -> Any:
    """Look up a name, or else the ``DJANGO_NINJA`` name that it used to have."""
    value = get(name)
    if value is None:
        old_name = name.replace("DJANGO_API", "DJANGO_NINJA")
        value = get(old_name)
        if value is not None:
            warnings.warn(
                f"{old_name} has been renamed to {name}.",
                DeprecationWarning,
                stacklevel=2,
            )
    return value
