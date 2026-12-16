"""The ASGI lifespan wrapper."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from django_api_opentelemetry import _asgi, instrument_asgi


async def test_everything_but_lifespan_goes_to_django_unchanged() -> None:
    calls: list[tuple[Any, ...]] = []

    async def application(*args: Any) -> None:
        calls.append(args)

    args: Any = ({"type": "http", "path": "/"}, object(), object())
    await instrument_asgi(application)(*args)

    assert calls == [args]


async def test_lifespan_flushes_telemetry_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flushed_in: list[int] = []
    monkeypatch.setattr(
        _asgi, "shutdown", lambda: flushed_in.append(threading.get_ident())
    )
    received: asyncio.Queue[Any] = asyncio.Queue()
    sent: asyncio.Queue[Any] = asyncio.Queue()

    async def application(*args: Any) -> None:
        raise AssertionError("Django does not support lifespan events")

    lifespan: Any = {"type": "lifespan"}
    server = asyncio.create_task(
        instrument_asgi(application)(lifespan, received.get, sent.put)
    )
    await received.put({"type": "lifespan.startup"})
    assert await sent.get() == {"type": "lifespan.startup.complete"}
    assert flushed_in == []

    await received.put({"type": "lifespan.shutdown"})
    assert await sent.get() == {"type": "lifespan.shutdown.complete"}
    await asyncio.wait_for(server, timeout=1)
    assert len(flushed_in) == 1
    assert flushed_in[0] != threading.get_ident()
