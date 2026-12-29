"""Checking an IBAN; nothing else imports schwifty."""

from schwifty import IBAN
from schwifty.exceptions import SchwiftyException


def normalised_iban(value: str) -> str:
    """Upper case and without spaces; raises ValueError when it is not valid."""
    try:
        return str(IBAN(value).compact)
    except SchwiftyException as error:
        # Not the original message, which may repeat the number.
        raise ValueError(type(error).__name__) from None
