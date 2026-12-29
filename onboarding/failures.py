"""An exception nobody expected: a page for the visitor, a log line without data."""

import logging
import traceback
from collections.abc import Callable
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SHOWN_FRAMES: int = 6

logger: logging.Logger = logging.getLogger(__name__)


def raised_at(error: Exception) -> str:
    """The last calls before the exception, the innermost last."""
    frames = traceback.extract_tb(error.__traceback__)[-SHOWN_FRAMES:]
    return ">".join(f"{Path(frame.filename).name}:{frame.lineno}" for frame in frames)


class FailureMiddleware:
    """Keep an exception from the web server, which would log its message.

    The message of an exception often holds the value that caused it.
    """

    def __init__(self, app: ASGIApp, error_page: Callable[[Request], Response]) -> None:
        self.app = app
        self.error_page = error_page

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def watched_send(message: Message) -> None:
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, receive, watched_send)
        except Exception as error:
            logger.error(
                "event=failure error=%s at=%s", type(error).__name__, raised_at(error)
            )
            if not started:
                await self.error_page(Request(scope))(scope, receive, send)
