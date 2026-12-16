"""One span, two metrics and the right logs for every kind of Django request."""

from __future__ import annotations

import asyncio
import gc
import io
import logging
import re
from collections.abc import AsyncIterator, Callable, Iterator
from typing import TYPE_CHECKING, Any

import pytest

pytest.importorskip("opentelemetry.sdk")

from django.core.exceptions import MiddlewareNotUsed
from django.core.handlers.asgi import ASGIHandler
from django.core.handlers.wsgi import WSGIHandler
from django.http import FileResponse, HttpRequest, HttpResponse, StreamingHttpResponse
from django.test import AsyncClient, AsyncRequestFactory, Client, RequestFactory
from django.urls import include, path
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, Sampler
from opentelemetry.trace import StatusCode

from django_api_opentelemetry import _telemetry
from django_api_opentelemetry.apps import MIDDLEWARE_PATH
from django_api_opentelemetry.middleware import TelemetryMiddleware

if TYPE_CHECKING:
    from tests.conftest import TelemetryProviders

Configure = Callable[..., "TelemetryProviders"]

DURATION = "http.server.request.duration"
ACTIVE = "http.server.active_requests"
EXCEPTION = "http.server.request.exception"
TRACE_ID, PARENT_ID = "0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331"
TRACEPARENT = f"00-{TRACE_ID}-{PARENT_ID}-01"

#: ``(label, name of the current span)`` as seen from inside the views below.
SEEN: list[tuple[str, str | None]] = []


class Aborted(BaseException):
    """Like a cancelled request: not an ``Exception``, so Django lets it pass."""


def note(label: str) -> None:
    SEEN.append((label, getattr(trace.get_current_span(), "name", None)))


def sync_chunks() -> Iterator[bytes]:
    try:
        note("first")
        yield b"1"
        note("second")
        yield b"2"
    finally:
        note("closed")


async def async_chunks() -> AsyncIterator[bytes]:
    try:
        note("first")
        yield b"1"
        note("second")
        yield b"2"
    finally:
        note("closed")


def failing_sync_chunks() -> Iterator[bytes]:
    yield b"1"
    raise RuntimeError("sync stream failed")


async def failing_async_chunks() -> AsyncIterator[bytes]:
    yield b"1"
    raise RuntimeError("async stream failed")


def stream(content: Callable[[], Any]) -> Callable[[HttpRequest], Any]:
    return lambda request: StreamingHttpResponse(content())


def aborted(request: HttpRequest) -> HttpResponse:
    raise Aborted


async def slow(request: HttpRequest) -> HttpResponse:
    await asyncio.sleep(30)
    return HttpResponse()


def quotes_input(request: HttpRequest) -> HttpResponse:
    try:
        int(request.POST["field"])
    except ValueError as cause:
        raise LookupError(request.GET["q"]) from cause


def ping(request: HttpRequest, pk: int) -> HttpResponse:
    note("view")
    return HttpResponse(b"ok")


urlpatterns = [
    path("", include("tests.project.urls")),
    path("items/<int:pk>/", ping),
    path("chunks/sync/", stream(sync_chunks)),
    path("chunks/async/", stream(async_chunks)),
    path("chunks/sync-error/", stream(failing_sync_chunks)),
    path("chunks/async-error/", stream(failing_async_chunks)),
    path("aborted/", aborted),
    path("quotes-input/", quotes_input),
    path("slow/", slow),
]


@pytest.fixture
def configure(settings: Any, telemetry_providers: TelemetryProviders) -> Configure:
    SEEN.clear()

    def configure(**options: Any) -> TelemetryProviders:
        settings.MIDDLEWARE = options.pop("middleware", [MIDDLEWARE_PATH])
        settings.ROOT_URLCONF = __name__
        settings.DJANGO_API_OTEL = {
            "tracer_provider": telemetry_providers.tracer_provider,
            "meter_provider": telemetry_providers.meter_provider,
            "logger_provider": telemetry_providers.logger_provider,
            **options,
        }
        return telemetry_providers

    return configure


