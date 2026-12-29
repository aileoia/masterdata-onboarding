"""Headers on every response, and the limit on the size of a request."""

from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    (
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    # Keeps the token of an invite link out of the Referer header.
    ("Referrer-Policy", "no-referrer"),
)
MAXIMUM_BODY_BYTES: int = 64 * 1024


def set_security_headers(headers: MutableHeaders) -> None:
    for name, value in SECURITY_HEADERS:
        headers[name] = value
    # Every page shows personal data or a token.
    if headers.get("Content-Type", "").startswith("text/html"):
        headers["Cache-Control"] = "no-store"


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                set_security_headers(MutableHeaders(scope=message))
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Answer 413 to a body above the limit, before anything parses it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        body = bytearray()
        more_expected = True
        while more_expected:
            message = await receive()
            if message["type"] != "http.request":
                return  # The client went away.
            body += message.get("body", b"")
            more_expected = message.get("more_body", False)
            if len(body) > MAXIMUM_BODY_BYTES:
                refusal = PlainTextResponse(
                    "Die Anfrage ist zu groß. / The request is too large.\n",
                    status_code=413,
                )
                await refusal(scope, receive, send)
                return

        delivered = False

        async def receive_again() -> Message:
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, receive_again, send)
