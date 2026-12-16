"""The Django middleware that records every request."""

from __future__ import annotations

import sys
from dataclasses import replace
from inspect import iscoroutinefunction, markcoroutinefunction
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import MiddlewareNotUsed

from ._config import get_config
from ._telemetry import RequestRecord, Telemetry, fail_open, get_record

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterator

    from django.http import HttpRequest, StreamingHttpResponse
    from django.http.response import HttpResponseBase

__all__ = ["TelemetryMiddleware"]


class TelemetryMiddleware:
    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Callable[[HttpRequest], Any]) -> None:
        config = get_config()
        if not (config.tracing or config.metrics or config.logs):
            raise MiddlewareNotUsed("OpenTelemetry is disabled")
        if _standard_instrumentation_is_active():
            config = replace(config, http_instrumentation=False)
        self.get_response = get_response
        self.telemetry = Telemetry(config)
        if iscoroutinefunction(get_response):
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        if iscoroutinefunction(self):
            return self.__acall__(request)
        record = self.telemetry.begin(request)
        if record is None:
            return self.get_response(request)
        with record.activate():
            try:
                response = self.get_response(request)
            except BaseException as error:
                record.resolve_route(request)
                record.finish(error)
                raise
            return _handle_response(request, record, response)

    async def __acall__(self, request: HttpRequest) -> HttpResponseBase:
        record = self.telemetry.begin(request)
        if record is None:
            return await self.get_response(request)
        with record.activate():
            try:
                response = await self.get_response(request)
            except BaseException as error:
                record.resolve_route(request)
                record.finish(error)
                raise
            return _handle_response(request, record, response)


def log_unhandled_exception(request: HttpRequest, **kwargs: Any) -> None:
    """Receive ``got_request_exception``, sent when Django turns an error into a 500."""
    record = get_record(request)
    error = sys.exception()
    if record is not None and isinstance(error, Exception):
        record.log_exception(error)


def _standard_instrumentation_is_active() -> bool:
    """Whether opentelemetry-instrumentation-django already records HTTP requests."""
    return any(
        path.startswith("opentelemetry.instrumentation.django.")
        and "sqlcommenter" not in path.lower()  # Only annotates SQL queries.
        for path in settings.MIDDLEWARE
        if isinstance(path, str)
    )


def _handle_response(
    request: HttpRequest, record: RequestRecord, response: HttpResponseBase
) -> HttpResponseBase:
    record.resolve_route(request)
    record.status_code = response.status_code
    if getattr(response, "streaming", False):
        with fail_open("follow a streaming response"):
            _follow_stream(record, response)  # ty: ignore[invalid-argument-type]
            return response
    record.finish()
    return response


def _follow_stream(record: RequestRecord, response: StreamingHttpResponse) -> None:
    stream_class = _AsyncStream if response.is_async else _SyncStream
    # Assigning streaming_content makes a FileResponse forget its file, which
    # would turn off the server's sendfile support.
    file = getattr(response, "file_to_stream", None)
    response.streaming_content = stream_class(record, response.streaming_content)
    if file is not None:
        response.file_to_stream = file  # ty: ignore[unresolved-attribute]


class _Stream:
    """Keep the request open, and its span current, while the body is sent."""

    def __init__(self, record: RequestRecord, content: Any) -> None:
        self._record = record
        self._content = content

    def close(self) -> None:
        """Finish the request. Django calls this even if the client went away."""
        with self._record.activate():
            self._record.finish()
            # The content refers back to the response. Letting go of it here
            # means that the view's generator is cleaned up right away when a
            # client disconnects, not whenever the garbage collector runs.
            self._content = None


class _SyncStream(_Stream):
    def __iter__(self) -> Iterator[bytes]:
        return self

    def __next__(self) -> bytes:
        if self._content is None:
            raise StopIteration
        with self._record.activate():
            try:
                return next(self._content)
            except StopIteration:
                self._record.finish()
                raise
            except BaseException as error:
                self._record.finish(error)
                raise


class _AsyncStream(_Stream):
    def __aiter__(self) -> AsyncIterator[bytes]:
        return self

    async def __anext__(self) -> bytes:
        if self._content is None:
            raise StopAsyncIteration
        with self._record.activate():
            try:
                return await anext(self._content)
            except StopAsyncIteration:
                self._record.finish()
                raise
            except BaseException as error:
                self._record.finish(error)
                raise
