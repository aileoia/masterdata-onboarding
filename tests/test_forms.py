from datetime import date

import pytest

from masterdata.model import MembershipStatus
from onboarding.forms import ApplicationForm, FormErrors, check_form
from tests.families import SECOND_GUARDIAN, children, typed

TODAY: date = date(2027, 1, 8)


def accepted(changes: dict[str, str]) -> ApplicationForm:
    checked = check_form(typed(changes), TODAY)
    assert isinstance(checked, ApplicationForm), checked
    return checked


def refused(changes: dict[str, str]) -> FormErrors:
    checked = check_form(typed(changes), TODAY)
    assert not isinstance(checked, ApplicationForm)
    return checked


def test_a_family_with_one_guardian() -> None:
    form = accepted({})

    (guardian,) = form.guardians
    assert guardian.birth_date == date(1990, 2, 3)
    assert guardian.membership is MembershipStatus.PAYING_VOTING
    assert guardian.iban == "DE89370400440532013000"
    assert form.children[0].planned_entry_date == date(2027, 3, 1)


def test_optional_fields_may_be_empty() -> None:
    form = accepted(
        {"guardians.0.phone": "", "children.0.planned_entry_date": "", "note": ""}
    )

    assert form.guardians[0].phone is None
    assert form.children[0].planned_entry_date is None
    assert form.note == ""


def test_two_guardians_and_six_children() -> None:
    form = accepted(SECOND_GUARDIAN | children(6))

    assert [guardian.first_name for guardian in form.guardians] == ["Anna", "Paul"]
    assert len(form.children) == 6


def test_a_checked_form_survives_storing() -> None:
    form = accepted(SECOND_GUARDIAN | {"guardians.0.phone": ""})

    assert ApplicationForm.model_validate_json(form.model_dump_json()) == form


def test_spaces_around_a_value_do_not_count() -> None:
    form = accepted({"guardians.0.first_name": "  Anna ", "note": "  "})

    assert form.guardians[0].first_name == "Anna"
    assert form.note == ""


@pytest.mark.parametrize(
    ("path", "value", "error"),
    [
        ("household.street", "", "error.required"),
        ("household.street", "a" * 201, "error.too_long"),
        ("household.postal_code", "", "error.required"),
        ("household.postal_code", "1099", "error.postal_code"),
        ("household.postal_code", "010999", "error.postal_code"),
        ("household.postal_code", "O1099", "error.postal_code"),
        ("household.city", "", "error.required"),
        ("household.city", "a" * 201, "error.too_long"),
        ("guardians.0.first_name", "", "error.required"),
        ("guardians.0.first_name", "a" * 101, "error.too_long"),
        ("guardians.0.first_name", "Anna\nBcc: x", "error.too_long"),
        ("guardians.0.last_name", "", "error.required"),
        ("guardians.0.last_name", "a" * 101, "error.too_long"),
        ("guardians.0.birth_date", "", "error.required"),
        ("guardians.0.birth_date", "3.2.1990", "error.date"),
        ("guardians.0.birth_date", "19900203", "error.date"),
        ("guardians.0.birth_date", "1990-02-30", "error.date"),
        ("guardians.0.birth_date", "2027-01-09", "error.date_in_the_future"),
        ("guardians.0.email", "", "error.required"),
        ("guardians.0.email", "anna", "error.email"),
        ("guardians.0.phone", "0351 12 ext. 3", "error.phone"),
        ("guardians.0.phone", "1" * 41, "error.phone"),
        ("guardians.0.membership", "", "error.required"),
        ("guardians.0.membership", "sponsor", "error.membership"),
        ("guardians.0.membership", "king", "error.membership"),
        ("guardians.0.membership", "none", "error.no_paying_member"),
        ("guardians.0.iban", "", "error.iban_required"),
        ("guardians.0.iban", "DE88370400440532013000", "error.iban"),
        ("guardians.0.iban", "370400440532013000", "error.iban"),
        ("children.0.first_name", "", "error.required"),
        ("children.0.first_name", "a" * 101, "error.too_long"),
        ("children.0.last_name", "", "error.required"),
        ("children.0.birth_date", "", "error.required"),
        ("children.0.birth_date", "2027-01-09", "error.date_in_the_future"),
        ("children.0.planned_entry_date", "soon", "error.date"),
        ("children.0.planned_entry_date", "2025-06-06", "error.entry_before_birth"),
        ("privacy_consent", "", "error.privacy_consent"),
        ("note", "a" * 1001, "error.too_long"),
    ],
)
def test_a_field_against_its_rule(path: str, value: str, error: str) -> None:
    changes = {path: value}
    if path == "children.0.birth_date" and value:
        # Only the birth date is meant here, not the entry before it.
        changes["children.0.planned_entry_date"] = ""

    assert refused(changes) == {path: error}


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("household.street", "a" * 200),
        ("guardians.0.first_name", "a" * 100),
        ("guardians.0.birth_date", "2027-01-08"),
        ("guardians.0.phone", "1" * 40),
        ("children.0.planned_entry_date", "2025-06-07"),
        ("note", "a" * 1000),
    ],
)
def test_a_field_at_its_limit(path: str, value: str) -> None:
    accepted({path: value})


