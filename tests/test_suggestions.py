from datetime import date

import pytest

from onboarding.forms import ApplicationForm, check_form
from onboarding.suggestions import (
    suggested_household_name,
    suggested_school_entry_year,
    suggested_username,
    suggested_usernames,
)
from tests.families import SECOND_GUARDIAN, typed

TODAY: date = date(2027, 1, 8)


def family(changes: dict[str, str]) -> ApplicationForm:
    form = check_form(typed(changes), TODAY)
    assert isinstance(form, ApplicationForm)
    return form


@pytest.mark.parametrize(
    ("first_name", "last_name", "username"),
    [
        ("Anna", "Beispiel", "anna.beispiel"),
        ("Jörg", "Weiß", "joerg.weiss"),
        ("JÖRG", "GROẞMANN", "joerg.grossmann"),
        ("Jo\u0308rg", "Müller", "joerg.mueller"),
        ("Zoë", "Núñez", "zoe.nunez"),
        ("Anna Lena", "Meyer-Schmidt", "anna-lena.meyer-schmidt"),
        ("Anna  -  Lena", "O'Neill", "anna-lena.oneill"),
        ("Dr. Eva", "von der Aue", "dr.eva.von-der-aue"),
        ("李", "Wang", "wang"),
        ("李", "王", "eltern"),
        ("A" * 40, "B" * 40, "a" * 40 + "." + "b" * 9),
    ],
)
def test_the_username_is_first_and_last_name(
    first_name: str, last_name: str, username: str
) -> None:
    assert suggested_username(first_name, last_name, set()) == username


def test_a_taken_username_gets_a_number() -> None:
    taken = {"anna.beispiel", "anna.beispiel2"}

    assert suggested_username("Anna", "Beispiel", taken) == "anna.beispiel3"
    long = suggested_username("A" * 60, "B", {"a" * 50})
    assert long == "a" * 49 + "2"


def test_two_guardians_of_one_name_differ() -> None:
    form = family(
        SECOND_GUARDIAN
        | {"guardians.1.first_name": "Anna", "guardians.1.last_name": "Beispiel"}
    )

    assert suggested_usernames(form.guardians, set()) == [
        "anna.beispiel",
        "anna.beispiel2",
    ]


@pytest.mark.parametrize(
    ("birth_date", "year"),
    [(date(2021, 6, 30), 2027), (date(2021, 7, 1), 2028)],
)
def test_the_school_entry_year_turns_after_june(birth_date: date, year: int) -> None:
    assert suggested_school_entry_year(birth_date) == year


def test_the_household_has_each_last_name_once() -> None:
    same = SECOND_GUARDIAN | {"guardians.1.last_name": "Beispiel"}

    assert suggested_household_name(family(SECOND_GUARDIAN)) == "Beispiel / Muster"
    assert suggested_household_name(family(same)) == "Beispiel"
