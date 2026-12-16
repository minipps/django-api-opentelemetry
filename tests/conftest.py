"""Shared pytest fixtures and Django initialization for the test suite."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from django.test import AsyncClient, Client
    from opentelemetry.sdk.logs import LoggerProvider, ReadableLogRecord
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.metrics.export import MetricsData
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )


def pytest_configure(config: pytest.Config) -> None:
    """Select the example project before test modules import Django or Ninja."""

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.project.settings")

    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()


@dataclass(frozen=True, slots=True)
class TelemetryProviders:
    """Explicit SDK providers and their in-memory inspection handles."""

    tracer_provider: TracerProvider
    logger_provider: LoggerProvider
    meter_provider: Any
    span_exporter: InMemorySpanExporter
    log_exporter: InMemoryLogRecordExporter
    metric_reader: Any
    resource: Resource

    @property
    def spans(self) -> Sequence[ReadableSpan]:
        """Return spans finished so far, in export order."""

        return self.span_exporter.get_finished_spans()

    @property
    def logs(self) -> Sequence[ReadableLogRecord]:
        """Return log records exported so far, in export order."""

        return self.log_exporter.get_finished_logs()

    def metrics(self) -> MetricsData | None:
        """Collect the latest metrics snapshot from the in-memory reader."""

        return self.metric_reader.get_metrics_data()

    @property
    def server_spans(self) -> list[ReadableSpan]:
        return [span for span in self.spans if span.kind.name == "SERVER"]

    def events(self, name: str | None = None) -> list[Any]:
        """Return the log records, optionally only those with one event name."""

        records = [item.log_record for item in self.logs]
        return [item for item in records if name in (None, item.event_name)]

    def points(self) -> dict[str, list[Any]]:
        """Collect metrics and return the data points by metric name."""

        data = self.metrics()
        return {
            metric.name: list(metric.data.data_points)
            for resource in (data.resource_metrics if data else ())
            for scope in resource.scope_metrics
            for metric in scope.metrics
        }


@pytest.fixture
def telemetry_providers() -> Iterator[TelemetryProviders]:
    """Create isolated SDK providers backed by in-memory exporters/readers.

    The fixture never changes OpenTelemetry's process-global providers.  SDK
    imports are delayed until the fixture is requested so API-only test jobs
    can still collect and run plain-Django tests.
    """

    pytest.importorskip(
        "opentelemetry.sdk",
        reason="the OpenTelemetry SDK is required for telemetry fixture tests",
    )

    try:
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import (
            InMemoryLogRecordExporter,
            SimpleLogRecordProcessor,
        )
    except ImportError:  # OpenTelemetry < 1.46
        from opentelemetry.sdk._logs import LoggerProvider
        from opentelemetry.sdk._logs.export import (
            InMemoryLogRecordExporter,
            SimpleLogRecordProcessor,
        )
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    resource = Resource.create({"service.name": "django-api-opentelemetry-tests"})

    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))

    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))

    metric_reader = InMemoryMetricReader()
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[metric_reader],
    )

    providers = TelemetryProviders(
        tracer_provider=tracer_provider,
        logger_provider=logger_provider,
        meter_provider=meter_provider,
        span_exporter=span_exporter,
        log_exporter=log_exporter,
        metric_reader=metric_reader,
        resource=resource,
    )

    # The test settings leave the app out of INSTALLED_APPS, so connect the signal
    # that it would have connected.
    from django.core.signals import got_request_exception

    from django_api_opentelemetry.middleware import log_unhandled_exception

    got_request_exception.connect(log_unhandled_exception, dispatch_uid="tests")
    try:
        yield providers
    finally:
        got_request_exception.disconnect(dispatch_uid="tests")
        meter_provider.shutdown()
        logger_provider.shutdown()
        tracer_provider.shutdown()


@pytest.fixture
def wsgi_client() -> Client:
    """Return a real Django WSGI test client."""

    from django.test import Client

    return Client()


@pytest.fixture
def asgi_client() -> AsyncClient:
    """Return a real Django ASGI test client."""

    from django.test import AsyncClient

    return AsyncClient()
