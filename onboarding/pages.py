"""Rendering a page: a typed page object, its template, the visitor's language."""

from dataclasses import dataclass
from datetime import datetime
from functools import partial
from http import HTTPStatus
from typing import ClassVar
from zoneinfo import ZoneInfo

from babel.dates import format_date
from fastapi import Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment, PackageLoader, StrictUndefined

from onboarding.csrf import csrf_token
from onboarding.i18n import (
    Language,
    load_translations,
    message_id,
    remember_language,
    request_language,
)

LOCAL_TIME: ZoneInfo = ZoneInfo("Europe/Berlin")


@dataclass(frozen=True)
class Page:
    """What one template shows, available there as `page`."""

    template: ClassVar[str]


@dataclass(frozen=True)
class ErrorPage(Page):
    template: ClassVar[str] = "error.html"
    heading: str
    explanation: str


@dataclass(frozen=True)
class LoginNotice(Page):
    template: ClassVar[str] = "login_notice.html"
    heading: str
    explanation: str
    link_text: str
    link: str


ERROR_PAGES: dict[HTTPStatus, ErrorPage] = {
    HTTPStatus.BAD_REQUEST: ErrorPage(
        message_id("error.400.heading"), message_id("error.400.text")
    ),
    HTTPStatus.FORBIDDEN: ErrorPage(
        message_id("error.403.heading"), message_id("error.403.text")
    ),
    HTTPStatus.NOT_FOUND: ErrorPage(
        message_id("error.404.heading"), message_id("error.404.text")
    ),
    HTTPStatus.INTERNAL_SERVER_ERROR: ErrorPage(
        message_id("error.500.heading"), message_id("error.500.text")
    ),
}


def local_moment(moment: datetime, language: Language) -> str:
    local = moment.astimezone(LOCAL_TIME)
    day = format_date(local, format="medium", locale=language.value)
    return f"{day}, {local:%H:%M}"


def text_in(language: Language, identifier: str) -> str:
    """A text in a language of choice, for a page that shows both."""
    return load_translations(language).gettext(identifier)


def page_environment(language: Language) -> Environment:
    environment = Environment(
        loader=PackageLoader("onboarding"),
        autoescape=True,
        undefined=StrictUndefined,
        extensions=["jinja2.ext.i18n"],
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters["moment"] = partial(local_moment, language=language)
    environment.filters["moment_in"] = local_moment
    environment.globals["languages"] = list(Language)
    environment.globals["text_in"] = text_in
    environment.globals["message_id"] = message_id
    # The i18n extension adds this method when it is loaded, so the checker
    # cannot see it on the class.
    environment.install_gettext_translations(  # type: ignore[attr-defined]
        load_translations(language), newstyle=True
    )
    return environment


class Pages:
    def __init__(self, secure_cookies: bool) -> None:
        self.secure_cookies = secure_cookies
        self.environments: dict[Language, Environment] = {
            language: page_environment(language) for language in Language
        }

    def render(
        self, request: Request, page: Page, status_code: int = 200
    ) -> HTMLResponse:
        language = request_language(request)
        template = self.environments[language].get_template(page.template)
        response = HTMLResponse(
            template.render(
                page=page,
                language=language,
                csrf_token=partial(csrf_token, request),
            ),
            status_code=status_code,
        )
        remember_language(request, response, self.secure_cookies)
        return response

    def render_error(self, request: Request, status_code: int) -> HTMLResponse:
        fallback = (
            HTTPStatus.INTERNAL_SERVER_ERROR
            if status_code >= 500
            else HTTPStatus.BAD_REQUEST
        )
        page = ERROR_PAGES.get(HTTPStatus(status_code), ERROR_PAGES[fallback])
        return self.render(request, page, status_code)
