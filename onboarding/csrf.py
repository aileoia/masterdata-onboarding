"""Protection against forged forms: one random token per session."""

import hmac
import secrets

from fastapi import HTTPException, Request, status

SESSION_KEY: str = "csrf_token"
FORM_FIELD: str = "csrf_token"
SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


def csrf_token(request: Request) -> str:
    """The token of this session, made when a page first needs it."""
    known = request.session.get(SESSION_KEY)
    if isinstance(known, str):
        return known
    created = secrets.token_urlsafe(32)
    request.session[SESSION_KEY] = created
    return created


async def require_csrf_token(request: Request) -> None:
    """Refuse a request that may change something without the session's token.

    A dependency of the whole application, so no route can forget it.
    """
    if request.method in SAFE_METHODS:
        return
    expected = request.session.get(SESSION_KEY)
    presented = (await request.form()).get(FORM_FIELD)
    if (
        not isinstance(expected, str)
        or not isinstance(presented, str)
        or not hmac.compare_digest(expected.encode(), presented.encode())
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