def test_seven_children_are_too_many() -> None:
    assert refused(children(7)) == {"children": "error.too_many_children"}


def test_a_household_without_a_paying_member() -> None:
    changes = SECOND_GUARDIAN | {"guardians.0.membership": "non_paying_voting"}

    assert refused(changes) == {"guardians.0.membership": "error.no_paying_member"}


def test_the_second_guardian_may_be_the_paying_one() -> None:
    accepted(
        SECOND_GUARDIAN
        | {
            "guardians.0.membership": "none",
            "guardians.0.iban": "",
            "guardians.1.membership": "paying_voting",
            "guardians.1.iban": "DE89370400440532013000",
        }
    )


def test_an_iban_that_is_not_needed_must_be_valid_all_the_same() -> None:
    changes = SECOND_GUARDIAN | {"guardians.1.iban": "DE00"}

    assert refused(changes) == {"guardians.1.iban": "error.iban"}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("anna.beispiel@example.com", "Anna.Beispiel@EXAMPLE.com"),
        ("anna@bücher.example", "anna@xn--bcher-kva.example"),
    ],
)
def test_both_guardians_with_the_same_email(first: str, second: str) -> None:
    changes = SECOND_GUARDIAN | {
        "guardians.0.email": first,
        "guardians.1.email": second,
    }

    assert refused(changes) == {"guardians.1.email": "error.email_duplicate"}


def test_an_address_with_a_name_is_refused() -> None:
    changes = SECOND_GUARDIAN | {
        "guardians.1.email": "Paul <anna.beispiel@example.com>"
    }

    assert refused(changes) == {"guardians.1.email": "error.email"}


def test_a_line_break_in_the_note_counts_once() -> None:
    note = "\r\n".join(["a" * 99] * 10)

    assert accepted({"note": note}).note == note.replace("\r\n", "\n")


@pytest.mark.parametrize("path", [path for path in SECOND_GUARDIAN])
def test_a_half_filled_second_guardian(path: str) -> None:
    errors = refused({path: SECOND_GUARDIAN[path]})

    assert errors == {
        other: "error.required" for other in SECOND_GUARDIAN if other != path
    }


def test_every_error_is_reported_at_once() -> None:
    errors = refused(
        {
            "household.postal_code": "1",
            "guardians.0.membership": "none",
            "children.0.birth_date": "2030-01-01",
            "children.0.planned_entry_date": "",
        }
    )

    assert errors == {
        "household.postal_code": "error.postal_code",
        "guardians.0.membership": "error.no_paying_member",
        "children.0.birth_date": "error.date_in_the_future",
    }


@pytest.mark.parametrize("count", ["", "0", "-1", "nine", "99"])
def test_a_forged_number_of_children_is_one(count: str) -> None:
    assert len(typed({"child_count": count}).children) == 1
