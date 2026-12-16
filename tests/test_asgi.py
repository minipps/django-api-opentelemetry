"""The ASGI lifespan wrapper."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from django.core.asgi import get_asgi_application

from django_api_opentelemetry import _asgi, instrument_asgi

#: What happened, in order.
EVENTS: list[str] = []


@pytest.fixture(autouse=True)
def flushed_in(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The threads that telemetry was flushed in."""
    threads: list[int] = []

    def shutdown() -> None:
        threads.append(threading.get_ident())
        EVENTS.append("telemetry flushed")

    EVENTS.clear()
    monkeypatch.setattr(_asgi, "shutdown", shutdown)
    return threads


async def run_server(application: Callable[..., Any]) -> dict[str, Any]:
    """Start and stop an application like an ASGI server does."""
    received: asyncio.Queue[Any] = asyncio.Queue()
    sent: asyncio.Queue[Any] = asyncio.Queue()
    scope: dict[str, Any] = {"type": "lifespan", "state": {}}

    async def send(message: Any) -> None:
        EVENTS.append(message["type"])
        await sent.put(message)

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        tasks.create_task(application(scope, received.get, send))
        for message in ("lifespan.startup", "lifespan.shutdown"):
            await received.put({"type": message})
            await sent.get()
    return scope["state"]


async def test_everything_but_lifespan_goes_to_django_unchanged() -> None:
    calls: list[tuple[Any, ...]] = []

    async def application(*args: Any) -> None:
        calls.append(args)

    args: Any = ({"type": "http", "path": "/"}, object(), object())
    await instrument_asgi(application)(*args)

    assert calls == [args]


async def ignores_lifespan(scope: Any, receive: Any, send: Any) -> None:
    pass


@pytest.mark.parametrize("make", [get_asgi_application, lambda: ignores_lifespan])
async def test_answers_for_applications_without_lifespan(
    make: Callable[[], Any], flushed_in: list[int]
) -> None:
    await run_server(instrument_asgi(make()))

    assert EVENTS == [
        "lifespan.startup.complete",
        "telemetry flushed",
        "lifespan.shutdown.complete",
    ]
    assert flushed_in != [threading.get_ident()], "this would block the event loop"


async def test_works_with_django_asgi_lifespan() -> None:
    lifespan = pytest.importorskip("django_asgi_lifespan.asgi")
    from django_asgi_lifespan.register import register_lifespan_manager
    from django_asgi_lifespan.signals import asgi_lifespan

    @asynccontextmanager
    async def http_client() -> AsyncIterator[dict[str, str]]:
        EVENTS.append("client opened")
        yield {"client": "open"}
        EVENTS.append("client closed")

    register_lifespan_manager(context_manager=http_client)
    try:
        state = await run_server(instrument_asgi(lifespan.get_asgi_application()))
    finally:
        asgi_lifespan.receivers.clear()

    assert state == {"client": "open"}
    assert EVENTS == [
        "client opened",
        "lifespan.startup.complete",
        "client closed",
        "telemetry flushed",
        "lifespan.shutdown.complete",
    ]


async def test_startup_errors_are_left_to_the_server() -> None:
    async def application(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        raise RuntimeError("database is down")

    async def receive() -> Any:
        return {"type": "lifespan.startup"}

    scope: Any = {"type": "lifespan"}
    send: Any = None
    with pytest.raises(RuntimeError, match="database is down"):
        async with asyncio.timeout(5):
            await instrument_asgi(application)(scope, receive, send)
