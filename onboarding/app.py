"""The web application, put together from its settings and dependencies."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from onboarding.approval import Approvals
from onboarding.checks import MasterDataFactory
from onboarding.clock import Clock
from onboarding.csrf import SAFE_METHODS, require_csrf_token
from onboarding.database import database_url, open_engine, session_factory
from onboarding.identity import (
    LOGIN_PATH,
    SESSION_LENGTH,
    IdentityProvider,
    LoginFailed,
    LoginRefused,
    LoginRequired,
    StaffGate,
)
from onboarding.failures import FailureMiddleware
from onboarding.housekeeping import housekeeping_loop
from onboarding.i18n import message_id
from onboarding.mail import Mailer, WelcomeMails
from onboarding.pages import LoginNotice, Pages
from onboarding.routes import health
from onboarding.routes.admin import admin_router
from onboarding.routes.applications import applications_router
from onboarding.routes.parent import parent_router
from onboarding.security_headers import (
    BodyLimitMiddleware,
    SecurityHeadersMiddleware,
)
from onboarding.settings import Settings

STATIC_DIRECTORY: Path = Path(__file__).resolve().parent / "static"

logger: logging.Logger = logging.getLogger(__name__)


def add_error_pages(application: FastAPI, pages: Pages, logout_url: str) -> None:
    def refused(request: Request, error: Exception) -> Response:
        status_code = error.status_code if isinstance(error, HTTPException) else 500
        response = pages.render_error(request, status_code)
        if isinstance(error, HTTPException) and error.headers:
            response.headers.update(error.headers)
        return response

    def invalid(request: Request, _error: Exception) -> Response:
        # FastAPI's own answer would repeat the submitted values.
        return pages.render_error(request, 400)

    def login_required(request: Request, _error: Exception) -> Response:
        if request.method in SAFE_METHODS:
            return RedirectResponse(LOGIN_PATH, status.HTTP_303_SEE_OTHER)
        notice = LoginNotice(
            message_id("login.required.heading"),
            message_id("login.required.text"),
            message_id("login.again"),
            LOGIN_PATH,
        )
        return pages.render(request, notice, status.HTTP_401_UNAUTHORIZED)

    def login_failed(request: Request, error: Exception) -> Response:
        logger.warning("event=login_failed error=%s", error)
        notice = LoginNotice(
            message_id("login.failed.heading"),
            message_id("login.failed.text"),
            message_id("login.again"),
            LOGIN_PATH,
        )
        return pages.render(request, notice, status.HTTP_401_UNAUTHORIZED)

    def login_refused(request: Request, _error: Exception) -> Response:
        notice = LoginNotice(
            message_id("login.refused.heading"),
            message_id("login.refused.text"),
            message_id("login.other_account"),
            logout_url,
        )
        return pages.render(request, notice, status.HTTP_403_FORBIDDEN)

    application.add_exception_handler(HTTPException, refused)
    application.add_exception_handler(RequestValidationError, invalid)
    application.add_exception_handler(LoginRequired, login_required)
    application.add_exception_handler(LoginFailed, login_failed)
    application.add_exception_handler(LoginRefused, login_refused)


def create_app(
    settings: Settings,
    identity_provider: IdentityProvider,
    mailer: Mailer,
    master_data: MasterDataFactory,
    clock: Clock,
) -> FastAPI:
    engine = open_engine(database_url(settings.database_path))

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
        running = asyncio.create_task(housekeeping_loop(engine, sessions, clock))
        yield
        running.cancel()
        with suppress(asyncio.CancelledError):
            await running
        engine.dispose()

    sessions = session_factory(engine)
    gate = StaffGate(settings.allowed_groups, clock)
    application = FastAPI(
        title="masterdata-onboarding",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
        # In this order: without a login the answer is 401, not "wrong token".
        dependencies=[Depends(gate), Depends(require_csrf_token)],
    )
    pages = Pages(settings)
    add_error_pages(application, pages, identity_provider.logout_url())
    application.include_router(health.router)
    application.include_router(
        admin_router(
            settings,
            pages,
            sessions,
            identity_provider,
            gate,
            clock,
        )
    )
    approvals = Approvals(
        engine,
        sessions,
        master_data,
        mailer,
        WelcomeMails(
            settings.mail_from,
            settings.notify_email,
            settings.association_name,
            settings.recovery_url,
        ),
        clock,
    )
    application.include_router(
        applications_router(pages, sessions, master_data, approvals, gate, clock)
    )
    application.include_router(parent_router(settings, pages, sessions, mailer, clock))
    application.mount("/static", StaticFiles(directory=STATIC_DIRECTORY), "static")

    # The middleware added last sees a request first.
    application.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie="onboarding_session",
        max_age=int(SESSION_LENGTH.total_seconds()),
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    application.add_middleware(BodyLimitMiddleware)
    application.add_middleware(
        FailureMiddleware,
        error_page=lambda request: pages.render_error(request, 500),
    )
    application.add_middleware(SecurityHeadersMiddleware)
    return application
