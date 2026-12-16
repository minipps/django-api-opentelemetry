"""Optional OTLP/HTTP export, set up on the first request of each process."""

from __future__ import annotations

import atexit
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from opentelemetry import metrics, trace

try:
    from opentelemetry import logs
except ImportError:  # OpenTelemetry < 1.46
    from opentelemetry import _logs as logs

if TYPE_CHECKING:
    from ._config import Config

_SHUTDOWN_TIMEOUT = 5.0

_logger = logging.getLogger(__name__)
_lock = threading.Lock()
_configured = False
_owned: list[Any] = []  # The providers and exporters we have to shut down.


def configure_export(config: Config) -> None:
    """Send telemetry to the OTLP endpoint named by the environment, once.

    This waits for the first request so that pre-forking servers create their
    exporter threads in the workers and not in the parent process.
    """
    global _configured
    if _configured or not config.auto_configure:
        return
    with _lock:
        if _configured:
            return
        for signal, enabled, setup in (
            ("traces", config.tracing, _export_traces),
            ("metrics", config.metrics, _export_metrics),
            ("logs", config.logs, _export_logs),
        ):
            if not enabled or not _export_requested(signal):
                continue
            try:
                setup(config)
            except ImportError:
                _logger.warning(
                    "Cannot export %s: install django-api-opentelemetry[otlp]", signal
                )
            except Exception:
                _logger.warning("Cannot export %s", signal, exc_info=True)
        atexit.register(shutdown)
        _configured = True


def shutdown() -> None:
    """Flush and stop the exporters this package created.

    Waits a few seconds at most, so an unreachable collector cannot hold up a
    deploy. Calling it again does nothing, and providers created by the
    application are left alone.
    """
    with _lock:
        owned = _owned.copy()
        _owned.clear()
    threads = [threading.Thread(target=item.shutdown, daemon=True) for item in owned]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + _SHUTDOWN_TIMEOUT
    for thread in threads:
        thread.join(max(0, deadline - time.monotonic()))
    if any(thread.is_alive() for thread in threads):
        _logger.warning(
            "Some telemetry was not exported within %s seconds", _SHUTDOWN_TIMEOUT
        )


def _export_requested(signal: str) -> bool:
    """Check the standard OpenTelemetry variables for one signal."""

    def env(name: str) -> str:
        return os.environ.get(name, "").strip()

    def otlp_env(name: str) -> str:
        specific = env(f"OTEL_EXPORTER_OTLP_{signal.upper()}_{name}")
        return specific or env(f"OTEL_EXPORTER_OTLP_{name}")

    exporter = env(f"OTEL_{signal.upper()}_EXPORTER").lower() or "otlp"
    if exporter == "none" or not otlp_env("ENDPOINT"):
        return False
    if exporter != "otlp":
        _logger.warning("Cannot export %s: only the otlp exporter is supported", signal)
        return False
    if otlp_env("PROTOCOL").lower() not in ("", "http/protobuf"):
        _logger.warning(
            "Cannot export %s: only the http/protobuf protocol is supported", signal
        )
        return False
    return True


def _export_traces(config: Config) -> None:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    def create_provider(processor: BatchSpanProcessor) -> TracerProvider:
        provider = TracerProvider(shutdown_on_exit=False)
        provider.add_span_processor(processor)
        return provider

    _connect(
        BatchSpanProcessor(OTLPSpanExporter()),
        config.tracer_provider,
        "add_span_processor",
        create_provider,
        trace.get_tracer_provider,
        trace.set_tracer_provider,
    )


def _export_metrics(config: Config) -> None:
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
        OTLPMetricExporter,
    )
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

    _connect(
        PeriodicExportingMetricReader(OTLPMetricExporter()),
        config.meter_provider,
        "add_metric_reader",
        lambda reader: MeterProvider([reader], shutdown_on_exit=False),
        metrics.get_meter_provider,
        metrics.set_meter_provider,
    )


def _export_logs(config: Config) -> None:
    try:
        from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
    except ImportError:  # OpenTelemetry < 1.46
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.sdk._logs import LoggerProvider
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

    def create_provider(processor: BatchLogRecordProcessor) -> LoggerProvider:
        provider = LoggerProvider(shutdown_on_exit=False)
        provider.add_log_record_processor(processor)
        return provider

    _connect(
        BatchLogRecordProcessor(OTLPLogExporter()),
        config.logger_provider,
        "add_log_record_processor",
        create_provider,
        logs.get_logger_provider,
        logs.set_logger_provider,
    )


def _connect(
    exporter: Any,
    configured_provider: Any,
    add_method: str,
    create_provider: Callable[[Any], Any],
    get_global: Callable[[], Any],
    set_global: Callable[[Any], None],
) -> None:
    """Attach an exporter to the application's provider, or to a new global one."""
    provider = get_global() if configured_provider is None else configured_provider
    add = getattr(provider, add_method, None)
    if add is not None:
        add(exporter)
        _owned.append(exporter)
        return

    if configured_provider is None:
        provider = create_provider(exporter)
        set_global(provider)  # Ignored if the application already set one.
        if get_global() is provider:
            _owned.append(provider)
            return

    exporter.shutdown()
    raise RuntimeError(f"the configured provider has no {add_method}() method")
