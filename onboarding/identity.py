"""Who may open the staff pages: a login at Authentik and one of our groups."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from fastapi import Request, Response
from pydantic import AwareDatetime, BaseModel, ValidationError

from onboarding.clock import Clock

STAFF_PREFIX: str = "/admin"
LOGIN_PATH: str = "/admin/login"
CALLBACK_PATH: str = "/admin/callback"
OPEN_PATHS: frozenset[str] = frozenset({LOGIN_PATH, CALLBACK_PATH})
SESSION_KEY: str = "staff"
SESSION_LENGTH: timedelta = timedelta(hours=8)

logger: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Identity:
    username: str
    name: str
    email: str
    groups: frozenset[str]


class LoginFailed(Exception):
    """The login at Authentik did not end with an identity."""


class LoginRefused(Exception):
    """Somebody logged in who is in none of our groups."""


class LoginRequired(Exception):
    """A staff page was asked for without a valid login."""


class IdentityProvider(Protocol):
    async def start_login(self, request: Request) -> Response:
        """The redirect to the login page."""
        ...

    async def finish_login(self, request: Request) -> Identity:
        """Who came back from there; raises LoginFailed."""
        ...

    def logout_url(self) -> str:
        """Where a logout goes after the session here has ended."""
        ...


class StaffSession(BaseModel):
    """A login as the signed session cookie holds it."""

    username: str
    name: str
    email: str
    groups: frozenset[str]
    logged_in_at: AwareDatetime

    def identity(self) -> Identity:
        return Identity(self.username, self.name, self.email, self.groups)


class StaffGate:
    """A dependency of the whole application, so no staff page can forget it."""

    def __init__(self, allowed_groups: frozenset[str], clock: Clock) -> None:
        self.allowed_groups = allowed_groups
        self.clock = clock

    async def __call__(self, request: Request) -> None:
        path = request.url.path
        is_staff_page = path == STAFF_PREFIX or path.startswith(f"{STAFF_PREFIX}/")
        if is_staff_page and path not in OPEN_PATHS:
            self.staff(request)

    def staff(self, request: Request) -> Identity:
        """The staff member behind a request; raises LoginRequired."""
        try:
            session = StaffSession.model_validate(request.session.get(SESSION_KEY))
        except ValidationError:
            raise LoginRequired from None
        if not session.groups & self.allowed_groups or not self.is_current(
            session.logged_in_at
        ):
            raise LoginRequired
        return session.identity()

    def is_current(self, logged_in_at: datetime) -> bool:
        return self.clock() - logged_in_at < SESSION_LENGTH

    def admit(self, request: Request, identity: Identity) -> None:
        """Start a staff session, or refuse somebody in none of our groups."""
        # A new session also means a new token for the forms.
        request.session.clear()
        groups = identity.groups & self.allowed_groups
        if not groups:
            logger.warning("event=login_refused staff=%s", identity.username)
            raise LoginRefused
        # Only our groups: somebody can be in many, and a cookie holds 4 KB.
        request.session[SESSION_KEY] = StaffSession(
            username=identity.username,
            name=identity.name,
            email=identity.email,
            groups=groups,
            logged_in_at=self.clock(),
        ).model_dump(mode="json")
        logger.info("event=login staff=%s", identity.username)
