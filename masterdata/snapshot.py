"""Every record of a master-data backend, read once, with the lookups the
group resolver and the reports need.

Reading through the MasterData protocol only keeps the resolver and the
reports independent of the product behind it. One snapshot per run gives
them one state to work on. The collections are read one after another, so
a record created during the read may be missing from an earlier collection
and present in a later one; such a run fails and is simply repeated.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property

from masterdata.interface import MasterData
from masterdata.model import (
    AssociationSettings,
    Child,
    Group,
    GroupMember,
    Guardianship,
    Household,
    KitaGroup,
    Membership,
    MembershipStatus,
    Payment,
    Person,
)


@dataclass(frozen=True)
class Snapshot:
    kita_groups: tuple[KitaGroup, ...]
    groups: tuple[Group, ...]
    households: tuple[Household, ...]
    persons: tuple[Person, ...]
    memberships: tuple[Membership, ...]
    children: tuple[Child, ...]
    guardianships: tuple[Guardianship, ...]
    group_members: tuple[GroupMember, ...]
    payments: tuple[Payment, ...]
    settings: AssociationSettings

    @cached_property
    def persons_by_key(self) -> Mapping[str, Person]:
        return {person.key: person for person in self.persons}

    @cached_property
    def membership_status_by_person(self) -> Mapping[str, MembershipStatus]:
        return {membership.person: membership.status for membership in self.memberships}

    @cached_property
    def active_person_keys(self) -> frozenset[str]:
        return frozenset(person.key for person in self.persons if person.active)

    @cached_property
    def active_children(self) -> tuple[Child, ...]:
        return tuple(child for child in self.children if child.active)

    def membership_status(self, person: str) -> MembershipStatus:
        """The person's membership; a person without a membership record has none."""
        return self.membership_status_by_person.get(person, MembershipStatus.NONE)

    def active_guardians(self, child: str) -> frozenset[str]:
        """The active persons who hold a guardianship of the child."""
        return frozenset(
            guardianship.person
            for guardianship in self.guardianships
            if guardianship.child == child
            and guardianship.person in self.active_person_keys
        )

    def active_group_members(self, group: str) -> frozenset[str]:
        """The active persons listed as members of a manual group."""
        return frozenset(
            member.person
            for member in self.group_members
            if member.group == group and member.person in self.active_person_keys
        )

    def active_household_keys(self) -> frozenset[str]:
        """Households an active child lives in."""
        return frozenset(child.household for child in self.active_children)


def read(backend: MasterData) -> Snapshot:
    return Snapshot(
        kita_groups=tuple(backend.read(KitaGroup)),
        groups=tuple(backend.read(Group)),
        households=tuple(backend.read(Household)),
        persons=tuple(backend.read(Person)),
        memberships=tuple(backend.read(Membership)),
        children=tuple(backend.read(Child)),
        guardianships=tuple(backend.read(Guardianship)),
        group_members=tuple(backend.read(GroupMember)),
        payments=tuple(backend.read(Payment)),
        settings=backend.settings(),
    )
