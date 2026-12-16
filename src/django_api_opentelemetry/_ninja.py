"""Operation spans, validation warnings and error logs for Django Ninja.

Import this module only when Django Ninja is installed.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import cache, wraps
from inspect import iscoroutinefunction
from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import Http404
from ninja.errors import HttpError, ValidationError
from ninja.main import NinjaAPI
from ninja.operation import Operation, PathView

from ._telemetry import fail_open, get_record, operation

_EXPECTED = (ValidationError, HttpError, Http404, PermissionDenied)


def _is_error(error: Exception) -> bool:
    return not isinstance(error, _EXPECTED)


@cache  # Wrap only once.
def install() -> None:
    """Wrap the methods that every Ninja operation goes through."""
    # Look them all up first: if one is missing, Ninja is left untouched.
    get_view = PathView.get_view
    get_values = Operation._get_values
    result_to_response = Operation._result_to_response
    on_exception = NinjaAPI.on_exception

    @wraps(get_view)
    def traced_get_view(self: Any) -> Any:
        with fail_open("trace Django Ninja endpoints"):
            for entry in self.operations:
                entry.view_func = _trace_endpoint(entry.view_func)
        return get_view(self)

    @wraps(get_values)
    def traced_get_values(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        name = "django_ninja.input_resolution"
        with operation(request, name, getattr(self, "view_func", self), _is_error):
            return get_values(self, request, *args, **kwargs)

    @wraps(result_to_response)
    def traced_result_to_response(
        self: Any, request: Any, *args: Any, **kwargs: Any
    ) -> Any:
        name = "django_ninja.serialization"
        with operation(request, name, getattr(self, "view_func", self), _is_error):
            return result_to_response(self, request, *args, **kwargs)

    @wraps(on_exception)
    def observed_on_exception(self: Any, request: Any, exc: Any) -> Any:
        record = get_record(request)
        if record is not None and isinstance(exc, ValidationError):
            with fail_open("count validation errors"):
                record.log_validation_error("django_ninja", len(exc.errors))
        # This raises errors that have no handler. Django reports those itself.
        response = on_exception(self, request, exc)
        status_code = getattr(response, "status_code", 0)
        if record is not None and status_code >= 500 and _is_error(exc):
            record.log_exception(exc)
        return response

    PathView.get_view = traced_get_view  # ty: ignore[invalid-assignment]
    Operation._get_values = traced_get_values  # ty: ignore[invalid-assignment]
    Operation._result_to_response = traced_result_to_response  # ty: ignore[invalid-assignment]
    NinjaAPI.on_exception = observed_on_exception  # ty: ignore[invalid-assignment]


def _trace_endpoint(view_func: Callable[..., Any]) -> Callable[..., Any]:
    if getattr(view_func, "_otel_traced", False):
        return view_func

    if iscoroutinefunction(view_func):

        @wraps(view_func)
        async def traced(request: Any, /, *args: Any, **kwargs: Any) -> Any:
            with operation(request, "django_ninja.endpoint", view_func, _is_error):
                return await view_func(request, *args, **kwargs)

    else:
        # Streaming endpoints are generators and end up here too. Their span
        # covers the call; the request span covers the streaming.
        @wraps(view_func)
        def traced(request: Any, /, *args: Any, **kwargs: Any) -> Any:
            with operation(request, "django_ninja.endpoint", view_func, _is_error):
                return view_func(request, *args, **kwargs)

    traced._otel_traced = True  # ty: ignore[invalid-assignment]
    return traced
