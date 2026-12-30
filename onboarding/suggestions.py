"""What the review form proposes to the staff."""

import re
import unicodedata
from collections.abc import Collection, Sequence
from datetime import date

from onboarding.forms import ApplicationForm, GuardianForm

MAXIMUM_USERNAME_LENGTH: int = 50
FALLBACK_USERNAME: str = "eltern"
GERMAN_LETTERS: dict[int, str] = str.maketrans(
    {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "Ä": "ae",
        "Ö": "oe",
        "Ü": "ue",
        "ß": "ss",
        "ẞ": "ss",
    }
)
SCHOOL_AGE: int = 6
LAST_MONTH_FOR_THIS_YEAR: int = 6


def username_part(name: str) -> str:
    # Composed first, so that an umlaut typed as two characters counts as well.
    written_out = unicodedata.normalize("NFC", name).translate(GERMAN_LETTERS)
    plain = unicodedata.normalize("NFKD", written_out).lower()
    joined = re.sub(r"\s+", "-", plain)
    allowed = re.sub(r"[^a-z0-9.-]", "", joined)
    return re.sub(r"([.-])[.-]+", r"\1", allowed).strip(".-")


def suggested_username(first_name: str, last_name: str, taken: Collection[str]) -> str:
    """first.last, with a number while somebody else has it."""
    parts = [username_part(first_name), username_part(last_name)]
    base = ".".join(part for part in parts if part) or FALLBACK_USERNAME
    number = 1
    while True:
        suffix = "" if number == 1 else str(number)
        shortened = base[: MAXIMUM_USERNAME_LENGTH - len(suffix)].rstrip(".-")
        if shortened + suffix not in taken:
            return shortened + suffix
        number += 1


def suggested_usernames(
    guardians: Sequence[GuardianForm], taken: Collection[str]
) -> list[str]:
    usernames: list[str] = []
    for guardian in guardians:
        usernames.append(
            suggested_username(
                guardian.first_name, guardian.last_name, {*taken, *usernames}
            )
        )
    return usernames


def suggested_school_entry_year(birth_date: date) -> int:
    """Saxony: whoever is six by 30 June starts school that year."""
    waits = birth_date.month > LAST_MONTH_FOR_THIS_YEAR
    return birth_date.year + SCHOOL_AGE + int(waits)


def suggested_household_name(form: ApplicationForm) -> str:
    return " / ".join(dict.fromkeys(guardian.last_name for guardian in form.guardians))
