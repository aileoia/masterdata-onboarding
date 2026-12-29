"""A master-data backend held in memory, for tests.

It refuses a second record with the same identity, an update of a missing
record, and a reference to a record that does not exist. It does not check
the unique email and username that Grist enforces.
"""

from dataclasses import dataclass, field

from masterdata.interface import MasterDataError, refuse_empty_fields
from masterdata.model import (
    AssociationSettings,
    Child,
    Group,
    GroupMember,
    Guardianship,
    Household,
    KitaGroup,
    LinkRecord,
    Membership,
    Payment,
    Person,
    Record,
    RecordKind,
    describe,
    identity,
)

type StoreKey = tuple[RecordKind, tuple[str, ...]]


def references(record: Record) -> list[StoreKey]:
    """The records this one points to, which must exist before it."""
    match record:
        case KitaGroup() | Group() | Household():
            return []
        case Person():
            return [
                *([(Household, (record.household,))] if record.household else []),
                *([(KitaGroup, (record.kita_group,))] if record.kita_group else []),
            ]
        case Membership() | Payment():
            return [(Person, (record.person,))]
        case Child():
            return [
                (Household, (record.household,)),
                *([(KitaGroup, (record.kita_group,))] if record.kita_group else []),
            ]
        case Guardianship():
            return [(Person, (record.person,)), (Child, (record.child,))]
        case GroupMember():
            return [(Group, (record.group,)), (Person, (record.person,))]


@dataclass
class MemoryMasterData:
    records: dict[StoreKey, Record] = field(default_factory=dict)
    stored_settings: AssociationSettings = field(
        default_factory=lambda: AssociationSettings(preschool_school_entry_year=None)
    )

    def read[R: Record](self, kind: type[R]) -> list[R]:
        return [record for record in self.records.values() if isinstance(record, kind)]

    def incomplete(self, kind: RecordKind) -> list[str]:
        return []

    def create(self, record: Record) -> None:
        refuse_empty_fields(record)
        key = store_key(record)
        if key in self.records:
            raise MasterDataError(f"{describe(record)} exists already")
        self.require_references(record)
        self.records[key] = record

    def update(self, record: Record) -> None:
        refuse_empty_fields(record)
        key = store_key(record)
        if key not in self.records:
            raise MasterDataError(f"{describe(record)} does not exist")
        self.require_references(record)
        self.records[key] = record

    def remove(self, record: LinkRecord) -> None:
        key = store_key(record)
        if key not in self.records:
            raise MasterDataError(f"{describe(record)} does not exist")
        del self.records[key]

    def settings(self) -> AssociationSettings:
        return self.stored_settings

    def update_settings(self, settings: AssociationSettings) -> None:
        self.stored_settings = settings

    def require_references(self, record: Record) -> None:
        for kind, key in references(record):
            if (kind, key) not in self.records:
                raise MasterDataError(
                    f"{describe(record)} refers to a missing {kind.__name__} "
                    + " ".join(key)
                )


def store_key(record: Record) -> StoreKey:
    return (type(record), identity(record))
