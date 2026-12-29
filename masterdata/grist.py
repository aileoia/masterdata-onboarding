"""The master-data backend on Grist, tables and rules in grist/schema.yml.

Grist links rows by row number. A deleted row's number can be given to a new
row, so consumers never see it: a record is known by its column `key`, or
`slug` for the two kinds of groups, and the row numbers are looked up here,
afresh for every operation.

Grist stores a record while it is still being typed. Records whose computed
column `ready` is false are left out, with every record that links to them;
incomplete() names them. The access rules keep a complete record complete, and
refuse a second record with the same identity.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Literal

from masterdata.grist_client import Cell, GristClient, GristError, Json, StoredRecord
from masterdata.interface import MasterDataError, refuse_empty_fields
from masterdata.model import (
    AssociationSettings,
    Child,
    Group,
    GroupKind,
    GroupMember,
    Guardianship,
    Household,
    KitaGroup,
    LinkRecord,
    Membership,
    MembershipStatus,
    Payment,
    PaymentStatus,
    Person,
    PostingPolicy,
    Record,
    RecordKind,
    StaffRole,
    VotingEligibility,
    describe,
    identity,
)

type TableName = Literal[
    "Kita_groups",
    "Groups",
    "Households",
    "Persons",
    "Memberships",
    "Children",
    "Guardianships",
    "Group_members",
    "Payments",
    "Settings",
]
# The columns of one row, named as in grist/schema.yml.
type Row = dict[str, Cell]

TABLES: dict[RecordKind, TableName] = {
    KitaGroup: "Kita_groups",
    Group: "Groups",
    Household: "Households",
    Person: "Persons",
    Membership: "Memberships",
    Child: "Children",
    Guardianship: "Guardianships",
    GroupMember: "Group_members",
    Payment: "Payments",
}


def optional_text(cell: Cell) -> str | None:
    """An empty cell, and one the access rules hide (a list), has no value."""
    return cell if isinstance(cell, str) and cell else None


def text(cell: Cell) -> str:
    return optional_text(cell) or ""


def optional_number(cell: Cell) -> int | None:
    return int(cell) if isinstance(cell, int | float) and cell else None


def number(cell: Cell) -> int:
    return optional_number(cell) or 0


def optional_day(cell: Cell) -> date | None:
    """Grist stores a date as the seconds from 1970 to its midnight in UTC."""
    if not isinstance(cell, int | float):
        return None
    return datetime.fromtimestamp(cell, UTC).date()


def due_day(cell: Cell) -> date:
    value = optional_day(cell)
    if value is None:
        raise MasterDataError("Payments: a due date is missing")
    return value


def seconds(value: date | None) -> int | None:
    if value is None:
        return None
    return int(datetime.combine(value, time(), UTC).timestamp())


@dataclass
class GristMasterData:
    client: GristClient
    # The tables read for the operation at hand.
    tables: dict[TableName, dict[int, Row]] = field(default_factory=dict)

    # Reading

    def rows(self, table: TableName) -> dict[int, Row]:
        if table not in self.tables:
            try:
                found: list[StoredRecord] = self.client.records(table)
            except GristError as error:
                raise MasterDataError(str(error)) from error
            self.tables[table] = {row["id"]: row["fields"] for row in found}
        return self.tables[table]

    def read[R: Record](self, kind: type[R]) -> list[R]:
        self.tables.clear()
        records = [
            self.record(candidate, identifier, row)
            for candidate, table in TABLES.items()
            if candidate is kind
            for identifier, row in self.rows(table).items()
            if row["ready"]
        ]
        return [record for record in records if isinstance(record, kind)]

    def incomplete(self, kind: RecordKind) -> list[str]:
        self.tables.clear()
        table = TABLES[kind]
        return [
            f"{table} row {identifier}: {self.reason(row)}"
            for identifier, row in self.rows(table).items()
            if not row["ready"]
        ]

    def reason(self, row: Row) -> str:
        missing, invalid = text(row["missing"]), text(row["invalid"])
        if missing:
            return f"missing {missing}"
        if invalid:
            return f"does not fit: {invalid}"
        return "a record it links to is incomplete"

    def linked(self, table: TableName, cell: Cell) -> str | None:
        """The key or slug of the row a reference points to."""
        identifier = optional_number(cell)
        if identifier is None:
            return None
        row = self.rows(table).get(identifier)
        if row is None:
            raise MasterDataError(f"{table}: no row {identifier}, read again")
        return text(row["slug" if "slug" in row else "key"])

    def required(self, table: TableName, cell: Cell) -> str:
        found = self.linked(table, cell)
        if found is None:
            raise MasterDataError(f"a link to {table} is empty")
        return found

    def record(self, kind: RecordKind, identifier: int, row: Row) -> Record:
        try:
            return self.converted(kind, row)
        except ValueError:
            # The message of the ValueError holds the value.
            raise MasterDataError(
                f"{TABLES[kind]} row {identifier}: a value is not one of the choices"
            ) from None

    def converted(self, kind: RecordKind, row: Row) -> Record:
        if kind is KitaGroup:
            return KitaGroup(
                slug=text(row["slug"]),
                name=text(row["name"]),
                posting_policy=PostingPolicy(text(row["posting_policy"])),
                nextcloud_access=bool(row["nextcloud_access"]),
            )
        if kind is Group:
            return Group(
                slug=text(row["slug"]),
                name=text(row["name"]),
                kind=GroupKind(text(row["kind"])),
                posting_policy=PostingPolicy(text(row["posting_policy"])),
                nextcloud_access=bool(row["nextcloud_access"]),
            )
        if kind is Household:
            return Household(
                key=text(row["key"]),
                name=text(row["name"]),
                street=optional_text(row["street"]),
                postal_code=optional_text(row["postal_code"]),
                city=optional_text(row["city"]),
            )
        if kind is Person:
            return self.person(row)
        if kind is Membership:
            return Membership(
                person=self.required("Persons", row["person"]),
                status=MembershipStatus(text(row["status"])),
                since=optional_day(row["since"]),
            )
        if kind is Child:
            return Child(
                key=text(row["key"]),
                first_name=text(row["first_name"]),
                last_name=text(row["last_name"]),
                birth_date=optional_day(row["birth_date"]),
                household=self.required("Households", row["household"]),
                kita_group=self.linked("Kita_groups", row["kita_group"]),
                school_entry_year=optional_number(row["school_entry_year"]),
                entry_date=optional_day(row["entry_date"]),
                active=bool(row["active"]),
            )
        if kind is Guardianship:
            return Guardianship(
                person=self.required("Persons", row["person"]),
                child=self.required("Children", row["child"]),
            )
        if kind is GroupMember:
            return GroupMember(
                group=self.required("Groups", row["group"]),
                person=self.required("Persons", row["person"]),
            )
        return Payment(
            key=text(row["key"]),
            person=self.required("Persons", row["person"]),
            fee_year=number(row["fee_year"]),
            amount_cents=number(row["amount_cents"]),
            due_date=due_day(row["due_date"]),
            status=PaymentStatus(text(row["status"])),
            paid_date=optional_day(row["paid_date"]),
        )

    def person(self, row: Row) -> Person:
        staff_role = optional_text(row["staff_role"])
        return Person(
            key=text(row["key"]),
            first_name=text(row["first_name"]),
            last_name=text(row["last_name"]),
            birth_date=optional_day(row["birth_date"]),
            household=self.linked("Households", row["household"]),
            email=optional_text(row["email"]),
            phone=optional_text(row["phone"]),
            username=optional_text(row["username"]),
            has_login_account=bool(row["has_login_account"]),
            active=bool(row["active"]),
            voting_eligibility=VotingEligibility(text(row["voting_eligibility"])),
            staff_role=None if staff_role is None else StaffRole(staff_role),
            kita_group=self.linked("Kita_groups", row["kita_group"]),
            iban=optional_text(row.get("iban")),
        )

    def settings(self) -> AssociationSettings:
        self.tables.clear()
        for row in self.rows("Settings").values():
            return AssociationSettings(
                preschool_school_entry_year=optional_number(
                    row["preschool_school_entry_year"]
                )
            )
        return AssociationSettings(preschool_school_entry_year=None)

    # Writing

    def create(self, record: Record) -> None:
        refuse_empty_fields(record)
        self.tables.clear()
        values = self.values(record)
        self.change([["AddRecord", TABLES[type(record)], None, values]])

    def update(self, record: Record) -> None:
        refuse_empty_fields(record)
        self.tables.clear()
        identifiers = self.identifiers(record)
        if not identifiers:
            raise MasterDataError(f"{describe(record)} does not exist")
        values = self.values(record)
        self.change([["UpdateRecord", TABLES[type(record)], identifiers[0], values]])

    def remove(self, record: LinkRecord) -> None:
        self.tables.clear()
        identifiers = self.identifiers(record)
        if not identifiers:
            raise MasterDataError(f"{describe(record)} does not exist")
        self.change([["BulkRemoveRecord", TABLES[type(record)], identifiers]])

    def update_settings(self, settings: AssociationSettings) -> None:
        values: dict[str, Json] = {
            "preschool_school_entry_year": settings.preschool_school_entry_year
        }
        self.tables.clear()
        existing = list(self.rows("Settings"))
        if existing:
            self.change([["UpdateRecord", "Settings", existing[0], values]])
        else:
            self.change([["AddRecord", "Settings", None, values]])

    def change(self, actions: list[Json]) -> None:
        try:
            self.client.apply(actions)
        except GristError as error:
            raise MasterDataError(str(error)) from error
        finally:
            self.tables.clear()

    def identifiers(self, record: Record) -> list[int]:
        """The complete rows that hold this record."""
        kind = type(record)
        return [
            identifier
            for identifier, row in self.rows(TABLES[kind]).items()
            if row["ready"]
            and identity(self.record(kind, identifier, row)) == identity(record)
        ]

    def reference(self, table: TableName, wanted: str | None) -> int | None:
        if wanted is None:
            return None
        for identifier, row in self.rows(table).items():
            if row["ready"] and text(row["slug" if "slug" in row else "key"]) == wanted:
                return identifier
        raise MasterDataError(f"{table}: no record {wanted}")

    def values(self, record: Record) -> dict[str, Json]:
        match record:
            case KitaGroup():
                return {
                    "slug": record.slug,
                    "name": record.name,
                    "posting_policy": record.posting_policy.value,
                    "nextcloud_access": record.nextcloud_access,
                }
            case Group():
                return {
                    "slug": record.slug,
                    "name": record.name,
                    "kind": record.kind.value,
                    "posting_policy": record.posting_policy.value,
                    "nextcloud_access": record.nextcloud_access,
                }
            case Household():
                return {
                    "key": record.key,
                    "name": record.name,
                    "street": record.street,
                    "postal_code": record.postal_code,
                    "city": record.city,
                }
            case Person():
                return self.person_values(record)
            case Membership():
                return {
                    "person": self.reference("Persons", record.person),
                    "status": record.status.value,
                    "since": seconds(record.since),
                }
            case Child():
                return {
                    "key": record.key,
                    "first_name": record.first_name,
                    "last_name": record.last_name,
                    "birth_date": seconds(record.birth_date),
                    "household": self.reference("Households", record.household),
                    "kita_group": self.reference("Kita_groups", record.kita_group),
                    "school_entry_year": record.school_entry_year,
                    "entry_date": seconds(record.entry_date),
                    "active": record.active,
                }
            case Guardianship():
                return {
                    "person": self.reference("Persons", record.person),
                    "child": self.reference("Children", record.child),
                }
            case GroupMember():
                return {
                    "group": self.reference("Groups", record.group),
                    "person": self.reference("Persons", record.person),
                }
            case Payment():
                return {
                    "key": record.key,
                    "person": self.reference("Persons", record.person),
                    "fee_year": record.fee_year,
                    "amount_cents": record.amount_cents,
                    "due_date": seconds(record.due_date),
                    "status": record.status.value,
                    "paid_date": seconds(record.paid_date),
                }

    def person_values(self, person: Person) -> dict[str, Json]:
        return {
            "key": person.key,
            "first_name": person.first_name,
            "last_name": person.last_name,
            "birth_date": seconds(person.birth_date),
            "household": self.reference("Households", person.household),
            "email": person.email,
            "phone": person.phone,
            "username": person.username,
            "has_login_account": person.has_login_account,
            # Otherwise a formula of the schema may switch the account on.
            "account_decided_for": person.voting_eligibility.value,
            "active": person.active,
            "voting_eligibility": person.voting_eligibility.value,
            "staff_role": (
                None if person.staff_role is None else person.staff_role.value
            ),
            "kita_group": self.reference("Kita_groups", person.kita_group),
            "iban": person.iban,
        }