def assert_recorded_once(telemetry: TelemetryProviders) -> Any:
    """Check that one request started and finished, and return its span."""
    [span] = telemetry.server_spans
    points = telemetry.points()
    assert [point.value for point in points[ACTIVE]] == [0]
    assert [point.count for point in points[DURATION]] == [1]
    return span


# Ordinary requests


def test_sync_request(configure: Configure) -> None:
    telemetry = configure()

    assert Client().get("/items/7/?token=secret").content == b"ok"

    [span] = telemetry.server_spans
    assert span.name == "GET items/<int:pk>/"
    assert dict(span.attributes) == {
        "http.request.method": "GET",
        "url.scheme": "http",
        "http.route": "items/<int:pk>/",
        "http.response.status_code": 200,
    }
    assert span.status.status_code is StatusCode.UNSET
    assert span.instrumentation_scope.version
    assert telemetry.events() == []
    points = telemetry.points()
    assert dict(points[DURATION][0].attributes) == dict(span.attributes)
    assert points[DURATION][0].explicit_bounds[0] == 0.005
    assert points[ACTIVE][0].value == 0


async def test_async_request(configure: Configure) -> None:
    telemetry = configure()

    response = await AsyncClient().get("/async/")

    assert response.status_code == 200
    assert assert_recorded_once(telemetry).name == "GET async/"


def test_unknown_url_has_no_route(configure: Configure) -> None:
    telemetry = configure()

    assert Client().get("/secret/path/").status_code == 404

    span = assert_recorded_once(telemetry)
    assert span.name == "GET"
    assert "http.route" not in span.attributes
    assert "secret" not in str(span.attributes)
    assert span.status.status_code is StatusCode.UNSET


def test_unknown_method_cannot_create_metric_series(configure: Configure) -> None:
    telemetry = configure()

    Client().generic("BREW", "/items/7/")

    span = assert_recorded_once(telemetry)
    assert span.name == "HTTP items/<int:pk>/"
    assert span.attributes["http.request.method_original"] == "BREW"
    assert telemetry.points()[DURATION][0].attributes["http.request.method"] == "_OTHER"


def test_error_response_without_exception(configure: Configure) -> None:
    telemetry = configure()

    assert Client().get("/status/500/").status_code == 500

    span = assert_recorded_once(telemetry)
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["error.type"] == "500"
    assert telemetry.events() == []


def check_exception(telemetry: TelemetryProviders, route: str) -> None:
    span = assert_recorded_once(telemetry)
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["error.type"] == "RuntimeError"
    [event] = telemetry.events()
    assert event.event_name == EXCEPTION
    assert event.severity_text == "ERROR"
    assert event.attributes["http.route"] == route
    assert event.attributes["exception.type"] == "RuntimeError"
    assert "Traceback" in event.attributes["exception.stacktrace"]
    assert (event.trace_id, event.span_id) == (
        span.context.trace_id,
        span.context.span_id,
    )


def test_unhandled_sync_exception(configure: Configure) -> None:
    telemetry = configure()

    response = Client(raise_request_exception=False).get("/error/")

    assert response.status_code == 500
    check_exception(telemetry, "error/")


async def test_unhandled_async_exception(configure: Configure) -> None:
    telemetry = configure()

    response = await AsyncClient(raise_request_exception=False).get("/async-error/")

    assert response.status_code == 500
    check_exception(telemetry, "async-error/")


def test_exception_is_logged_once_when_django_propagates_it(
    configure: Configure, settings: Any
) -> None:
    settings.DEBUG_PROPAGATE_EXCEPTIONS = True
    telemetry = configure()

    with pytest.raises(RuntimeError):
        Client().get("/error/")

    check_exception(telemetry, "error/")


def test_aborted_request_is_finished_but_is_not_an_error(configure: Configure) -> None:
    telemetry = configure()

    with pytest.raises(Aborted):
        Client().get("/aborted/")

    span = assert_recorded_once(telemetry)
    assert span.attributes["http.route"] == "aborted/"
    assert span.status.status_code is StatusCode.UNSET
    assert telemetry.events() == []


