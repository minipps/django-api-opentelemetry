#!/usr/bin/env python3
"""Check that the built wheel sends all its telemetry to a real collector.

Runs ``smoke_app.py`` under uvicorn, makes a few requests, stops the server and
compares what the collector wrote to disk with what those requests should yield.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import django_api_opentelemetry

TELEMETRY = Path(os.environ.get("SMOKE_TELEMETRY_DIR", "/telemetry"))
ENDPOINT = os.environ.get("SMOKE_OTLP_ENDPOINT", "http://collector:4318")
SITE = "http://127.0.0.1:8000"
SECRET = "must-not-be-exported"

REQUESTS = [
    # path, request body, expected status, server span name
    ("/ok", None, 200, "GET ok"),
    ("/error", None, 500, "GET error"),
    ("/items/1", None, 200, "GET items/<item_id>"),
    (f"/items/{SECRET}", None, 422, "GET items/<item_id>"),
    ("/drf/ok", None, 200, "GET drf/ok"),
    ("/drf/items", {"item_id": SECRET}, 400, "POST drf/items"),
    ("/drf/error", None, 500, "GET drf/error"),
]
SPANS = Counter(name for *_, name in REQUESTS) + Counter(
    {
        "django_ninja.input_resolution": 2,
        "django_ninja.endpoint": 1,
        "django_ninja.serialization": 1,
        "django_drf.dispatch": 3,
        "django_drf.initial": 3,
        "django_drf.render": 2,  # Not for the error, which Django renders.
    }
)
LOGS = Counter(
    {
        "http.server.request.exception": 2,
        "django_ninja.validation.failed": 1,
        "django_drf.validation.failed": 1,
    }
)
METRICS = {"http.server.request.duration", "http.server.active_requests"}


def collected(signal: str, *keys: str) -> Iterator[dict[str, Any]]:
    """Yield our spans, metrics or log records from the collector's output."""
    for line in (TELEMETRY / f"{signal}.jsonl").read_text().splitlines():
        items = [json.loads(line)]
        for key in keys:
            items = [child for item in items for child in item.get(key, [])]
            if key.startswith("scope"):
                items = [
                    item
                    for item in items
                    if item["scope"]["name"] == "django_api_opentelemetry"
                ]
        yield from items


def check() -> None:
    spans = list(collected("traces", "resourceSpans", "scopeSpans", "spans"))
    logs = list(collected("logs", "resourceLogs", "scopeLogs", "logRecords"))
    metrics = list(collected("metrics", "resourceMetrics", "scopeMetrics", "metrics"))

    assert Counter(span["name"] for span in spans) == SPANS
    assert Counter(log["eventName"] for log in logs) == LOGS
    assert {metric["name"] for metric in metrics} == METRICS
    assert {log["spanId"] for log in logs} <= {span["spanId"] for span in spans}
    assert SECRET not in json.dumps([spans, logs, metrics])


def request(path: str, body: Any) -> int:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    try:
        return urllib.request.urlopen(
            urllib.request.Request(SITE + path, data, headers), timeout=5
        ).status
    except urllib.error.HTTPError as error:
        return error.code


def retry(action: Any, errors: tuple[type[Exception], ...], seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except errors:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


def main() -> None:
    package = django_api_opentelemetry.__file__
    assert "site-packages" in package, f"not testing the wheel but {package}"
    stale = [path for path in TELEMETRY.glob("*.jsonl") if path.stat().st_size]
    assert not stale, "old collector output found; run docker compose down -v"

    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "smoke_app:application"],
        cwd=Path(__file__).parent,
        env=os.environ
        | {
            "DJANGO_NINJA_OTEL_AUTO_CONFIGURE": "true",
            "OTEL_EXPORTER_OTLP_ENDPOINT": ENDPOINT,
        },
    )
    try:
        retry(
            lambda: socket.create_connection(("127.0.0.1", 8000)).close(),
            (OSError,),
            seconds=20,
        )
        for path, body, expected, _ in REQUESTS:
            assert request(path, body) == expected, path
    finally:
        server.terminate()
        server.wait(timeout=15)

    retry(check, (AssertionError, FileNotFoundError, ValueError), seconds=30)
    print(f"Smoke test passed for {package}")


if __name__ == "__main__":
    main()
