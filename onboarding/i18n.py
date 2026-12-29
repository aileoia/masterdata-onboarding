"""The two languages of the pages, and which of them a request gets."""

from enum import StrEnum
from functools import cache
from pathlib import Path

from babel.support import Translations
from starlette.requests import Request
from starlette.responses import Response

LOCALE_DIRECTORY: Path = Path(__file__).resolve().parent / "locale"
QUERY_PARAMETER: str = "lang"
COOKIE: str = "lang"
COOKIE_SECONDS: int = 365 * 24 * 60 * 60


class Language(StrEnum):
    GERMAN = "de"
    ENGLISH = "en"


def message_id(identifier: str) -> str:
    """Mark a message id in Python code, so that pybabel extract finds it."""
    return identifier


@cache
def load_translations(language: Language) -> Translations:
    path = LOCALE_DIRECTORY / language / "LC_MESSAGES" / "messages.mo"
    if not path.is_file():
        raise RuntimeError(
            f"{path} is missing: run pybabel compile --directory onboarding/locale"
        )
    with path.open("rb") as catalogue:
        return Translations(catalogue)


def text_in(language: Language, identifier: str) -> str:
    """A text in a language of choice, for what shows both."""
    return load_translations(language).gettext(identifier)


def language_named(value: str | None) -> Language | None:
    return Language(value) if value in set(Language) else None


def accepted_language(header: str) -> Language | None:
    """The preferred of our languages in an Accept-Language header."""
    best: Language | None = None
    best_quality = 0.0
    for entry in header.split(","):
        name, _, parameter = entry.strip().partition(";")
        language = language_named(name.strip().lower().partition("-")[0])
        try:
            quality = float(parameter.strip().removeprefix("q=") or 1)
        except ValueError:
            continue
        if language is not None and quality > best_quality:
            best, best_quality = language, quality
    return best


def request_language(request: Request) -> Language:
    return (
        language_named(request.query_params.get(QUERY_PARAMETER))
        or language_named(request.cookies.get(COOKIE))
        or accepted_language(request.headers.get("Accept-Language", ""))
        or Language.GERMAN
    )


def remember_language(request: Request, response: Response, secure: bool) -> None:
    """Keep a language chosen in the address for the pages that follow."""
    chosen = language_named(request.query_params.get(QUERY_PARAMETER))
    if chosen is not None:
        response.set_cookie(
            COOKIE,
            chosen,
            max_age=COOKIE_SECONDS,
            secure=secure,
            httponly=True,
            samesite="lax",
        )
