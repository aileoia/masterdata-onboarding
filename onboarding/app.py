"""The web application, put together from its settings and dependencies."""

from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from onboarding.csrf import require_csrf_token
from onboarding.pages import Pages
from onboarding.routes import health
from onboarding.security_headers import (
    BodyLimitMiddleware,
    SecurityHeadersMiddleware,
    set_security_headers,
)
from onboarding.settings import Settings

STATIC_DIRECTORY: Path = Path(__file__).resolve().parent / "static"
SESSION_SECONDS: int = 8 * 60 * 60


def add_error_pages(application: FastAPI, pages: Pages) -> None:
    def refused(request: Request, error: Exception) -> Response:
        status_code = error.status_code if isinstance(error, HTTPException) else 500
        response = pages.render_error(request, status_code)
        if isinstance(error, HTTPException) and error.headers:
            response.headers.update(error.headers)
        return response

    def invalid(request: Request, _error: Exception) -> Response:
        # FastAPI's own answer would repeat the submitted values.
        return pages.render_error(request, 400)

    def failed(request: Request, _error: Exception) -> Response:
        # Starlette sends this one from outside every middleware.
        response = pages.render_error(request, 500)
        set_security_headers(response.headers)
        return response

    application.add_exception_handler(HTTPException, refused)
    application.add_exception_handler(RequestValidationError, invalid)
    application.add_exception_handler(Exception, failed)


def create_app(settings: Settings) -> FastAPI:
    application = FastAPI(
        title="masterdata-onboarding",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        dependencies=[Depends(require_csrf_token)],
    )
    pages = Pages(settings.secure_cookies)
    add_error_pages(application, pages)
    application.include_router(health.router)
    application.mount("/static", StaticFiles(directory=STATIC_DIRECTORY), "static")

    # The middleware added last sees a request first.
    application.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie="onboarding_session",
        max_age=SESSION_SECONDS,
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    application.add_middleware(BodyLimitMiddleware)
    application.add_middleware(SecurityHeadersMiddleware)
    return application
