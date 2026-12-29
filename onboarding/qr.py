"""QR codes; nothing else imports segno."""

import segno
from markupsafe import Markup


def qr_code(address: str) -> Markup:
    """The QR code of an address as an SVG element."""
    code = segno.make_qr(address, error="m")
    # Without a fixed size it has a viewBox, so the styles scale it, not crop it.
    return Markup(code.svg_inline(border=2, omitsize=True))
