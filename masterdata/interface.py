"""The contract every master-data backend fulfils.

Consumers (the seeder, the group resolver, the Authentik sync, the group
mailer) depend on this protocol only, so the storage behind it can change
without touching them.
"""

from typing import Protocol

from masterdata.model import AssociationSettings, LinkRecord, Record, RecordKind


class MasterDataError(Exception):
    """A backend refused or failed an operation."""


class MasterData(Protocol):
    def read[R: Record](self, kind: type[R]) -> list[R]:
        """Every complete record of one kind, inactive ones included."""
        ...

    def incomplete(self, kind: RecordKind) -> list[str]:
        """One line for each stored record that read() leaves out, and why.

        Only a store that keeps half-typed records has any. The lines name no
        field values.
        """
        ...

    def create(self, record: Record) -> None:
        """Store a new record; fails when one with the same identity exists."""
        ...

    def update(self, record: Record) -> None:
        """Replace the stored record with the same identity; fails without one."""
        ...

    def remove(self, record: LinkRecord) -> None:
        """Delete a guardianship or group membership; fails without one."""
        ...

    def settings(self) -> AssociationSettings: ...

    def update_settings(self, settings: AssociationSettings) -> None: ...