async def test_cancelled_request_is_finished(configure: Configure) -> None:
    telemetry = configure()
    task = asyncio.create_task(AsyncClient().get("/slow/"))
    await asyncio.sleep(0.1)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert assert_recorded_once(telemetry).attributes["http.route"] == "slow/"
    assert telemetry.events() == []


# Trace context


def test_continues_the_callers_trace(configure: Configure) -> None:
    telemetry = configure()

    Client().get("/items/7/", headers={"traceparent": TRACEPARENT})

    [span] = telemetry.server_spans
    assert f"{span.context.trace_id:032x}" == TRACE_ID
    assert f"{span.parent.span_id:016x}" == PARENT_ID
    assert SEEN == [("view", "GET")]


def test_prefers_an_active_local_span_over_the_caller(configure: Configure) -> None:
    telemetry = configure()
    tracer = telemetry.tracer_provider.get_tracer(__name__)

    with tracer.start_as_current_span("server wrapper") as outer:
        Client().get("/items/7/", headers={"traceparent": TRACEPARENT})

    [span] = telemetry.server_spans
    assert span.parent.span_id == outer.get_span_context().span_id


def test_unsampled_requests_still_log_exceptions(configure: Configure) -> None:
    telemetry = configure(tracer_provider=TracerProvider(sampler=ALWAYS_OFF))

    Client(raise_request_exception=False).get("/error/")

    assert telemetry.spans == ()
    [event] = telemetry.events(EXCEPTION)
    assert event.trace_id != 0


# Options


def test_excluded_request(configure: Configure) -> None:
    telemetry = configure(exclude=lambda request: request.path == "/error/")

    Client(raise_request_exception=False).get("/error/")
    assert (telemetry.spans, telemetry.events(), telemetry.points()) == ((), [], {})

    Client().get("/items/7/")
    assert_recorded_once(telemetry)


@pytest.mark.parametrize("option", ["tracing", "metrics", "logs"])
def test_signals_can_be_turned_off(configure: Configure, option: str) -> None:
    telemetry = configure(**{option: False})

    Client(raise_request_exception=False).get("/error/")

    recorded = {
        "tracing": bool(telemetry.spans),
        "metrics": bool(telemetry.points()),
        "logs": bool(telemetry.events()),
    }
    assert recorded == {name: name != option for name in recorded}


def everything(telemetry: TelemetryProviders) -> str:
    """All that was recorded, as text."""
    return "".join(
        [span.to_json() for span in telemetry.spans]
        + [f"{event.body} {dict(event.attributes)}" for event in telemetry.events()]
        + [str(telemetry.metrics())]
    )


def send_secrets() -> None:
    """Put a secret in every part of a request that a client controls."""
    client = Client(
        raise_request_exception=False,
        REMOTE_ADDR="secret-address",
        headers={
            "user-agent": "secret-agent",
            "authorization": "secret-token",
            "x-forwarded-for": "secret-address",
            "baggage": "user=secret-baggage",
        },
    )
    client.cookies["session"] = "secret-cookie"
    client.post("/quotes-input/?q=secret-query", {"field": "secret-body"})
    client.get("/secret-path/")
    client.generic("SECRET-METHOD", "/items/7/")


def test_client_data_is_not_recorded(configure: Configure) -> None:
    telemetry = configure()

    send_secrets()

    recorded = everything(telemetry)
    found = set(re.findall(r"secret-\w+", recorded, re.IGNORECASE))
    # The view's exceptions quote the query and the body.
    assert found == {"secret-query", "secret-body", "SECRET-METHOD"}


