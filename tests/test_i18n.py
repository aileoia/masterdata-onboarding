from pathlib import Path

import pytest
from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import read_po
from fastapi.testclient import TestClient

from onboarding.i18n import LOCALE_DIRECTORY, Language, accepted_language

GERMAN_HEADING: str = "Seite nicht gefunden"
ENGLISH_HEADING: str = "Page not found"


def catalogue(language: Language) -> Catalog:
    source = LOCALE_DIRECTORY / language / "LC_MESSAGES" / "messages.po"
    with source.open("rb") as readable:
        return read_po(readable, locale=language.value)


def used_messages() -> set[str]:
    found = extract_from_dir(
        Path(LOCALE_DIRECTORY).parent,
        method_map=[("**.py", "python"), ("templates/**", "jinja2")],
        keywords={"_": None, "gettext": None, "message_id": None},
    )
    return {message for _, _, message, _, _ in found if isinstance(message, str)}


@pytest.mark.parametrize("language", list(Language))
def test_the_catalogue_translates_exactly_what_is_used(language: Language) -> None:
    translated = {
        message.id
        for message in catalogue(language)
        if message.id and message.string and not message.fuzzy
    }

    assert translated == used_messages()


def test_german_is_the_default(client: TestClient) -> None:
    page = client.get("/unknown").text

    assert GERMAN_HEADING in page
    assert '<html lang="de">' in page


def test_the_browser_language_is_respected(client: TestClient) -> None:
    page = client.get("/unknown", headers={"Accept-Language": "en-GB,en;q=0.9"}).text

    assert ENGLISH_HEADING in page


def test_a_chosen_language_is_remembered(client: TestClient) -> None:
    assert ENGLISH_HEADING in client.get("/unknown?lang=en").text
    assert ENGLISH_HEADING in client.get("/unknown").text
    assert GERMAN_HEADING in client.get("/unknown?lang=de").text
    assert GERMAN_HEADING in client.get("/unknown").text


def test_an_unknown_language_is_ignored(client: TestClient) -> None:
    answer = client.get("/unknown?lang=fr")

    assert GERMAN_HEADING in answer.text
    assert "lang=" not in answer.headers.get("Set-Cookie", "")


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("", None),
        ("fr", None),
        ("de-DE,de;q=0.9,en;q=0.8", Language.GERMAN),
        ("de;q=0.3, en;q=0.8", Language.ENGLISH),
        ("fr, en;q=0.5", Language.ENGLISH),
        ("en;q=nonsense, de;q=0.1", Language.GERMAN),
    ],
)
def test_accepted_language(header: str, expected: Language | None) -> None:
    assert accepted_language(header) == expected
