"""Flush telemetry when an ASGI server shuts down."""

from __future__ import annotations

import asyncio

from asgiref.typing import (
    ASGI3Application,
    ASGIReceiveCallable,
    ASGISendCallable,
    Scope,
)

from ._export import shutdown


def instrument_asgi(application: ASGI3Application) -> ASGI3Application:
    """Add ASGI lifespan support to Django's application.

    Django does not handle lifespan events, so it never hears that the server is
    stopping. This answers them, and flushes telemetry on shutdown. Everything
    else goes to Django unchanged.
    """

    async def instrumented(
        scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable
    ) -> None:
        if scope["type"] != "lifespan":
            await application(scope, receive, send)
            return
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await asyncio.to_thread(shutdown)
                await send({"type": "lifespan.shutdown.complete"})
                return

    return instrumented
