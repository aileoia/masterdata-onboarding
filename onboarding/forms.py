"""The application form: what was typed, the rules, and the checked result.

The fields keep the text as it was typed, so that a refused form can be shown
again. The models hold what a valid form means.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    ValidationError,
    validate_email,
)
from starlette.datastructures import FormData
from starlette.requests import Request

from masterdata.model import MembershipStatus
from onboarding.i18n import message_id
from onboarding.iban import normalised_iban

MAXIMUM_CHILDREN: int = 6
MAXIMUM_NAME_LENGTH: int = 100
MAXIMUM_ADDRESS_LENGTH: int = 200
MAXIMUM_NOTE_LENGTH: int = 1000

# The text id of the error of a field, by its path such as guardians.0.email.
type FormErrors = dict[str, str]


@dataclass(frozen=True)
class MembershipOption:
    status: MembershipStatus
    name: str
    explanation: str


MEMBERSHIP_OPTIONS: tuple[MembershipOption, ...] = (
    MembershipOption(
        MembershipStatus.PAYING_VOTING,
        message_id("membership.paying_voting"),
        message_id("membership.paying_voting.explanation"),
    ),
    MembershipOption(
        MembershipStatus.NON_PAYING_VOTING,
        message_id("membership.non_paying_voting"),
        message_id("membership.non_paying_voting.explanation"),
    ),
    MembershipOption(
        MembershipStatus.NONE,
        message_id("membership.none"),
        message_id("membership.none.explanation"),
    ),
)


@dataclass
class HouseholdFields:
    street: str = ""
    postal_code: str = ""
    city: str = ""


@dataclass
class GuardianFields:
    first_name: str = ""
    last_name: str = ""
    birth_date: str = ""
    email: str = ""
    phone: str = ""
    membership: str = ""
    iban: str = ""

    def is_filled_in(self) -> bool:
        return any(
            [
                self.first_name,
                self.last_name,
                self.birth_date,
                self.email,
                self.phone,
                self.membership,
                self.iban,
            ]
        )


@dataclass
class ChildFields:
    first_name: str = ""
    last_name: str = ""
    birth_date: str = ""
    planned_entry_date: str = ""


@dataclass
class FormFields:
    household: HouseholdFields = field(default_factory=HouseholdFields)
    both_guardians: list[GuardianFields] = field(
        default_factory=lambda: [GuardianFields(), GuardianFields()]
    )
    children: list[ChildFields] = field(default_factory=lambda: [ChildFields()])
    privacy_consent: bool = False
    note: str = ""

    @property
    def guardians(self) -> list[GuardianFields]:
        """The first guardian, and the second once one of its fields is filled."""
        first, second = self.both_guardians
        return [first, second] if second.is_filled_in() else [first]

    def add_child(self) -> None:
        if len(self.children) < MAXIMUM_CHILDREN:
            self.children.append(ChildFields())

    def remove_child(self, position: int) -> None:
        if len(self.children) > 1 and position < len(self.children):
            del self.children[position]


async def submitted_form(request: Request) -> FormData:
    """A dependency, so that a route that waits for the disk need not be async."""
    return await request.form()


def submitted_text(form: FormData, path: str) -> str:
    value = form.get(path)
    return value.strip() if isinstance(value, str) else ""


def fill[Part: (HouseholdFields, GuardianFields, ChildFields)](
    part: type[Part], form: FormData, prefix: str
) -> Part:
    return part(
        **{
            description.name: submitted_text(form, f"{prefix}.{description.name}")
            for description in fields(part)
        }
    )


def read_fields(form: FormData) -> FormFields:
    count = submitted_text(form, "child_count")
    # One row more than allowed is enough to see that there are too many.
    rows = min(int(count), MAXIMUM_CHILDREN + 1) if re.fullmatch("[1-9]", count) else 1
    return FormFields(
        household=fill(HouseholdFields, form, "household"),
        both_guardians=[
            fill(GuardianFields, form, f"guardians.{position}") for position in range(2)
        ],
        children=[
            fill(ChildFields, form, f"children.{position}") for position in range(rows)
        ],
        privacy_consent=submitted_text(form, "privacy_consent") == "yes",
        # A browser sends each line break as two characters but counts one.
        note=submitted_text(form, "note").replace("\r\n", "\n"),
    )


def iso_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def none_if_empty(value: str | None) -> str | None:
    return value or None


def optional_iso_date(value: str | None) -> date | None:
    return iso_date(value) if value else None


def offered_membership(status: MembershipStatus) -> MembershipStatus:
    if status not in {option.status for option in MEMBERSHIP_OPTIONS}:
        raise ValueError("not offered to families")
    return status


def optional_iban(value: str | None) -> str | None:
    return None if value is None else normalised_iban(value)


def bare_address(value: str) -> str:
    """Pydantic would also take "Paul <paul@example.com>" and drop the name."""
    if "<" in value:
        raise ValueError("more than an address")
    return value


def comparable_email(value: str) -> str:
    """The same for every spelling of an address that is stored alike."""
    try:
        return validate_email(value)[1].casefold()
    except ValueError:
        return value.casefold()


# One line of text: no control characters.
LINE: str = r"^[^\x00-\x1f\x7f]+$"
type Name = Annotated[str, Field(pattern=LINE, max_length=MAXIMUM_NAME_LENGTH)]
type AddressLine = Annotated[
    str, Field(pattern=LINE, max_length=MAXIMUM_ADDRESS_LENGTH)
]
type PostalCode = Annotated[str, Field(pattern=r"^[0-9]{5}$")]
type Phone = Annotated[str, Field(pattern=r"^[0-9 +()/-]{1,40}$")]
type Day = Annotated[date, BeforeValidator(iso_date)]


class FormModel(BaseModel):
    # An error that repeats its input would put it into the log.
    model_config = ConfigDict(
        from_attributes=True, frozen=True, hide_input_in_errors=True
    )


class HouseholdForm(FormModel):
    street: AddressLine
    postal_code: PostalCode
    city: AddressLine


class GuardianForm(FormModel):
    first_name: Name
    last_name: Name
    birth_date: Day
    email: Annotated[EmailStr, BeforeValidator(bare_address)]
    phone: Annotated[Phone | None, BeforeValidator(none_if_empty)]
    membership: Annotated[MembershipStatus, AfterValidator(offered_membership)]
    iban: Annotated[
        str | None, BeforeValidator(none_if_empty), AfterValidator(optional_iban)
    ]


class ChildForm(FormModel):
    first_name: Name
    last_name: Name
    birth_date: Day
    planned_entry_date: Annotated[date | None, BeforeValidator(optional_iso_date)]


class ApplicationForm(FormModel):
    """A form that follows every rule; stored as JSON until it is decided."""

    household: HouseholdForm
    guardians: Annotated[tuple[GuardianForm, ...], Field(min_length=1, max_length=2)]
    children: Annotated[
        tuple[ChildForm, ...], Field(min_length=1, max_length=MAXIMUM_CHILDREN)
    ]
    privacy_consent: Literal[True]
    note: Annotated[str, Field(max_length=MAXIMUM_NOTE_LENGTH)]


REQUIRED: str = message_id("error.required")
INVALID: dict[str, str] = {
    "postal_code": message_id("error.postal_code"),
    "birth_date": message_id("error.date"),
    "planned_entry_date": message_id("error.date"),
    "entry_date": message_id("error.date"),
    "membership_since": message_id("error.date"),
    "username": message_id("error.username"),
    "school_entry_year": message_id("error.school_entry_year"),
    "email": message_id("error.email"),
    "phone": message_id("error.phone"),
    "membership": message_id("error.membership"),
    "iban": message_id("error.iban"),
    "children": message_id("error.too_many_children"),
    "privacy_consent": message_id("error.privacy_consent"),
}


def field_errors(refused: ValidationError) -> FormErrors:
    errors: FormErrors = {}
    details = refused.errors(include_url=False, include_context=False)
    for detail in details:
        if detail["type"] == "too_short":
            # pydantic counts only the people without an error. A form always
            # has at least one row of each.
            continue
        # Without what pydantic adds below a field, such as a union's branch.
        path = [str(part) for part in detail["loc"]]
        depth = 3 if path[0] in ("guardians", "children") else 2
        name = path[:depth][-1]
        if detail["input"] == "":
            error = REQUIRED
        elif detail["type"] == "string_too_long" or name not in INVALID:
            error = message_id("error.too_long")
        else:
            error = INVALID[name]
        errors.setdefault(".".join(path[:depth]), error)
    return errors


def lenient_date(value: str) -> date | None:
    try:
        return iso_date(value)
    except ValueError:
        return None


def date_errors(form: FormFields, today: date) -> FormErrors:
    errors: FormErrors = {}
    people: list[tuple[str, Sequence[GuardianFields | ChildFields]]] = [
        ("guardians", form.guardians),
        ("children", form.children),
    ]
    for group, members in people:
        for position, person in enumerate(members):
            born = lenient_date(person.birth_date)
            if born is not None and born > today:
                errors[f"{group}.{position}.birth_date"] = message_id(
                    "error.date_in_the_future"
                )
    for position, child in enumerate(form.children):
        born = lenient_date(child.birth_date)
        entry = lenient_date(child.planned_entry_date)
        if born is not None and entry is not None and entry < born:
            errors[f"children.{position}.planned_entry_date"] = message_id(
                "error.entry_before_birth"
            )
    return errors


def guardian_errors(guardians: Sequence[GuardianFields]) -> FormErrors:
    errors: FormErrors = {}
    paying = [
        guardian.membership == MembershipStatus.PAYING_VOTING for guardian in guardians
    ]
    if not any(paying):
        errors["guardians.0.membership"] = message_id("error.no_paying_member")
    for position, guardian in enumerate(guardians):
        if paying[position] and not guardian.iban:
            errors[f"guardians.{position}.iban"] = message_id("error.iban_required")
    if len(guardians) == 2:
        first, second = (comparable_email(guardian.email) for guardian in guardians)
        if second and first == second:
            errors["guardians.1.email"] = message_id("error.email_duplicate")
    return errors


def check_form(form: FormFields, today: date) -> ApplicationForm | FormErrors:
    """The checked form, or every error at once.

    The rules between fields look at the typed text. As validators of the
    model they would run only once every single field is right.
    """
    errors = date_errors(form, today) | guardian_errors(form.guardians)
    try:
        checked = ApplicationForm.model_validate(form)
    except ValidationError as refused:
        return errors | field_errors(refused)
    return errors or checked
