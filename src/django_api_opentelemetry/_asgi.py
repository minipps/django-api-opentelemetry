"""Flush telemetry when an ASGI server shuts down."""

from __future__ import annotations

import asyncio

from asgiref.typing import (
    ASGI3Application,
    ASGIReceiveCallable,
    ASGIReceiveEvent,
    ASGISendCallable,
    ASGISendEvent,
    Scope,
)

from ._export import shutdown


def instrument_asgi(application: ASGI3Application) -> ASGI3Application:
    """Flush telemetry at the end of the ASGI lifespan.

    Lifespan events go to the application first, so this can wrap one that
    handles them, such as django-asgi-lifespan. Django itself does not, and never
    hears that the server is stopping, so then this answers them instead.
    """

    async def instrumented(
        scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable
    ) -> None:
        if scope["type"] != "lifespan":
            await application(scope, receive, send)
            return

        received = False

        async def observed_receive() -> ASGIReceiveEvent:
            nonlocal received
            received = True
            return await receive()

        async def flushing_send(message: ASGISendEvent) -> None:
            # The server may exit as soon as it gets this message.
            if message["type"].startswith("lifespan.shutdown."):
                await asyncio.to_thread(shutdown)
            await send(message)

        try:
            await application(scope, observed_receive, flushing_send)
        except Exception:
            if received:
                raise
        if not received:
            # It gave up without looking at any event: it does not support them.
            await _answer_lifespan(receive, flushing_send)

    return instrumented


async def _answer_lifespan(
    receive: ASGIReceiveCallable, send: ASGISendCallable
) -> None:
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return
