"""The records of the association master data.

Records refer to each other by stable keys, never by storage identifiers:
the slug of a Kita group or group, and the key of every other record. A key
is the demo-data id of a seeded record (stored in Grist as external_id),
or the backend's own identifier of a record entered by hand.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class VotingEligibility(StrEnum):
    PARENT = "parent"
    EMPLOYEE = "employee"
    NONE = "none"


class StaffRole(StrEnum):
    EDUCATOR = "educator"
    DIRECTOR = "director"
    ADMINISTRATIVE_DIRECTOR = "administrative_director"


class MembershipStatus(StrEnum):
    PAYING_VOTING = "paying_voting"
    NON_PAYING_VOTING = "non_paying_voting"
    SPONSOR = "sponsor"
    NONE = "none"


class PaymentStatus(StrEnum):
    OPEN = "open"
    PAID = "paid"
    OVERDUE = "overdue"


class GroupKind(StrEnum):
    MANUAL = "manual"
    DERIVED = "derived"


class PostingPolicy(StrEnum):
    # No mailing list: mail to the group's address is not delivered.
    NO_LIST = "no_list"
    PUBLIC = "public"
    MEMBERS_ONLY = "members_only"


@dataclass(frozen=True)
class KitaGroup:
    slug: str
    name: str
    posting_policy: PostingPolicy
    # Whether the group's members may log in to Nextcloud.
    nextcloud_access: bool


@dataclass(frozen=True)
class Group:
    slug: str
    name: str
    kind: GroupKind
    posting_policy: PostingPolicy
    nextcloud_access: bool


@dataclass(frozen=True)
class Household:
    key: str
    name: str
    street: str | None
    postal_code: str | None
    city: str | None


@dataclass(frozen=True)
class Person:
    key: str
    first_name: str
    last_name: str
    birth_date: date | None
    household: str | None
    email: str | None
    phone: str | None
    username: str | None
    has_login_account: bool
    active: bool
    voting_eligibility: VotingEligibility
    staff_role: StaffRole | None
    kita_group: str | None
    iban: str | None


@dataclass(frozen=True)
class Membership:
    """The current membership of a person; a person has at most one."""

    person: str
    status: MembershipStatus
    since: date | None


@dataclass(frozen=True)
class Child:
    key: str
    first_name: str
    last_name: str
    birth_date: date | None
    household: str
    kita_group: str | None
    school_entry_year: int | None
    entry_date: date | None
    active: bool


@dataclass(frozen=True)
class Guardianship:
    person: str
    child: str


@dataclass(frozen=True)
class GroupMember:
    """Membership of a person in a manual group."""

    group: str
    person: str


@dataclass(frozen=True)
class Payment:
    key: str
    person: str
    fee_year: int
    amount_cents: int
    due_date: date
    status: PaymentStatus
    paid_date: date | None


@dataclass(frozen=True)
class AssociationSettings:
    preschool_school_entry_year: int | None


type Record = (
    KitaGroup
    | Group
    | Household
    | Person
    | Membership
    | Child
    | Guardianship
    | GroupMember
    | Payment
)

# The records nothing else refers to, so removing one cannot cascade or
# dangle. Households, persons and children are made inactive instead.
type LinkRecord = Guardianship | GroupMember

type RecordKind = (
    type[KitaGroup]
    | type[Group]
    | type[Household]
    | type[Person]
    | type[Membership]
    | type[Child]
    | type[Guardianship]
    | type[GroupMember]
    | type[Payment]
)

# Creation order: every record comes after the records it refers to.
RECORD_KINDS: tuple[RecordKind, ...] = (
    KitaGroup,
    Group,
    Household,
    Person,
    Membership,
    Child,
    Guardianship,
    GroupMember,
    Payment,
)


def identity(record: Record) -> tuple[str, ...]:
    """What tells two records of one kind apart; the other fields may change."""
    match record:
        case KitaGroup() | Group():
            return (record.slug,)
        case Household() | Person() | Child() | Payment():
            return (record.key,)
        case Membership():
            return (record.person,)
        case Guardianship():
            return (record.person, record.child)
        case GroupMember():
            return (record.group, record.person)


def empty_fields(record: Record) -> list[str]:
    """The required fields without a value; a record with one is not stored.

    A year or an amount of 0 counts as none: Grist stores it in a cell nobody
    has filled in.
    """
    required: dict[str, str | int]
    match record:
        case KitaGroup() | Group():
            required = {"slug": record.slug, "name": record.name}
        case Household():
            required = {"key": record.key, "name": record.name}
        case Person() | Child():
            required = {
                "key": record.key,
                "first_name": record.first_name,
                "last_name": record.last_name,
            }
        case Payment():
            required = {
                "key": record.key,
                "fee_year": record.fee_year,
                "amount_cents": record.amount_cents,
            }
        case Membership() | Guardianship() | GroupMember():
            # Their other required fields are links, which must exist anyway.
            required = {}
    return [name for name, value in required.items() if not value]


def describe(record: Record) -> str:
    """A short label for reports, such as 'person person-001'."""
    return f"{label(type(record))} {' '.join(identity(record))}"


def label(kind: RecordKind) -> str:
    if kind is KitaGroup:
        return "Kita group"
    if kind is Group:
        return "group"
    if kind is Household:
        return "household"
    if kind is Person:
        return "person"
    if kind is Membership:
        return "membership of"
    if kind is Child:
        return "child"
    if kind is Guardianship:
        return "guardianship"
    if kind is GroupMember:
        return "group member"
    return "payment"


def plural(kind: RecordKind) -> str:
    if kind is KitaGroup:
        return "Kita groups"
    if kind is Child:
        return "children"
    if kind is Membership:
        return "memberships"
    return f"{label(kind)}s"
