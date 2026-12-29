"""A made-up family as its form is submitted."""

from onboarding.forms import FormFields, read_fields
from starlette.datastructures import FormData

FAMILY: dict[str, str] = {
    "household.street": "Musterweg 1",
    "household.postal_code": "01099",
    "household.city": "Dresden",
    "guardians.0.first_name": "Anna",
    "guardians.0.last_name": "Beispiel",
    "guardians.0.birth_date": "1990-02-03",
    "guardians.0.email": "anna.beispiel@example.com",
    "guardians.0.phone": "+49 (351) 123/45-6",
    "guardians.0.membership": "paying_voting",
    "guardians.0.iban": "de89 3704 0044 0532 0130 00",
    "child_count": "1",
    "children.0.first_name": "Mia",
    "children.0.last_name": "Beispiel",
    "children.0.birth_date": "2025-06-07",
    "children.0.planned_entry_date": "2027-03-01",
    "privacy_consent": "yes",
    "note": "Mia hat eine Nussallergie.",
}
SECOND_GUARDIAN: dict[str, str] = {
    "guardians.1.first_name": "Paul",
    "guardians.1.last_name": "Muster",
    "guardians.1.birth_date": "1988-11-12",
    "guardians.1.email": "paul.muster@example.com",
    "guardians.1.membership": "none",
}


def children(count: int) -> dict[str, str]:
    """That many children, for a form with its own number of rows."""
    rows = {"child_count": str(count)}
    for position in range(count):
        rows |= {
            f"children.{position}.first_name": f"Kind{position}",
            f"children.{position}.last_name": "Beispiel",
            f"children.{position}.birth_date": f"202{position}-01-02",
        }
    return rows


def typed(changes: dict[str, str]) -> FormFields:
    """The family's form with some fields typed differently."""
    return read_fields(FormData(FAMILY | changes))
