"""Sending telemetry to a collector, and stopping when the server stops."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from django_api_opentelemetry import _export, shutdown

#: A whole Django site. ``SETUP`` is replaced by each test.
SITE = """
import sys
import django
from django.conf import settings
from django.http import HttpResponse
from django.urls import path

def view(request):
    raise RuntimeError("failed")

urlpatterns = [path("", view)]
options = {"auto_configure": True}
SETUP
settings.configure(
    ALLOWED_HOSTS=["testserver"],
    INSTALLED_APPS=["django_api_opentelemetry"],
    ROOT_URLCONF=__name__,
    DJANGO_NINJA_OTEL=options,
    LOGGING_CONFIG=None,
)
django.setup()

from django.test import Client

assert Client(raise_request_exception=False).get("/").status_code == 500
"""

PROVIDERS = """
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider
from django_api_opentelemetry._export import logs
try:
    from opentelemetry.sdk.logs import LoggerProvider
except ImportError:
    from opentelemetry.sdk._logs import LoggerProvider
"""
GLOBAL_PROVIDERS = f"""{PROVIDERS}
trace.set_tracer_provider(TracerProvider())
metrics.set_meter_provider(MeterProvider())
logs.set_logger_provider(LoggerProvider())
"""
CONFIGURED_PROVIDERS = f"""{PROVIDERS}
options["tracer_provider"] = TracerProvider()
options["meter_provider"] = MeterProvider()
options["logger_provider"] = LoggerProvider()
"""


@pytest.fixture
def collector() -> Iterator[HTTPServer]:
    """A server that remembers the paths and bodies it is sent."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    received: list[tuple[str, bytes]] = []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.received = received  # ty: ignore[unresolved-attribute]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def run_site(setup: str = "", **env: str) -> str:
    code = textwrap.dedent(SITE).replace("SETUP", setup)
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=clean | env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stderr


@pytest.mark.parametrize("setup", ["", GLOBAL_PROVIDERS, CONFIGURED_PROVIDERS])
def test_all_signals_reach_the_collector(collector: Any, setup: str) -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http")

    output = run_site(
        setup, OTEL_EXPORTER_OTLP_ENDPOINT=f"http://127.0.0.1:{collector.server_port}"
    )

    received = dict(collector.received)
    assert set(received) == {"/v1/traces", "/v1/metrics", "/v1/logs"}
    assert b"django_api_opentelemetry" in received["/v1/traces"]
    assert b"http.server.request.duration" in received["/v1/metrics"]
    assert b"http.server.request.exception" in received["/v1/logs"]
    assert "Cannot export" not in output
    assert "Deprecat" not in output


def test_nothing_is_exported_without_an_endpoint() -> None:
    assert "Cannot export" not in run_site()


def test_missing_exporter_is_reported_and_the_site_works() -> None:
    blocked = (
        'sys.modules["opentelemetry.exporter.otlp.proto.http.trace_exporter"]=None'
    )
    output = run_site(
        blocked,
        OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="http://127.0.0.1:1/v1/traces",
    )
    assert "Cannot export traces: install django-api-opentelemetry[otlp]" in output


def test_providers_that_cannot_export_are_reported() -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http")
    output = run_site(
        "from opentelemetry.trace import NoOpTracerProvider\n"
        'options["tracer_provider"] = NoOpTracerProvider()',
        OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="http://127.0.0.1:1/v1/traces",
    )
    assert "Cannot export traces" in output


ENDPOINT = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"}


@pytest.mark.parametrize(
    ("env", "requested", "warning"),
    [
        ({}, False, ""),
        (ENDPOINT, True, ""),
        ({"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://localhost/t"}, True, ""),
        ({"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://localhost/l"}, False, ""),
        (ENDPOINT | {"OTEL_TRACES_EXPORTER": "none"}, False, ""),
        (ENDPOINT | {"OTEL_TRACES_EXPORTER": "otlp"}, True, ""),
        (ENDPOINT | {"OTEL_TRACES_EXPORTER": "zipkin"}, False, "only the otlp"),
        (ENDPOINT | {"OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf"}, True, ""),
        (ENDPOINT | {"OTEL_EXPORTER_OTLP_PROTOCOL": "grpc"}, False, "http/protobuf"),
        (
            ENDPOINT
            | {
                "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
                "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL": "http/protobuf",
            },
            True,
            "",
        ),
    ],
)
def test_standard_environment_variables(
    env: dict[str, str],
    requested: bool,
    warning: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    for name in list(os.environ):
        if name.startswith("OTEL_"):
            monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert _export._export_requested("traces") is requested
    assert warning in caplog.text
    assert bool(caplog.records) is bool(warning)


def test_shutdown_is_bounded_and_runs_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class Exporter:
        calls = 0

        def shutdown(self) -> None:
            self.calls += 1

    class StuckExporter(Exporter):
        def shutdown(self) -> None:
            super().shutdown()
            time.sleep(10)

    exporters = [StuckExporter(), Exporter()]
    monkeypatch.setattr(_export, "_owned", list(exporters))
    monkeypatch.setattr(_export, "_SHUTDOWN_TIMEOUT", 0.1)

    started = time.monotonic()
    shutdown()
    shutdown()

    assert time.monotonic() - started < 1
    assert [exporter.calls for exporter in exporters] == [1, 1]
    assert "Some telemetry was not exported" in caplog.text
