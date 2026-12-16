"""Operation spans, validation warnings and error logs for Django REST framework.

Import this module only when Django REST framework is installed.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache, wraps
from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import Http404
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from ._telemetry import fail_open, get_record, mark_failed, operation


def _is_error(error: Exception) -> bool:
    if isinstance(error, APIException):
        return error.status_code >= 500
    return not isinstance(error, (Http404, PermissionDenied))


@cache  # Wrap only once.
def install() -> None:
    """Wrap the methods that every DRF view goes through."""
    # Look them all up first: if one is missing, DRF is left untouched.
    dispatch = APIView.dispatch
    initial = APIView.initial
    handle_exception = APIView.handle_exception
    render = Response.render

    @wraps(dispatch)
    def traced_dispatch(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        with operation(request, "django_drf.dispatch", type(self), _is_error) as span:
            response = dispatch(self, request, *args, **kwargs)
            if span is not None and response.status_code >= 500:
                mark_failed(span, str(response.status_code))
            return response

    @wraps(initial)
    def traced_initial(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        with operation(request, "django_drf.initial", type(self), _is_error):
            return initial(self, request, *args, **kwargs)

    @wraps(handle_exception)
    def observed_handle_exception(self: Any, exc: Any) -> Any:
        record = get_record(getattr(self, "request", None))
        if record is not None and isinstance(exc, ValidationError):
            with fail_open("count validation errors"):
                record.log_validation_error("django_drf", _count_errors(exc.detail))
        # This raises errors that DRF does not handle. Django reports those itself.
        response = handle_exception(self, exc)
        if record is not None and response.status_code >= 500:
            record.log_exception(exc)
        return response

    @wraps(render)
    def traced_render(self: Any) -> Any:
        if self.is_rendered:
            return render(self)
        request = (getattr(self, "renderer_context", None) or {}).get("request")
        renderer = type(getattr(self, "accepted_renderer", None))
        with operation(request, "django_drf.render", renderer, _is_error):
            return render(self)

    APIView.dispatch = traced_dispatch  # ty: ignore[invalid-assignment]
    APIView.initial = traced_initial  # ty: ignore[invalid-assignment]
    APIView.handle_exception = observed_handle_exception  # ty: ignore[invalid-assignment]
    Response.render = traced_render  # ty: ignore[invalid-assignment]


def _count_errors(detail: Any) -> int:
    """Count the messages in DRF's nested dictionaries and lists of errors."""
    if isinstance(detail, Mapping):
        return sum(_count_errors(item) for item in detail.values())
    if isinstance(detail, (list, tuple)):
        return sum(_count_errors(item) for item in detail)
    return 1
