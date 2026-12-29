"""Rendering a page: a typed page object, its template, the visitor's language."""

from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from http import HTTPStatus
from typing import ClassVar

from babel.dates import format_date
from fastapi import Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment, PackageLoader, StrictUndefined

from onboarding.clock import LOCAL_TIME
from onboarding.csrf import csrf_token
from onboarding.i18n import (
    Language,
    load_translations,
    message_id,
    remember_language,
    request_language,
    text_in,
)
from onboarding.settings import Settings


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
    HTTPStatus.CONFLICT: ErrorPage(
        message_id("error.409.heading"), message_id("error.409.text")
    ),
    HTTPStatus.INTERNAL_SERVER_ERROR: ErrorPage(
        message_id("error.500.heading"), message_id("error.500.text")
    ),
}


def local_day(day: date, language: Language) -> str:
    return format_date(day, format="medium", locale=language.value)


def local_moment(moment: datetime, language: Language) -> str:
    local = moment.astimezone(LOCAL_TIME)
    return f"{local_day(local, language)}, {local:%H:%M}"


def page_environment(language: Language, association_name: str) -> Environment:
    environment = Environment(
        loader=PackageLoader("onboarding"),
        autoescape=True,
        undefined=StrictUndefined,
        extensions=["jinja2.ext.i18n"],
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters["moment"] = partial(local_moment, language=language)
    environment.filters["day"] = partial(local_day, language=language)
    environment.filters["moment_in"] = local_moment
    environment.globals["association_name"] = association_name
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
    def __init__(self, settings: Settings) -> None:
        self.secure_cookies = settings.secure_cookies
        self.environments: dict[Language, Environment] = {
            language: page_environment(language, settings.association_name)
            for language in Language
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
