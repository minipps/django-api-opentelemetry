"""What is recorded for each request: one span, two metrics and a few log events."""

from __future__ import annotations

import logging
import time
import traceback
from collections.abc import Callable, Generator
from contextlib import contextmanager
from importlib.metadata import version
from typing import TYPE_CHECKING, Any

from opentelemetry import context as otel_context
from opentelemetry import metrics, propagate, trace
from opentelemetry.trace import Span, SpanKind, StatusCode

from ._export import configure_export, logs

if TYPE_CHECKING:
    from django.http import HttpRequest

    from ._config import Config

_SCOPE = ("django_api_opentelemetry", version("django-api-opentelemetry"))
_RECORD_ATTRIBUTE = "_django_api_opentelemetry"

# Anything else is reported as "_OTHER", so clients cannot invent metric series.
_HTTP_METHODS = frozenset(
    "CONNECT DELETE GET HEAD OPTIONS PATCH POST PUT QUERY TRACE".split()
)
# Recommended by the OpenTelemetry HTTP semantic conventions.
_DURATION_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.075,
    0.1,
    0.25,
    0.5,
    0.75,
    1,
    2.5,
    5,
    7.5,
    10,
)

_logger = logging.getLogger(__name__)
_reported: set[tuple[str, type[Exception]]] = set()


@contextmanager
def fail_open(action: str) -> Generator[None]:
    """Keep telemetry errors away from the application.

    Each kind of failure is logged once, so a broken exporter or sampler cannot
    flood the logs on a busy site.
    """
    try:
        yield
    except Exception as error:
        key = (action, type(error))
        if key not in _reported:
            _reported.add(key)
            _logger.warning("OpenTelemetry could not %s", action, exc_info=True)