def test_privacy_mode_leaves_out_exception_messages_too(configure: Configure) -> None:
    telemetry = configure(privacy_mode=True)

    send_secrets()

    assert "secret" not in everything(telemetry).lower()
    [event] = telemetry.events(EXCEPTION)
    assert event.attributes["exception.type"] == "LookupError"
    assert "exception.message" not in event.attributes
    stacktrace = event.attributes["exception.stacktrace"]
    assert stacktrace.startswith("Traceback (most recent call last):\n")
    assert "in quotes_input\n" in stacktrace
    assert stacktrace.endswith("\nLookupError")


def test_http_instrumentation_off_keeps_logs_in_the_active_trace(
    configure: Configure,
) -> None:
    telemetry = configure(http_instrumentation=False)
    tracer = telemetry.tracer_provider.get_tracer(__name__)

    with tracer.start_as_current_span("other instrumentation") as outer:
        Client(raise_request_exception=False).get("/error/")

    assert telemetry.server_spans == []
    assert telemetry.points() == {}
    [event] = telemetry.events(EXCEPTION)
    assert event.span_id == outer.get_span_context().span_id


def test_middleware_removes_itself_when_the_sdk_is_disabled(
    configure: Configure, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure()
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    with pytest.raises(MiddlewareNotUsed):
        TelemetryMiddleware(lambda request: HttpResponse())


# Streaming


def test_sync_stream(configure: Configure) -> None:
    telemetry = configure()
    response = WSGIHandler()(
        RequestFactory().get("/chunks/sync/").environ, lambda status, headers: None
    )
    assert telemetry.spans == ()
    assert SEEN == []

    chunks = iter(response)
    assert next(chunks) == b"1"
    assert not trace.get_current_span().get_span_context().is_valid
    assert list(chunks) == [b"2"]
    response.close()

    assert SEEN == [("first", "GET"), ("second", "GET"), ("closed", "GET")]
    assert assert_recorded_once(telemetry).name == "GET chunks/sync/"


async def test_async_stream(configure: Configure) -> None:
    telemetry = configure()
    request = AsyncRequestFactory().get("/chunks/async/")
    response = await ASGIHandler().get_response_async(request)
    assert telemetry.spans == ()
    assert SEEN == []

    chunks = aiter(response)
    assert await anext(chunks) == b"1"
    assert not trace.get_current_span().get_span_context().is_valid
    assert [chunk async for chunk in chunks] == [b"2"]
    response.close()

    assert SEEN == [("first", "GET"), ("second", "GET"), ("closed", "GET")]
    assert assert_recorded_once(telemetry).name == "GET chunks/async/"


def test_sync_stream_failure(configure: Configure) -> None:
    telemetry = configure()

    with pytest.raises(RuntimeError, match="sync stream failed"):
        list(Client().get("/chunks/sync-error/"))

    check_exception(telemetry, "chunks/sync-error/")


async def test_async_stream_failure(configure: Configure) -> None:
    telemetry = configure()
    response = await AsyncClient().get("/chunks/async-error/")

    with pytest.raises(RuntimeError, match="async stream failed"):
        [chunk async for chunk in response]

    check_exception(telemetry, "chunks/async-error/")


def test_sync_client_disconnect(configure: Configure) -> None:
    telemetry = configure()
    response = WSGIHandler()(
        RequestFactory().get("/chunks/sync/").environ, lambda status, headers: None
    )
    next(iter(response))

    response.close()

    assert [label for label, _ in SEEN] == ["first", "closed"]
    assert_recorded_once(telemetry)
    assert telemetry.events() == []
    assert list(response) == []


async def test_async_client_disconnect(configure: Configure) -> None:
    """The view's generator must be cleaned up without help from the collector."""
    telemetry = configure()
    sent_chunk = asyncio.Event()
    requests = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict[str, Any]:
        if requests:
            return requests.pop()
        await sent_chunk.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message.get("body"):
            sent_chunk.set()
            await asyncio.sleep(30)

    scope = AsyncRequestFactory().get("/chunks/async/").scope
    gc.disable()
    try:
        await asyncio.wait_for(ASGIHandler()(scope, receive, send), timeout=5)
        await asyncio.sleep(0.1)
        assert SEEN == [("first", "GET"), ("closed", "GET chunks/async/")]
    finally:
        gc.enable()

    assert_recorded_once(telemetry)
    assert telemetry.events() == []


def test_unread_stream_is_finished_on_close(configure: Configure) -> None:
    telemetry = configure()
    environ = RequestFactory().get("/chunks/sync/").environ

    WSGIHandler()(environ, lambda status, headers: None).close()

    assert SEEN == []
    assert_recorded_once(telemetry)


def test_file_response(configure: Configure) -> None:
    telemetry = configure()
    response = Client().get("/file/")

    assert isinstance(response, FileResponse)
    assert b"".join(response) == b"file-ok\n"
    assert_recorded_once(telemetry)


def test_file_response_still_uses_the_servers_file_wrapper(
    configure: Configure,
) -> None:
    telemetry = configure()
    environ = RequestFactory().get("/file/").environ
    environ["wsgi.file_wrapper"] = lambda file, block_size: file

    file: Any = WSGIHandler()(environ, lambda status, headers: None)

    assert isinstance(file, io.BytesIO)
    assert telemetry.spans == ()
    file.close()
    assert file.closed
    assert_recorded_once(telemetry)


# Telemetry must never break a request


@pytest.fixture
def warnings(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> Callable[[], list[str]]:
    monkeypatch.setattr(_telemetry, "_reported", set())
    caplog.set_level(logging.WARNING, logger=_telemetry.__name__)
    return lambda: [
        record.getMessage()
        for record in caplog.records
        if record.name == _telemetry.__name__
    ]


def test_broken_exclude_does_not_break_requests(
    configure: Configure, warnings: Callable[[], list[str]]
) -> None:
    # A mistake that is easy to make: this runs before authentication does.
    telemetry = configure(exclude=lambda request: request.user.is_staff)

    for _ in range(3):
        assert Client().get("/items/7/").status_code == 200

    assert len(telemetry.server_spans) == 3
    assert warnings() == ["OpenTelemetry could not evaluate DJANGO_API_OTEL['exclude']"]


def test_broken_sampler_does_not_break_requests(
    configure: Configure, warnings: Callable[[], list[str]]
) -> None:
    class BrokenSampler(Sampler):
        def should_sample(self, *args: Any, **kwargs: Any) -> Any:
            raise ValueError("broken")

        def get_description(self) -> str:
            return "broken"

    configure(tracer_provider=TracerProvider(sampler=BrokenSampler()))

    for _ in range(3):
        assert Client().get("/items/7/").status_code == 200
        assert list(Client().get("/chunks/sync/")) == [b"1", b"2"]

    assert warnings() == ["OpenTelemetry could not start recording a request"]


def test_broken_span_processor_does_not_break_requests(
    configure: Configure,
    telemetry_providers: TelemetryProviders,
) -> None:
    class BrokenProcessor(SimpleSpanProcessor):
        def on_end(self, span: Any) -> None:
            raise ValueError("broken")

    provider = TracerProvider()
    provider.add_span_processor(BrokenProcessor(telemetry_providers.span_exporter))
    telemetry = configure(tracer_provider=provider)

    assert Client().get("/items/7/").status_code == 200

    assert telemetry.points()[ACTIVE][0].value == 0
    assert telemetry.points()[DURATION][0].count == 1


# Alongside opentelemetry-instrumentation-django


@pytest.mark.parametrize(
    ("other", "owns_http"),
    [
        ("otel_middleware._DjangoMiddleware", False),
        ("sqlcommenter_middleware.SqlCommenter", True),
    ],
)
def test_leaves_http_to_the_standard_instrumentation(
    configure: Configure, other: str, owns_http: bool
) -> None:
    other = f"opentelemetry.instrumentation.django.middleware.{other}"
    configure(middleware=[MIDDLEWARE_PATH, other])

    middleware = TelemetryMiddleware(lambda request: HttpResponse())

    assert middleware.telemetry.config.http_instrumentation is owns_http
