"""What the staff add to an application: the typed text and the checked values."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Annotated

from pydantic import BeforeValidator, Field, ValidationError
from starlette.datastructures import FormData

from onboarding.forms import (
    LINE,
    MAXIMUM_ADDRESS_LENGTH,
    ApplicationForm,
    Day,
    FormErrors,
    FormModel,
    field_errors,
    none_if_empty,
    optional_iso_date,
    submitted_text,
)
from onboarding.i18n import message_id
from onboarding.suggestions import (
    MAXIMUM_USERNAME_LENGTH,
    suggested_household_name,
    suggested_school_entry_year,
    suggested_usernames,
)

EARLIEST_SCHOOL_ENTRY_YEAR: int = 2000
LATEST_SCHOOL_ENTRY_YEAR: int = 2100


@dataclass
class ChildReviewFields:
    kita_group: str
    school_entry_year: str
    entry_date: str


@dataclass
class GuardianReviewFields:
    username: str
    gets_login: bool
    membership_since: str


@dataclass
class ReviewFields:
    household_name: str
    guardians: list[GuardianReviewFields]
    children: list[ChildReviewFields]


type Username = Annotated[
    str,
    Field(pattern=r"^[a-z0-9]+([.-][a-z0-9]+)*$", max_length=MAXIMUM_USERNAME_LENGTH),
]
type SchoolEntryYear = Annotated[
    int, Field(ge=EARLIEST_SCHOOL_ENTRY_YEAR, le=LATEST_SCHOOL_ENTRY_YEAR)
]


class ChildReview(FormModel):
    kita_group: Annotated[str | None, BeforeValidator(none_if_empty)]
    school_entry_year: Annotated[SchoolEntryYear | None, BeforeValidator(none_if_empty)]
    entry_date: Annotated[date | None, BeforeValidator(optional_iso_date)]


class GuardianReview(FormModel):
    username: Annotated[Username | None, BeforeValidator(none_if_empty)]
    gets_login: bool
    membership_since: Day


class ReviewForm(FormModel):
    """The staff's values, stored right before the first record is written."""

    household_name: Annotated[
        str, Field(pattern=LINE, max_length=MAXIMUM_ADDRESS_LENGTH)
    ]
    guardians: tuple[GuardianReview, ...]
    children: tuple[ChildReview, ...]


def suggested_review(
    form: ApplicationForm, taken_usernames: Collection[str], today: date
) -> ReviewFields:
    return ReviewFields(
        household_name=suggested_household_name(form),
        guardians=[
            GuardianReviewFields(username, True, today.isoformat())
            for username in suggested_usernames(form.guardians, taken_usernames)
        ],
        children=[
            ChildReviewFields(
                kita_group="",
                school_entry_year=str(suggested_school_entry_year(child.birth_date)),
                entry_date=shown_date(child.planned_entry_date),
            )
            for child in form.children
        ],
    )


def shown_date(value: date | None) -> str:
    return "" if value is None else value.isoformat()


def stored_fields(review: ReviewForm) -> ReviewFields:
    """Stored values as the page shows them."""
    return ReviewFields(
        household_name=review.household_name,
        guardians=[
            GuardianReviewFields(
                guardian.username or "",
                guardian.gets_login,
                shown_date(guardian.membership_since),
            )
            for guardian in review.guardians
        ],
        children=[
            ChildReviewFields(
                child.kita_group or "",
                str(child.school_entry_year or ""),
                shown_date(child.entry_date),
            )
            for child in review.children
        ],
    )


def read_review(submitted: FormData, form: ApplicationForm) -> ReviewFields:
    def guardian(position: int) -> GuardianReviewFields:
        path = f"guardians.{position}"
        return GuardianReviewFields(
            username=submitted_text(submitted, f"{path}.username"),
            gets_login=submitted_text(submitted, f"{path}.gets_login") == "yes",
            membership_since=submitted_text(submitted, f"{path}.membership_since"),
        )

    def child(position: int) -> ChildReviewFields:
        path = f"children.{position}"
        return ChildReviewFields(
            kita_group=submitted_text(submitted, f"{path}.kita_group"),
            school_entry_year=submitted_text(submitted, f"{path}.school_entry_year"),
            entry_date=submitted_text(submitted, f"{path}.entry_date"),
        )

    return ReviewFields(
        household_name=submitted_text(submitted, "household_name"),
        guardians=[guardian(position) for position in range(len(form.guardians))],
        children=[child(position) for position in range(len(form.children))],
    )


def check_review(
    fields: ReviewFields, form: ApplicationForm
) -> ReviewForm | FormErrors:
    errors: FormErrors = {}
    for position, guardian in enumerate(fields.guardians):
        if not guardian.gets_login:
            # The person is created without a username, whatever is left here.
            guardian.username = ""
        elif not guardian.username:
            errors[f"guardians.{position}.username"] = message_id("error.required")
    try:
        review = ReviewForm.model_validate(fields)
    except ValidationError as refused:
        return errors | field_errors(refused)
    for position, (reviewed, child) in enumerate(
        zip(review.children, form.children, strict=True)
    ):
        if reviewed.entry_date is not None and reviewed.entry_date < child.birth_date:
            errors[f"children.{position}.entry_date"] = message_id(
                "error.entry_before_birth"
            )
    return errors or review