class Telemetry:
    """The tracer, logger and metric instruments shared by all requests.

    OpenTelemetry returns proxies until a global provider is set, so it does not
    matter whether the application configures its providers before or after this.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self.tracer = trace.get_tracer(*_SCOPE, config.tracer_provider)
        self.logger = logs.get_logger(
            *_SCOPE,
            config.logger_provider if config.logs else logs.NoOpLoggerProvider(),
        )
        record_metrics = config.metrics and config.http_instrumentation
        meter = metrics.get_meter(
            *_SCOPE,
            config.meter_provider if record_metrics else metrics.NoOpMeterProvider(),
        )
        self.duration = meter.create_histogram(
            "http.server.request.duration",
            unit="s",
            description="Duration of HTTP server requests.",
            explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
        )
        self.active_requests = meter.create_up_down_counter(
            "http.server.active_requests",
            unit="{request}",
            description="Number of active HTTP server requests.",
        )

    def begin(self, request: HttpRequest) -> RequestRecord | None:
        """Start recording a request, or return ``None`` if it is excluded."""
        configure_export(self.config)
        with fail_open("evaluate DJANGO_API_OTEL['exclude']"):
            if self.config.exclude is not None and self.config.exclude(request):
                return None
        with fail_open("start recording a request"):
            record = RequestRecord(self, request)
            setattr(request, _RECORD_ATTRIBUTE, record)
            return record
        return None


class RequestRecord:
    """The telemetry of one request, stored on the request itself."""

    def __init__(self, telemetry: Telemetry, request: HttpRequest) -> None:
        config = telemetry.config
        self.telemetry = telemetry
        self.route: str | None = None
        self.status_code: int | None = None
        self.finished = False
        self._error: Exception | None = None
        self._error_type: str | None = None
        self._started = time.perf_counter()

        method = request.method or ""
        known = method in _HTTP_METHODS
        self._span_name = method if known else "HTTP"
        self._attributes = {
            "http.request.method": method if known else "_OTHER",
            "url.scheme": request.scheme or "http",
        }

        self._context = otel_context.get_current()
        self._span: Span | None = None
        if config.http_instrumentation:
            self._context = _parent_context(request)
            if config.tracing:
                # The client made up this name, so it could be anything.
                keep_original = not known and not config.privacy_mode
                original = (
                    {"http.request.method_original": method} if keep_original else {}
                )
                self._span = telemetry.tracer.start_span(
                    self._span_name,
                    context=self._context,
                    kind=SpanKind.SERVER,
                    attributes=self._attributes | original,
                )
                self._context = trace.set_span_in_context(self._span, self._context)

        telemetry.active_requests.add(1, self._attributes)

    @contextmanager
    def activate(self) -> Generator[None]:
        """Make the request span the current one."""
        token = otel_context.attach(self._context)
        try:
            yield
        finally:
            otel_context.detach(token)

    def resolve_route(self, request: HttpRequest) -> None:
        """Note which URL pattern matched. Django only knows after we started."""
        if not self.route:
            self.route = getattr(request.resolver_match, "route", None)

    def log_validation_error(self, framework: str, error_count: int) -> None:
        """Log that input was rejected, without saying what the input was."""
        self._log(
            f"{framework}.validation.failed",
            logs.SeverityNumber.WARN,
            "Request validation failed",
            {f"{framework}.validation.error_count": error_count},
        )

    def log_exception(self, error: Exception) -> None:
        """Log an unexpected exception and mark the request as failed."""
        if self.finished or error is self._error:
            return
        self._error = error
        self._error_type = self._error_type or dotted_name(type(error))
        private = self.telemetry.config.privacy_mode
        self._log(
            "http.server.request.exception",
            logs.SeverityNumber.ERROR,
            "Unhandled exception in Django request",
            _describe_without_message(error) if private else {},
            None if private else error,
        )

    def _log(
        self,
        event_name: str,
        severity: logs.SeverityNumber,
        body: str,
        attributes: dict[str, Any],
        exception: Exception | None = None,
    ) -> None:
        if self.finished:
            return
        if self.route:
            attributes["http.route"] = self.route
        with fail_open("emit a log event"):
            self.telemetry.logger.emit(
                event_name=event_name,
                timestamp=time.time_ns(),
                severity_number=severity,
                severity_text=severity.name,
                body=body,
                attributes=attributes,
                exception=exception,
            )

    def finish(self, error: BaseException | None = None) -> None:
        """End the span and record the metrics. Only the first call counts."""
        if self.finished:
            return
        if isinstance(error, Exception):
            self.log_exception(error)
        self.finished = True
        self._error = None  # Its traceback keeps the whole call stack alive.

        result: dict[str, Any] = {}
        if self.route:
            result["http.route"] = self.route
        if self.status_code is not None:
            result["http.response.status_code"] = self.status_code
            if self.status_code >= 500 and self._error_type is None:
                self._error_type = str(self.status_code)

        with fail_open("record request metrics"):
            self.telemetry.active_requests.add(-1, self._attributes)
            attributes = self._attributes | result
            if self._error_type:
                attributes["error.type"] = self._error_type
            elapsed = time.perf_counter() - self._started
            self.telemetry.duration.record(elapsed, attributes)

        if self._span is not None:
            with fail_open("end the request span"):
                if self.route:
                    self._span.update_name(f"{self._span_name} {self.route}")
                self._span.set_attributes(result)
                if self._error_type:
                    mark_failed(self._span, self._error_type)
                self._span.end()


def get_record(request: Any) -> RequestRecord | None:
    """Return the record of a request, or ``None`` if it is not being recorded."""
    record = getattr(request, _RECORD_ATTRIBUTE, None)
    if record is not None:
        record.resolve_route(request)
    return record


@contextmanager
def operation(
    request: Any,
    name: str,
    function: Any,
    is_error: Callable[[Exception], bool],
) -> Generator[Span | None]:
    """Time one step of a request as a child span."""
    record = get_record(request)
    span = None
    if record is not None and not record.finished:
        config = record.telemetry.config
        if config.tracing and config.operation_spans:
            with fail_open("start an operation span"):
                span = record.telemetry.tracer.start_span(
                    name, attributes={"code.function.name": dotted_name(function)}
                )
    if span is None:
        yield None
        return

    with trace.use_span(span, record_exception=False, set_status_on_exception=False):
        try:
            yield span
        except Exception as error:
            with fail_open("mark an operation span as failed"):
                if is_error(error):
                    mark_failed(span, dotted_name(type(error)))
            raise
        finally:
            with fail_open("end an operation span"):
                span.end()


def mark_failed(span: Span, error_type: str) -> None:
    span.set_attribute("error.type", error_type)
    span.set_status(StatusCode.ERROR)


def dotted_name(obj: Any) -> str:
    """Return ``module.name`` for a class or function."""
    name = getattr(obj, "__qualname__", None) or type(obj).__qualname__
    short_name = getattr(obj, "__name__", None)
    if short_name and not name.endswith(short_name):
        name = short_name  # DRF's @api_view only passes on the short name.
    module = getattr(obj, "__module__", None)
    return name if module in (None, "builtins") else f"{module}.{name}"


def _describe_without_message(error: Exception) -> dict[str, Any]:
    """Describe an exception by its type and the code that it went through.

    Messages often quote user input. Only this exception is described, not the
    ones that led to it, because Python formats those together with theirs.
    """
    frames = "".join(traceback.format_tb(error.__traceback__))
    name = dotted_name(type(error))
    return {
        "exception.type": name,
        "exception.stacktrace": f"Traceback (most recent call last):\n{frames}{name}",
    }


def _parent_context(request: HttpRequest) -> otel_context.Context:
    """Continue an active local span if there is one, else the caller's trace."""
    current = trace.get_current_span().get_span_context()
    if current.is_valid and not current.is_remote:
        return otel_context.get_current()
    return propagate.extract(request.headers)
