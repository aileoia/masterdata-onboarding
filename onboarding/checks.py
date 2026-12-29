"""The application compared with master data: what stops it, what is odd."""

import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from masterdata.interface import MasterData, MasterDataError
from masterdata.model import Child, KitaGroup, Person
from onboarding.forms import ApplicationForm
from onboarding.i18n import message_id
from onboarding.review import ReviewForm

RESERVED_USERNAMES: frozenset[str] = frozenset({"akadmin"})
RESERVED_BEGINNINGS: tuple[str, ...] = ("authentik", "ak-")

type MasterDataFactory = Callable[[], MasterData]

logger: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Problem:
    """A text id, and whom or what it is about."""

    text: str
    subject: str


@dataclass(frozen=True)
class KnownRecords:
    """Master data as far as an approval compares with it, freshly read."""

    persons: Sequence[Person]
    children: Sequence[Child]
    kita_groups: Sequence[KitaGroup]
    incomplete_persons: Sequence[str]


def household_key(application_id: str) -> str:
    return f"onboarding-{application_id}-household"


def guardian_key(application_id: str, number: int) -> str:
    return f"onboarding-{application_id}-guardian-{number}"


def child_key(application_id: str, number: int) -> str:
    return f"onboarding-{application_id}-child-{number}"


def read_known_records(master_data: MasterData, application_id: str) -> KnownRecords:
    """Everybody except the people an earlier attempt of this application made."""
    own = f"onboarding-{application_id}-"
    return KnownRecords(
        persons=[
            person
            for person in master_data.read(Person)
            if not person.key.startswith(own)
        ],
        children=[
            child for child in master_data.read(Child) if not child.key.startswith(own)
        ],
        kita_groups=sorted(
            master_data.read(KitaGroup), key=lambda group: group.name.casefold()
        ),
        incomplete_persons=master_data.incomplete(Person),
    )


def known_records(
    factory: MasterDataFactory, application_id: str
) -> KnownRecords | None:
    """The same, or None when master data cannot be read now."""
    try:
        return read_known_records(factory(), application_id)
    except MasterDataError as error:
        logger.error(
            "event=master_data_unreadable application=%s error=%s",
            application_id,
            type(error).__name__,
        )
        return None


def taken_usernames(known: KnownRecords) -> set[str]:
    return {person.username.casefold() for person in known.persons if person.username}


def is_reserved(username: str) -> bool:
    return username in RESERVED_USERNAMES or username.startswith(RESERVED_BEGINNINGS)


def blocking_problems(
    form: ApplicationForm, review: ReviewForm, known: KnownRecords
) -> list[Problem]:
    problems = [
        Problem(message_id("problem.incomplete_person"), line)
        for line in known.incomplete_persons
    ]
    emails = {person.email.casefold() for person in known.persons if person.email}
    usernames = taken_usernames(known)
    within = Counter(
        guardian.username for guardian in review.guardians if guardian.username
    )
    for guardian, reviewed in zip(form.guardians, review.guardians, strict=True):
        name = f"{guardian.first_name} {guardian.last_name}"
        if guardian.email.casefold() in emails:
            problems.append(Problem(message_id("problem.email_taken"), name))
        username = reviewed.username
        if username is None:
            continue
        subject = f"{name} ({username})"
        if username in usernames:
            problems.append(Problem(message_id("problem.username_taken"), subject))
        if within[username] > 1:
            problems.append(Problem(message_id("problem.username_twice"), subject))
        if is_reserved(username):
            problems.append(Problem(message_id("problem.username_reserved"), subject))
    slugs = {group.slug for group in known.kita_groups}
    for child, chosen in zip(form.children, review.children, strict=True):
        if chosen.kita_group is not None and chosen.kita_group not in slugs:
            problems.append(
                Problem(
                    message_id("problem.kita_group_missing"),
                    f"{child.first_name} {child.last_name}",
                )
            )
    return problems


def same_human(first_name: str, last_name: str, birth_date: date | None) -> str:
    """Equal for two records of what is probably one human being."""
    return f"{first_name.casefold()}\n{last_name.casefold()}\n{birth_date}"


def possible_duplicates(form: ApplicationForm, known: KnownRecords) -> list[Problem]:
    existing = {
        same_human(person.first_name, person.last_name, person.birth_date)
        for person in known.persons
    } | {
        same_human(child.first_name, child.last_name, child.birth_date)
        for child in known.children
    }
    applicants = [
        (guardian.first_name, guardian.last_name, guardian.birth_date)
        for guardian in form.guardians
    ] + [
        (child.first_name, child.last_name, child.birth_date) for child in form.children
    ]
    return [
        Problem(message_id("warning.possible_duplicate"), f"{first_name} {last_name}")
        for first_name, last_name, birth_date in applicants
        if same_human(first_name, last_name, birth_date) in existing
    ]
